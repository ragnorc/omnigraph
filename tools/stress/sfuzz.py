#!/usr/bin/env python3
"""Traversal-scoped full-text and vector rankings (#1623, #1617).

A `bm25` or `nearest` ordering whose ranked binding a traversal constrains is
first restricted to the entities that can satisfy the traversal's first hop,
and since #1623 to those with a neighbour the hop's filtered destination keeps.
The docs promise the rows and the scores are the same as without the
restriction (docs/user/search/index.md). This fuzzer checks that on random
graphs, after loads, column-patch updates of the text, deletes, edge writes,
`index build`, `optimize` and a branch merged back:

- a plain traversal (no search) returns the model's binding tuples;
- `search($d.body, $q)` under the traversal returns those tuples whose doc
  holds the word;
- `order { bm25(...) }` under the traversal, with no limit, returns exactly
  those rows, each with the score the same doc gets from the unscoped
  `bm25` read at the same commit;
- with `limit L`, the rows are L of them, and their scores are the L best;
- `order { nearest($d.v, $vec) } limit L` under the traversal returns the L
  nearest scoped rows, each with the unscoped distance.

Shapes cover a filtered far side (inline, equality, range; with and without
an @index on it), the ranked binding as the edge's destination, an undirected
hop, a bounded multi-hop, two hops, a start filter, an unfiltered far side,
and `not { }` / `exists { }` blocks, which a first-hop restriction must not
narrow. Far filters vary from selective to unselective so the gate admits and
refuses the restriction.

Usage: OG=target/release/omnigraph python3 tools/stress/sfuzz.py <seed> <count>
SF_MIN and SF_MAX set the doc count range (default 100..2500).
"""
import json, os, random, shutil, subprocess, sys, time

OG = os.environ.get("OG", "omnigraph")
ROOT = os.environ.get("FUZZ_ROOT", "/tmp/og/sfuzz")
FAIL = os.environ.get("FUZZ_FAIL", "/tmp/og/sfuzzfail")
NMIN = int(os.environ.get("SF_MIN", "100"))
NMAX = int(os.environ.get("SF_MAX", "2500"))

WORDS = ["kqzt", "mvrb", "plox", "zund", "frib", "quav", "drex", "wolm", "jent", "xarp", "blik", "stov"]


def schema(grp_index):
    return f"""node A {{
  slug: String @key
  grp: I32? {"@index" if grp_index else ""}
}}
node Doc {{
  slug: String @key
  body: String? @index
  k: I32?
  v: Vector(4)?
  b: Blob?
}}
edge Cites: Doc -> A
edge About: A -> Doc
edge Link: Doc -> Doc
"""


# name: (match clauses, extra return bindings, model function name, params used)
SHAPES = {
    "far_inline": ("$d cites $a\n $a: A { grp: $g }", ["a"], ("g",)),
    "far_eq": ("$d cites $a\n $a.grp = $g", ["a"], ("g",)),
    "far_lt": ("$d cites $a\n $a.grp < $g", ["a"], ("g",)),
    "rev_eq": ("$a about $d\n $a.grp = $g", ["a"], ("g",)),
    "both_eq": ("$d <link> $e\n $e.k = $x", ["e"], ("x",)),
    "hops": ("$d link{1,2} $e\n $e.k = $x", ["e"], ("x",)),
    "two": ("$d cites $a\n $a.grp = $g\n $d link $e\n $e.k < $x", ["a", "e"], ("g", "x")),
    "dfilt": ("$d.k < $x\n $d cites $a\n $a.grp = $g", ["a"], ("g", "x")),
    "nofar": ("$d cites $a", ["a"], ()),
    "out_link_eq": ("$d link $e\n $e.k = $x", ["e"], ("x",)),
    "not": ("not { $d cites $a\n $a.grp = $g }", [], ("g",)),
    "exists": ("exists { $d cites $a\n $a.grp = $g }", [], ("g",)),
    "not_nofar": ("not { $d cites $_ }", [], ()),
    "in_link_eq": ("$e link $d\n $e.k = $x", ["e"], ("x",)),
    "far_null": ("$d cites $a\n $a.grp is null", ["a"], ()),
    "far_or": ("$d cites $a\n $a.grp = $g or $a.grp is null", ["a"], ("g",)),
    "far_not": ("$d cites $a\n not ($a.grp = $g)", ["a"], ("g",)),
    "cycle": ("$d cites $a\n $a about $d\n $a.grp < $g", ["a"], ("g",)),
    "far_in_d": ("$d cites $a\n $a.grp = $g\n search($d.body, \"kqzt\")", ["a"], ("g",)),
}


def sig(params, extra=""):
    t = {"g": "I32", "x": "I32", "q": "String", "vec": "Vector(4)"}
    ps = [f"${p}: {t[p]}" for p in params]
    return "(" + ", ".join(ps + ([extra] if extra else [])) + ")"


def ret(bindings, score=None):
    cols = ["$d.slug"] + [f"${b}.slug" for b in bindings]
    if score:
        cols.append(score + " as s")
    return "return { " + ", ".join(cols) + " }"


def query_file(limits):
    out = []
    out.append("query u_bm($q: String) { match { $d: Doc } return { $d.slug, bm25($d.body, $q) as s } order { bm25($d.body, $q) } }")
    out.append("query u_nn($vec: Vector(4)) { match { $d: Doc } return { $d.slug, nearest($d.v, $vec) as s } order { nearest($d.v, $vec) } limit 100000 }")
    for name, (clauses, binds, params) in SHAPES.items():
        out.append(f"query n_{name}{sig(params)} {{ match {{ $d: Doc\n {clauses} }} {ret(binds)} }}")
        out.append(f"query m_{name}{sig(params + ('q',))} {{ match {{ $d: Doc\n {clauses}\n search($d.body, $q) }} {ret(binds)} }}")
        bm = "bm25($d.body, $q)"
        out.append(f"query b_{name}{sig(params + ('q',))} {{ match {{ $d: Doc\n {clauses} }} {ret(binds, bm)} order {{ {bm} }} }}")
        for L in limits:
            out.append(f"query bl{L}_{name}{sig(params + ('q',))} {{ match {{ $d: Doc\n {clauses} }} {ret(binds, bm)} order {{ {bm} }} limit {L} }}")
            nn = "nearest($d.v, $vec)"
            if "search(" in clauses:
                continue  # og: nearest beside a full-text predicate is refused (repros/nearest_beside_fulltext_predicate.sh)
            out.append(f"query nl{L}_{name}{sig(params + ('vec',))} {{ match {{ $d: Doc\n {clauses} }} {ret(binds, nn)} order {{ {nn} }} limit {L} }}")
    return "\n".join(out) + "\n"


class Mismatch(Exception):
    pass


def run(args, timeout=600):
    return subprocess.run([OG] + args, capture_output=True, text=True, timeout=timeout)


def model_tuples(shape, M, p):
    docs, A = M["docs"], M["A"]
    cites, about, link = M["cites"], M["about"], M["link"]
    g, x = p.get("g"), p.get("x")

    def k_of(s):
        return docs[s]["k"]

    def grp(s):
        return A[s]["grp"]

    out = []
    if shape in ("far_inline", "far_eq"):
        out = [(d, a) for (d, a) in cites if grp(a) is not None and grp(a) == g]
    elif shape == "far_lt":
        out = [(d, a) for (d, a) in cites if grp(a) is not None and grp(a) < g]
    elif shape == "rev_eq":
        out = [(d, a) for (a, d) in about if grp(a) is not None and grp(a) == g]
    elif shape == "both_eq":
        pairs = set()
        for (s, t) in link:
            pairs.add((s, t))
            pairs.add((t, s))
        out = [(d, e) for (d, e) in pairs if k_of(e) is not None and k_of(e) == x]
    elif shape == "out_link_eq":
        out = [(d, e) for (d, e) in link if k_of(e) is not None and k_of(e) == x]
    elif shape == "hops":
        adj = {}
        for (s, t) in link:
            adj.setdefault(s, set()).add(t)
        for d in docs:
            seen, front = {d}, {d}
            reach = set()
            for _ in range(2):
                nxt = set()
                for n in front:
                    for t in adj.get(n, ()):
                        if t not in seen:
                            seen.add(t)
                            nxt.add(t)
                reach |= nxt
                front = nxt
            out += [(d, e) for e in reach if k_of(e) is not None and k_of(e) == x]
    elif shape == "two":
        ca = [(d, a) for (d, a) in cites if grp(a) is not None and grp(a) == g]
        le = {}
        for (s, t) in link:
            if k_of(t) is not None and k_of(t) < x:
                le.setdefault(s, []).append(t)
        out = [(d, a, e) for (d, a) in ca for e in le.get(d, [])]
    elif shape == "dfilt":
        out = [(d, a) for (d, a) in cites if grp(a) is not None and grp(a) == g and k_of(d) is not None and k_of(d) < x]
    elif shape == "nofar":
        out = list(cites)
    elif shape == "not":
        has = {d for (d, a) in cites if grp(a) is not None and grp(a) == g}
        out = [(d,) for d in docs if d not in has]
    elif shape == "exists":
        has = {d for (d, a) in cites if grp(a) is not None and grp(a) == g}
        out = [(d,) for d in docs if d in has]
    elif shape == "in_link_eq":
        out = [(d, e) for (e, d) in link if k_of(e) is not None and k_of(e) == x]
    elif shape == "far_null":
        out = [(d, a) for (d, a) in cites if grp(a) is None]
    elif shape == "far_or":
        out = [(d, a) for (d, a) in cites if grp(a) is None or grp(a) == g]
    elif shape == "far_not":
        out = [(d, a) for (d, a) in cites if grp(a) is not None and grp(a) != g]
    elif shape == "cycle":
        out = [(d, a) for (d, a) in cites if (a, d) in about and grp(a) is not None and grp(a) < g]
    elif shape == "far_in_d":
        out = [(d, a) for (d, a) in cites if grp(a) is not None and grp(a) == g
               and docs[d]["body"] is not None and "kqzt" in docs[d]["body"].split()]
    elif shape == "not_nofar":
        has = {d for (d, a) in cites}
        out = [(d,) for d in docs if d not in has]
    return sorted(set(tuple(t) for t in out))


def case(seed):
    r = random.Random(seed)
    d = os.path.join(ROOT, str(seed))
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    grp_index = r.random() < 0.5
    open(os.path.join(d, "schema.pg"), "w").write(schema(grp_index))
    limits = sorted(set(r.sample([1, 2, 3, 5, 10, 25], 2)))
    qf = os.path.join(d, "q.gq")
    open(qf, "w").write(query_file(limits))
    g = os.path.join(d, "g.omni")
    log = [f"seed {seed} grp_index={grp_index} limits={limits}"]

    def sh(args, ok=True):
        full = args + ["--target", g] if args[0] != "init" else args
        t0 = time.time()
        p = run(full)
        log.append(" ".join(a if len(a) < 160 else a[:160] + "..." for a in args)
                   + f"  -> rc={p.returncode} {time.time() - t0:.1f}s")
        if ok and p.returncode != 0:
            raise Mismatch(f"command failed: {' '.join(args)[:300]}\n{p.stderr[-1500:]}{p.stdout[-1500:]}\nLOG:\n" + "\n".join(log))
        return p

    sh(["init", "--schema", os.path.join(d, "schema.pg"), g])
    nd = r.randint(NMIN, NMAX)
    na = r.randint(10, max(11, nd // 3))
    ngrp = r.choice([2, 5, 20, 100, 400])
    nk = r.choice([3, 10, 50, 300])
    M = {"docs": {}, "A": {}, "cites": set(), "about": set(), "link": set()}
    branches = {"main": M}
    nextid = [0, 0]
    vecs_used = set()

    def body():
        if r.random() < 0.1:
            return None
        return " ".join(r.choice(WORDS) for _ in range(r.randint(1, 6)))

    def kval():
        return None if r.random() < 0.1 else r.randrange(nk)

    def vec():
        while True:
            v = tuple(r.randint(-8, 8) * 0.5 for _ in range(4))
            if v not in vecs_used:
                vecs_used.add(v)
                return list(v)

    def new_docs(cnt):
        rows = {}
        for _ in range(cnt):
            s = f"d{nextid[0]:06d}"
            nextid[0] += 1
            rows[s] = {"body": body(), "k": kval(), "v": vec()}
        return rows

    def new_as(cnt):
        rows = {}
        for _ in range(cnt):
            s = f"a{nextid[1]:06d}"
            nextid[1] += 1
            rows[s] = {"grp": None if r.random() < 0.1 else r.randrange(ngrp)}
        return rows

    def new_edges(m, cnt):
        ds, as_ = sorted(m["docs"]), sorted(m["A"])
        out = {"cites": set(), "about": set(), "link": set()}
        if not ds:
            return out
        for _ in range(cnt):
            kind = r.choices(["cites", "about", "link"], [3, 2, 2])[0]
            if kind == "cites" and as_:
                e = (r.choice(ds), r.choice(as_))
            elif kind == "about" and as_:
                e = (r.choice(as_), r.choice(ds))
            elif kind == "link" and len(ds) > 1:
                a, b = r.sample(ds, 2)
                e = (a, b)
            else:
                continue
            if e not in m[kind] and e not in out[kind]:
                out[kind].add(e)
        return out

    def write_batch(lines):
        f = os.path.join(d, "batch.jsonl")
        open(f, "w").write("\n".join(lines) + "\n")
        return f

    def doc_line(s, v):
        data = {"slug": s, "v": v["v"], "b": "base64:AAEC"}
        if v["body"] is not None:
            data["body"] = v["body"]
        if v["k"] is not None:
            data["k"] = v["k"]
        return json.dumps({"type": "Doc", "data": data})

    def a_line(s, v):
        data = {"slug": s}
        if v["grp"] is not None:
            data["grp"] = v["grp"]
        return json.dumps({"type": "A", "data": data})

    def edge_lines(es):
        out = []
        for kind, name in (("cites", "Cites"), ("about", "About"), ("link", "Link")):
            for (s, t) in sorted(es[kind]):
                out.append(json.dumps({"edge": name, "from": s, "to": t, "data": {}}))
        return out

    def load(br, lines, mode):
        # a load holds at most 8,192 entities per touched type (false alarm 11)
        for i in range(0, len(lines), 4000):
            sh(["load", "--data", write_batch(lines[i:i + 4000]), "--mode", mode, "--branch", br])

    # initial load: nodes, then edges
    docs, as_ = new_docs(nd), new_as(na)
    load("main", [a_line(s, v) for s, v in sorted(as_.items())] + [doc_line(s, v) for s, v in sorted(docs.items())], "append")
    M["docs"].update(docs)
    M["A"].update(as_)
    es = new_edges(M, r.randint(nd, nd * 3))
    load("main", edge_lines(es), "append")
    for kk in es:
        M[kk] |= es[kk]
    if r.random() < 0.6:
        sh(["index", "build"])
    check(sh, qf, "main", M, r, log, "after load", limits, ngrp, nk)

    branch = None
    for step in range(r.randint(4, 9)):
        br = branch if branch and r.random() < 0.6 else "main"
        m = branches[br]
        op = r.choices(["upd_body", "merge_docs", "del_docs", "del_as", "add_edges", "del_edges", "index", "optimize",
                        "branch", "mergeback", "upd_grp"], [4, 2, 1, 1, 2, 1, 2, 1, 1, 1, 2])[0]
        if op == "upd_body" and m["docs"]:
            ss = r.sample(sorted(m["docs"]), min(len(m["docs"]), r.randint(1, 60)))
            nb = " ".join(r.choice(WORDS) for _ in range(r.randint(1, 4)))
            where = "slug in [" + ", ".join(f'"{s}"' for s in ss) + "]"
            sh(["mutate", "-e", f'query u() {{ update Doc set {{ body: "{nb}" }} where {where} }}', "--branch", br])
            for s in ss:
                m["docs"][s] = dict(m["docs"][s], body=nb)
        elif op == "upd_grp" and m["A"]:
            ss = r.sample(sorted(m["A"]), min(len(m["A"]), r.randint(1, 30)))
            ng = r.randrange(ngrp)
            where = "slug in [" + ", ".join(f'"{s}"' for s in ss) + "]"
            sh(["mutate", "-e", f"query u() {{ update A set {{ grp: {ng} }} where {where} }}", "--branch", br])
            for s in ss:
                m["A"][s] = {"grp": ng}
        elif op == "merge_docs" and m["docs"]:
            rows = {}
            for s in r.sample(sorted(m["docs"]), min(len(m["docs"]), r.randint(1, 200))):
                rows[s] = {"body": body(), "k": kval(), "v": m["docs"][s]["v"]}
            rows.update(new_docs(r.randint(0, 80)))
            load(br, [doc_line(s, v) for s, v in sorted(rows.items())], "merge")
            m["docs"].update(rows)
        elif op == "del_docs" and m["docs"]:
            x = r.randrange(nk)
            sh(["mutate", "-e", f"query x() {{ delete Doc where k = {x} }}", "--branch", br])
            gone = {s for s, v in m["docs"].items() if v["k"] == x}
            for s in gone:
                del m["docs"][s]
            m["cites"] = {e for e in m["cites"] if e[0] not in gone}
            m["about"] = {e for e in m["about"] if e[1] not in gone}
            m["link"] = {e for e in m["link"] if e[0] not in gone and e[1] not in gone}
        elif op == "del_as" and m["A"]:
            x = r.randrange(ngrp)
            sh(["mutate", "-e", f"query x() {{ delete A where grp = {x} }}", "--branch", br])
            gone = {s for s, v in m["A"].items() if v["grp"] == x}
            for s in gone:
                del m["A"][s]
            m["cites"] = {e for e in m["cites"] if e[1] not in gone}
            m["about"] = {e for e in m["about"] if e[0] not in gone}
        elif op == "add_edges":
            es = new_edges(m, r.randint(1, 400))
            load(br, edge_lines(es), "append")
            for kk in es:
                m[kk] |= es[kk]
        elif op == "del_edges" and m["cites"]:
            src = r.choice(sorted(m["cites"]))[0]
            sh(["mutate", "-e", f'query x() {{ delete Cites where @src = "{src}" }}', "--branch", br])
            m["cites"] = {e for e in m["cites"] if e[0] != src}
        elif op == "index":
            sh(["index", "build", "--branch", br])
        elif op == "optimize":
            sh(["optimize"])
        elif op == "branch" and branch is None:
            branch = f"feat{step}"
            sh(["branch", "create", branch, "--from", "main"])
            branches[branch] = clone(M)
            branches["__base"] = clone(M)
            continue
        elif op == "mergeback" and branch is not None:
            res = merge3(branches["__base"], branches["main"], branches[branch])
            p = sh(["branch", "merge", branch, "--into", "main", "--json"], ok=False)
            if p.returncode == 0:
                if res is None:
                    raise Mismatch("merge succeeded where the model saw an entity conflict\nLOG:\n" + "\n".join(log))
                M = branches["main"] = res
                del branches[branch], branches["__base"]
                branch = None
                check(sh, qf, "main", M, r, log, f"after mergeback step {step}", limits, ngrp, nk)
            else:
                if res is not None:
                    raise Mismatch(f"merge refused where the model saw no conflict:\n{p.stdout[-1500:]}{p.stderr[-800:]}\nLOG:\n" + "\n".join(log))
                return finish(d)
            continue
        else:
            continue
        check(sh, qf, br, m, r, log, f"after {op} step {step} on {br}", limits, ngrp, nk)
    for br in list(branches):
        if not br.startswith("__"):
            check(sh, qf, br, branches[br], r, log, "final", limits, ngrp, nk, thorough=True)
    finish(d)


def clone(m):
    return {"docs": {s: dict(v) for s, v in m["docs"].items()}, "A": {s: dict(v) for s, v in m["A"].items()},
            "cites": set(m["cites"]), "about": set(m["about"]), "link": set(m["link"])}


def merge3(base, ours, theirs):
    """Entity-level three-way merge; None on a conflict. Edges are unkeyed, so
    an edge is an entity by its own id: the model keys it by endpoints, which
    the generator keeps unique per side, so only a delete on one side and the
    same pair re-added on the other could diverge; the generator never re-adds
    a pair a side has seen, so set algebra suffices. A cascade that removes an
    edge the other side kept unchanged is a delete; an edge the other side
    added to a node this side deleted is an orphan, which the merge refuses."""
    res = {}
    for kind in ("docs", "A"):
        b, o, t = base[kind], ours[kind], theirs[kind]
        out = {}
        for k in set(b) | set(o) | set(t):
            bv, ov, tv = b.get(k), o.get(k), t.get(k)
            if ov == tv:
                v = ov
            elif ov == bv:
                v = tv
            elif tv == bv:
                v = ov
            else:
                return None
            if v is not None:
                out[k] = v
        res[kind] = out
    for kind in ("cites", "about", "link"):
        b, o, t = base[kind], ours[kind], theirs[kind]
        res[kind] = (b & o & t) | (o - b) | (t - b)
    for (s, d_) in res["cites"]:
        if s not in res["docs"] or d_ not in res["A"]:
            return None
    for (s, d_) in res["about"]:
        if s not in res["A"] or d_ not in res["docs"]:
            return None
    for (s, d_) in res["link"]:
        if s not in res["docs"] or d_ not in res["docs"]:
            return None
    return res


def finish(d):
    if not os.environ.get("SF_KEEP"):
        shutil.rmtree(d, ignore_errors=True)


def qrows(sh, qf, br, name, params, ok=True):
    p = sh(["query", name, "--query", qf, "--branch", br, "--params", json.dumps(params), "--json"], ok=ok)
    if p.returncode != 0:
        return None, p
    return json.loads(p.stdout)["rows"], p


def tup(row, binds):
    return tuple([row["d.slug"]] + [row[f"{b}.slug"] for b in binds])


def check(sh, qf, br, M, r, log, where, limits, ngrp, nk, thorough=False):
    def fail(msg):
        raise Mismatch(f"{where} on {br}: {msg}\nLOG:\n" + "\n".join(log))

    words = r.sample(WORDS, 4 if thorough else 2)
    u_scores = {}
    for w in words:
        rows, p = qrows(sh, qf, br, "u_bm", {"q": w}, ok=False)
        if rows is None:
            fail(f"unscoped bm25({w}) refused: {p.stderr[-600:]}")
        exp = sorted(s for s, v in M["docs"].items() if v["body"] is not None and w in v["body"].split())
        got = sorted(row["d.slug"] for row in rows)
        if got != exp:
            fail(f"unscoped bm25({w}): missing {sorted(set(exp) - set(got))[:5]} extra {sorted(set(got) - set(exp))[:5]}")
        sc = [row["s"] for row in rows]
        desc = all(sc[i] >= sc[i + 1] for i in range(len(sc) - 1))
        asc = all(sc[i] <= sc[i + 1] for i in range(len(sc) - 1))
        if not (desc or asc):
            fail(f"unscoped bm25({w}) rows not ordered by score: {sc[:10]}")
        u_scores[w] = ({row["d.slug"]: row["s"] for row in rows}, desc)
    qv = [r.randint(-8, 8) * 0.5 for _ in range(4)]
    rows, p = qrows(sh, qf, br, "u_nn", {"vec": qv})
    u_dist = {row["d.slug"]: row["s"] for row in rows}
    if sorted(u_dist) != sorted(M["docs"]):
        fail(f"unscoped nearest: {len(u_dist)} rows for {len(M['docs'])} docs")

    shapes = list(SHAPES) if thorough else r.sample(list(SHAPES), 4)
    for shape in shapes:
        clauses, binds, params = SHAPES[shape]
        # selective and unselective parameters
        p = {}
        if "g" in params:
            p["g"] = r.choice([r.randrange(ngrp), 0, ngrp // 2, ngrp])
        if "x" in params:
            p["x"] = r.choice([r.randrange(nk), 1, nk])
        exp_t = model_tuples(shape, M, p)
        rows, _ = qrows(sh, qf, br, f"n_{shape}", p)
        got_t = sorted(tup(row, binds) for row in rows)
        if got_t != exp_t:
            fail(f"traversal n_{shape} {p}: expected {len(exp_t)} got {len(got_t)}; missing {sorted(set(exp_t) - set(got_t))[:5]} "
                 f"extra {sorted(set(got_t) - set(exp_t))[:5]} dup {len(got_t) - len(set(got_t))}")
        for w in words:
            pw = dict(p, q=w)
            has = lambda t: M["docs"][t[0]]["body"] is not None and w in M["docs"][t[0]]["body"].split()
            exp_m = sorted(t for t in exp_t if has(t))
            rows, _ = qrows(sh, qf, br, f"m_{shape}", pw)
            got_m = sorted(tup(row, binds) for row in rows)
            if got_m != exp_m:
                fail(f"search m_{shape} {pw}: expected {len(exp_m)} got {len(got_m)}; missing {sorted(set(exp_m) - set(got_m))[:5]} extra {sorted(set(got_m) - set(exp_m))[:5]}")
            us, desc = u_scores[w]
            rows, _ = qrows(sh, qf, br, f"b_{shape}", pw)
            got_b = sorted((tup(row, binds), row["s"]) for row in rows)
            exp_b = sorted((t, us[t[0]]) for t in exp_m)
            if got_b != exp_b:
                diff = [(a, b) for a, b in zip(got_b, exp_b) if a != b][:5]
                fail(f"bm25 b_{shape} {pw}: expected {len(exp_b)} rows got {len(got_b)}; first differences (got, expected-from-unscoped) {diff}; "
                     f"missing {sorted(set(exp_b) - set(got_b))[:3]} extra {sorted(set(got_b) - set(exp_b))[:3]}")
            for L in limits:
                rows, _ = qrows(sh, qf, br, f"bl{L}_{shape}", pw)
                got = [(tup(row, binds), row["s"]) for row in rows]
                want_scores = sorted((s for _, s in exp_b), reverse=desc)[:L]
                got_scores = sorted((s for _, s in got), reverse=desc)
                if got_scores != want_scores or any(g not in set(exp_b) for g in got):
                    fail(f"bm25 bl{L}_{shape} {pw}: got {got[:L]} expected best scores {want_scores} "
                         f"(rows not in scoped answer: {[g for g in got if g not in set(exp_b)][:3]})")
        for L in ([] if "search(" in clauses else limits):
            rows, _ = qrows(sh, qf, br, f"nl{L}_{shape}", dict(p, vec=qv))
            got = [(tup(row, binds), row["s"]) for row in rows]
            exp_n = [(t, u_dist[t[0]]) for t in exp_t]
            want = sorted(s for _, s in exp_n)[:L]
            if sorted(s for _, s in got) != want or any(g not in set(exp_n) for g in got):
                fail(f"nearest nl{L}_{shape} {p} vec={qv}: got {got[:L]} expected best distances {want} "
                     f"(rows not in scoped answer: {[g for g in got if g not in set(exp_n)][:3]})")
    if r.random() < 0.3 or thorough:
        shape = r.choice(list(SHAPES))
        clauses, binds, params = SHAPES[shape]
        src = f"explain query e{sig(params + ('q',))} {{ match {{ $d: Doc\n {clauses} }} {ret(binds, 'bm25($d.body, $q)')} order {{ bm25($d.body, $q) }} limit 5 }}"
        ep = {"q": r.choice(WORDS)}
        if "g" in params:
            ep["g"] = r.randrange(ngrp)
        if "x" in params:
            ep["x"] = r.randrange(nk)
        p = sh(["query", "-e", src, "--branch", br, "--params", json.dumps(ep), "--json"], ok=False)
        if p.returncode != 0:
            fail(f"explain of {shape} failed: {p.stderr[-800:]} {p.stdout[-800:]}")
        doc = json.loads(p.stdout)
        trees = {row.get("tree") for row in doc.get("rows", [])}
        if not {"logical", "physical", "plan"} <= trees:
            fail(f"explain of {shape} lacks trees: {trees}")


def main():
    start, count = int(sys.argv[1]), int(sys.argv[2])
    os.makedirs(ROOT, exist_ok=True)
    os.makedirs(FAIL, exist_ok=True)
    fails = 0
    for seed in range(start, start + count):
        t0 = time.time()
        try:
            case(seed)
            print(f"seed {seed} ok {time.time() - t0:.0f}s", flush=True)
        except Mismatch as e:
            fails += 1
            print(f"seed {seed} MISMATCH\n{e}\n", flush=True)
            open(os.path.join(FAIL, f"{seed}.txt"), "w").write(str(e))
        except Exception as ex:
            fails += 1
            import traceback
            print(f"seed {seed} ERROR {ex}\n{traceback.format_exc()}", flush=True)
    print(f"done fails={fails}")


if __name__ == "__main__":
    main()
