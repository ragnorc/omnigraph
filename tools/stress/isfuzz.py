#!/usr/bin/env python3
"""Index status (#1628, contract maintain:4) against a model of each branch.

Random schemas declare BTREE @index scalars, full-text @index Strings, vector
@index properties, and declarations that must be `unsupported` (an @index on an
edge property, a multi-property @index, a type-level @index on a list). Random
histories run append and merge loads, column-patch updates of indexed and
unindexed properties, deletes, `index build`, `optimize`,
`index rebuild --kind full-text`, branches with writes and merges, and a schema
apply that adds an @index. After every step on a branch:

- the report has exactly one row per declared index, `unsupported` exactly for
  the declarations the docs name, and `@id`/`@src`/`@dst` per table;
- entities_indexed + entities_unindexed is the live count of the type;
- the state agrees with the counts (current covers everything, missing covers
  nothing, an empty type is current, unbuildable only with no vector);
- reading the status twice gives the same report and moves no head;
- types the step did not touch keep their rows;
- a load receipt's indexes_not_current is the status at the load's commit
  restricted to the touched types, minus current and unsupported (a vector
  index the receipt cannot train-check reads `missing`);
- after `index build` every BTREE and vector index with data is current and a
  full-text index is current or lagging with remedy full_text_rebuild; after
  `index rebuild --kind full-text` every full-text index is current;
- filters, full-text searches and nearest answer the same before and after
  maintenance, and the filters equal the model (E7);
- a fresh branch reports what its fork point reported;
- `upgrade --check` counts per branch equal the tallies of the reports.

SERVED=1 runs the seed against a served cluster instead: status through
GET /graphs/g/index-status compared with the direct CLI read of the root, the
/readyz index_counts compared with the tally of main, and concurrent loads
whose receipts must describe their own commit.

Usage: OG=... [OGS=...] isfuzz.py <first seed> <count>"""
import json, os, random, shutil, signal, subprocess, sys, threading, time, urllib.request, urllib.error

OG = os.environ.get("OG", "omnigraph")
OGS = os.environ.get("OGS", "omnigraph-server")
SERVED = os.environ.get("SERVED") == "1"
VERB = os.environ.get("VERB") == "1"
BIG = int(os.environ.get("BIG", "1"))  # multiplies the rows of each generated load
WORDS = ["alpha", "beta", "gamma", "delta", "omega", "kappa"]
failures = []
stats = {}


def stat(k, n=1):
    stats[k] = stats.get(k, 0) + n


def run(args, check=True):
    p = subprocess.run([OG] + args, capture_output=True, text=True, timeout=600)
    out = None
    try:
        out = json.loads(p.stdout) if p.stdout.strip() else None
    except Exception:
        out = None
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:3])} exit {p.returncode}: {p.stdout[-600:]} {p.stderr[-600:]}")
    return p.returncode, out, p.stdout + p.stderr


class Fail(Exception):
    pass


# ---------------- schema ----------------

def gen_schema(r):
    types = []
    for i in range(r.randint(1, 3)):
        t = {"name": f"T{i}", "ints": [], "fts": [], "vec": None, "plain": [], "list": None,
             "composite": None, "listidx": False}
        for j in range(r.randint(0, 2)):
            t["ints"].append(f"n{j}")
        if r.random() < 0.6:
            t["fts"].append("txt")
        if r.random() < 0.5:
            t["vec"] = "v"
        t["vecnull"] = r.random() < 0.4
        t["plain"] = ["p0", "q0"] if r.random() < 0.5 else ["p0"]
        if r.random() < 0.4:
            t["list"] = "tags"
            t["listidx"] = r.random() < 0.6
        if r.random() < 0.3 and len(t["plain"]) == 2:
            t["composite"] = ("p0", "q0")
        types.append(t)
    edges = []
    for k in range(r.randint(0, 2)):
        a, b = r.choice(types)["name"], r.choice(types)["name"]
        edges.append({"name": f"E{k}", "src": a, "dst": b, "w": r.random() < 0.6})
    return types, edges


def render(types, edges, extra=None):
    """extra: set of (type, prop) whose plain property gains @index"""
    extra = extra or set()
    out = []
    for t in types:
        out.append(f"node {t['name']} {{")
        out.append("  slug: String @key")
        for p in t["ints"]:
            out.append(f"  {p}: I32? @index")
        for p in t["fts"]:
            out.append(f"  {p}: String? @index")
        if t["vec"]:
            out.append(f"  {t['vec']}: Vector(2)? @index")
        for p in t["plain"]:
            out.append(f"  {p}: I32?" + (" @index" if (t["name"], p) in extra else ""))
        if t["list"]:
            out.append(f"  {t['list']}: [String]?")
        if t["composite"]:
            out.append(f"  @index({t['composite'][0]}, {t['composite'][1]})")
        if t["listidx"]:
            out.append(f"  @index({t['list']})")
        out.append("}")
    for e in edges:
        body = " {\n  w: I32? @index\n}" if e["w"] else ""
        out.append(f"edge {e['name']}: {e['src']} -> {e['dst']}{body}")
    return "\n".join(out) + "\n"


def expected_rows(types, edges, extra):
    """(type_key, property, kind, unsupported?) for every declared index"""
    exp = set()
    for t in types:
        tk = f"node:{t['name']}"
        exp.add((tk, "@id", "btree", False))
        exp.add((tk, "slug", "full_text", False))
        for p in t["ints"]:
            exp.add((tk, p, "btree", False))
        for p in t["fts"]:
            exp.add((tk, p, "full_text", False))
        if t["vec"]:
            exp.add((tk, t["vec"], "vector", False))
        for p in t["plain"]:
            if (t["name"], p) in extra:
                exp.add((tk, p, "btree", False))
        if t["composite"]:
            exp.add((tk, ",".join(t["composite"]), "btree", True))
        if t["listidx"]:
            exp.add((tk, t["list"], None, True))
    for e in edges:
        tk = f"edge:{e['name']}"
        for p in ("@id", "@src", "@dst"):
            exp.add((tk, p, "btree", False))
        if e["w"]:
            exp.add((tk, "w", "btree", True))
    return exp


# ---------------- model rows ----------------

def new_row(r, t, slug):
    d = {"slug": slug}
    for p in t["ints"] + t["plain"]:
        d[p] = r.choice([None, r.randint(-3, 5)]) if r.random() < 0.3 else r.randint(-3, 5)
    for p in t["fts"]:
        d[p] = None if r.random() < 0.15 else " ".join(r.sample(WORDS, r.randint(1, 3)))
    if t["vec"]:
        d[t["vec"]] = None if (t.get("vecnull") or r.random() < 0.3) else [float(r.randint(-4, 4)), float(r.randint(-4, 4))]
    if t["list"]:
        d[t["list"]] = None if r.random() < 0.3 else r.sample(WORDS, r.randint(0, 2))
    return d


class Graph:
    """Direct graph or served cluster, one API for both."""

    def __init__(self, seed, served):
        self.seed, self.served = seed, served
        self.D = f"/tmp/og/isfuzz-{seed}"
        shutil.rmtree(self.D, ignore_errors=True)
        os.makedirs(self.D)
        self.G = f"{self.D}/g.omni"
        self.server = None

    # direct
    def tgt(self):
        if self.served:
            return ["--target", f"{self.D}/root", "--graph", "g"]
        return ["--target", self.G]


def one_live_count_per_type(rep):
    """Every index of one type is read from one snapshot, so all report the
    same live count (indexed + unindexed) for the type."""
    seen = {}
    for i in rep["indexes"]:
        ix, ux = i.get("entities_indexed"), i.get("entities_unindexed")
        if ix is None or ux is None:
            continue
        seen.setdefault(i["type_key"], set()).add(ix + ux)
    return {k: sorted(v) for k, v in seen.items() if len(v) > 1}


def unprobed(rep):
    """Known: og-stress-index-counts-unprobed-unbuildable. upgrade --check and
    /readyz read without the trainability probe, so `unbuildable` reads
    `missing` there. Map it so other differences still show."""
    out = json.loads(json.dumps(rep))
    for i in out["indexes"]:
        if i["state"] == "unbuildable":
            stat("known_unbuildable_counted_missing")
            i["state"] = "missing"
    return out


def tally(rep):
    c = {}
    for i in rep["indexes"]:
        c[i["state"]] = c.get(i["state"], 0) + 1
    return c


# ---------------- the fuzz loop ----------------

def one_seed(seed):
    r = random.Random(seed)
    types, edges = gen_schema(r)
    tmap = {t["name"]: t for t in types}
    extra = set()
    D = f"/tmp/og/isfuzz-{seed}"
    shutil.rmtree(D, ignore_errors=True)
    os.makedirs(D)
    G = f"{D}/g.omni"
    T = ["--target", G]
    open(f"{D}/s.pg", "w").write(render(types, edges, extra))
    trail = []

    def F(msg, **kw):
        failures.append((seed, msg, kw, trail[-8:]))
        print(f"FAIL seed={seed} {msg} {json.dumps(kw, default=str)[:1500]}\n  trail {trail[-8:]}", flush=True)
        raise Fail(msg)

    rc, out, txt = run(["init", "--schema", f"{D}/s.pg", G], check=False)
    if rc:
        F("init failed", out=txt[-800:])
    # model: branch -> type -> slug -> row ; edges: branch -> ename -> list of (src,dst,w)
    model = {"main": {t["name"]: {} for t in types}}
    emodel = {"main": {e["name"]: [] for e in edges}}
    seq = [0]

    def status(branch):
        rc, out, txt = run(["index", "status", "--branch", branch, "--json"] + T, check=False)
        if rc != 0 or not out:
            F("index status failed", branch=branch, out=txt[-800:])
        return out

    def key(i):
        return (i["type_key"], i["property"])

    def check_report(branch, rep, why):
        stat("status_checks")
        bad = one_live_count_per_type(rep)
        if bad:
            F("one report gives two live counts for a type", branch=branch, bad=bad)
        exp = expected_rows(types, edges, extra)
        got = {}
        for i in rep["indexes"]:
            if key(i) in got:
                F("duplicate row", branch=branch, row=i)
            got[key(i)] = i
        expk = {(a, b): (k, u) for a, b, k, u in exp}
        if set(got) != set(expk):
            F("declared index rows differ", branch=branch, why=why,
              missing=sorted(set(expk) - set(got)), extra=sorted(set(got) - set(expk)))
        for k, i in got.items():
            kind, unsup = expk[k]
            if unsup != (i["state"] == "unsupported"):
                F("unsupported mismatch", branch=branch, row=i, expected_unsupported=unsup)
            if kind and i["kind"] != kind:
                F("kind mismatch", branch=branch, row=i, expected=kind)
            if unsup:
                continue
            tname = k[0].split(":")[1]
            if k[0].startswith("node:"):
                live = len(model[branch][tname])
            else:
                live = len(emodel[branch][tname])
            st = i["state"]
            stat("state_" + st)
            ix, ux = i.get("entities_indexed"), i.get("entities_unindexed")
            if ix is not None and ux is not None and ix + ux != live:
                F("indexed + unindexed != live entities", branch=branch, why=why, row=i, live=live)
            if live == 0 and st != "current" and st != "incompatible":
                F("empty type not current", branch=branch, why=why, row=i)
            if st == "current" and ux not in (0, None):
                F("current with unindexed entities", branch=branch, why=why, row=i)
            if st == "missing" and ix not in (0, None):
                F("missing with indexed entities", branch=branch, why=why, row=i)
            if st == "lagging" and i.get("reason") == "uncovered_entities" and not ux:
                F("lagging uncovered_entities with nothing uncovered", branch=branch, why=why, row=i)
            if i["kind"] == "vector" and k[0].startswith("node:"):
                vp = tmap[tname]["vec"]
                nv = sum(1 for row in model[branch][tname].values() if row.get(vp) is not None)
                if st == "unbuildable" and nv:
                    F("unbuildable vector index with vectors present", branch=branch, row=i, vectors=nv)
                if live and not nv and st not in ("unbuildable",):
                    stat("note_vector_no_vectors_state_" + st)
                    if VERB:
                        print("note: vector with no vectors reads", st, i, flush=True)
        return got

    def status_checked(branch, why):
        a = status(branch)
        b = status(branch)
        if a != b:
            F("two status reads differ", branch=branch, a=a, b=b)
        check_report(branch, a, why)
        return a

    def rows_by_type(rep):
        d = {}
        for i in rep["indexes"]:
            d.setdefault(i["type_key"], []).append(i)
        return d

    def load(branch, mode, recs, touched):
        p = f"{D}/l{seq[0]}.jsonl"
        seq[0] += 1
        open(p, "w").write("\n".join(json.dumps(x) for x in recs) + "\n")
        rc, out, txt = run(["load", "--data", p, "--mode", mode, "--branch", branch, "--json"] + T, check=False)
        if rc:
            F("load failed", mode=mode, out=txt[-800:])
        stat("loads")
        return out

    def check_receipt(branch, receipt, touched_keys):
        if "index_check_error" in receipt and receipt.get("index_check_error"):
            F("load index_check_error", err=receipt["index_check_error"])
        rep = status(branch)
        if rep["graph_manifest_version"] != receipt["commit"]["graph_manifest_version"]:
            F("status version != load commit version", rep=rep["graph_manifest_version"], load=receipt["commit"])
        exp = []
        for i in rep["indexes"]:
            if i["type_key"] not in touched_keys or i["state"] in ("current", "unsupported"):
                continue
            j = dict(i)
            if j["state"] == "unbuildable":
                j = {"type_key": i["type_key"], "property": i["property"], "kind": i["kind"], "state": "missing"}
            exp.append(j)
        got = receipt.get("indexes_not_current")
        if got is None:
            F("receipt lacks indexes_not_current", receipt=receipt)
        ek = sorted((x["type_key"], x["property"], x["state"], x.get("entities_unindexed")) for x in exp)
        gk = sorted((x["type_key"], x["property"], x["state"], x.get("entities_unindexed")) for x in got)
        # an unbuildable vector reads missing in the receipt; its counts may differ, compare without them
        ek2 = sorted((a, b, c) for a, b, c, _ in ek)
        gk2 = sorted((a, b, c) for a, b, c, _ in gk)
        if ek2 != gk2:
            F("load receipt differs from status at its commit", expected=ek, got=gk)
        stat("receipt_checks")

    # query probes for E7
    def probes(branch):
        res = {}
        for t in types:
            for p in t["ints"] + [x for (tn, x) in extra if tn == t["name"]]:
                for k in (0, 2):
                    q = f"query q($k: I32) {{ match {{ $x: {t['name']} $x.{p} >= $k }} return {{ $x.slug }} }}"
                    rc, out, txt = run(["query", "-e", q, "--params", json.dumps({"k": k}), "--branch", branch, "--json"] + T, check=False)
                    got = sorted(rw["x.slug"] for rw in out["rows"]) if rc == 0 and out else ("ERR", txt[-200:])
                    want = sorted(s for s, rw in model[branch][t["name"]].items() if rw.get(p) is not None and rw[p] >= k)
                    if got != want:
                        F("filter answer differs from model", branch=branch, query=q, k=k, got=got, want=want)
                    res[(t["name"], p, k)] = got
            for p in t["fts"]:
                w = WORDS[seq[0] % len(WORDS)]
                q = f"query q($w: String) {{ match {{ $x: {t['name']} search($x.{p}, $w) }} return {{ $x.slug }} }}"
                rc, out, txt = run(["query", "-e", q, "--params", json.dumps({"w": w}), "--branch", branch, "--json"] + T, check=False)
                res[(t["name"], p, "fts", w)] = sorted(rw["x.slug"] for rw in out["rows"]) if rc == 0 and out else ("ERR", out.get("code") if out else txt[-120:])
            if t["vec"]:
                n = len(model[branch][t["name"]]) + 1
                q = f"query q($v: Vector(2)) {{ match {{ $x: {t['name']} }} return {{ $x.slug }} order {{ nearest($x.{t['vec']}, $v) }} limit {n} }}"
                rc, out, txt = run(["query", "-e", q, "--params", json.dumps({"v": [0.5, 0.25]}), "--branch", branch, "--json"] + T, check=False)
                got = sorted(rw["x.slug"] for rw in out["rows"]) if rc == 0 and out else ("ERR", txt[-200:])
                want = sorted(s for s, rw in model[branch][t["name"]].items() if rw.get(t["vec"]) is not None)
                if got != want:
                    F("nearest (all rows) differs from model", branch=branch, got=got, want=want)
                res[(t["name"], "nearest")] = got
        stat("probe_sets")
        return res

    def resync(branch):
        rc, out, txt = run(["export", "--branch", branch] + T, check=False)
        if rc:
            F("export failed", out=txt[-600:])
        m = {t["name"]: {} for t in types}
        em = {e["name"]: [] for e in edges}
        for line in txt.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            o = json.loads(line)
            if "type" in o and o["type"] in m:
                d = dict(o["data"])
                m[o["type"]][d["slug"]] = d
            elif "edge" in o and o["edge"] in em:
                em[o["edge"]].append((o.get("from"), o.get("to")))
        model[branch], emodel[branch] = m, em

    branches = ["main"]
    live_branches = ["main"]
    prev = {"main": status_checked("main", "init")}
    nsteps = r.randint(10, 22)
    nslug = [0]
    for step in range(nsteps):
        b = r.choice(live_branches)
        op = r.choices(["append", "merge", "update", "delete", "build", "optimize", "ftrebuild", "branch", "mergeb", "apply", "edges"],
                       [5, 3, 4, 2, 3, 1, 1, 2, 2, 1, 2])[0]
        if op == "optimize":
            b = "main"  # optimize has no --branch: it runs on main
        trail.append((step, b, op))
        before = prev.get(b) or status_checked(b, "pre")
        touched = set()
        maint = False
        if op in ("append", "merge"):
            t = r.choice(types)
            recs = []
            if op == "append" or not model[b][t["name"]]:
                for _ in range(r.randint(1, 6) * BIG):
                    nslug[0] += 1
                    s = f"s{nslug[0]}"
                    row = new_row(r, t, s)
                    model[b][t["name"]][s] = row
                    recs.append({"type": t["name"], "data": row})
                mode = "append"
            else:
                mode = "merge"
                for s in r.sample(sorted(model[b][t["name"]]), min(len(model[b][t["name"]]), r.randint(1, 3))):
                    row = new_row(r, t, s)
                    model[b][t["name"]][s] = row
                    recs.append({"type": t["name"], "data": row})
                if r.random() < 0.5:
                    nslug[0] += 1
                    s = f"s{nslug[0]}"
                    row = new_row(r, t, s)
                    model[b][t["name"]][s] = row
                    recs.append({"type": t["name"], "data": row})
            touched.add(f"node:{t['name']}")
            receipt = load(b, mode, recs, touched)
            check_receipt(b, receipt, touched)
        elif op == "edges" and edges:
            e = r.choice(edges)
            srcs, dsts = sorted(model[b][e["src"]]), sorted(model[b][e["dst"]])
            if not srcs or not dsts:
                continue
            recs = []
            for _ in range(r.randint(1, 4)):
                rec = {"edge": e["name"], "from": r.choice(srcs), "to": r.choice(dsts), "data": {}}
                if e["w"]:
                    rec["data"]["w"] = r.randint(0, 3)
                recs.append(rec)
                emodel[b][e["name"]].append((rec["from"], rec["to"]))
            touched.add(f"edge:{e['name']}")
            receipt = load(b, "append", recs, touched)
            check_receipt(b, receipt, touched)
        elif op == "update":
            t = r.choice(types)
            if not model[b][t["name"]]:
                continue
            props = t["ints"] + t["plain"] + t["fts"] + ([t["vec"]] if t["vec"] else [])
            p = r.choice(props)
            s = r.choice(sorted(model[b][t["name"]]))
            if p in t["fts"]:
                v, ty = " ".join(r.sample(WORDS, 2)), "String"
            elif p == t["vec"]:
                if t.get("vecnull"):
                    continue
                v, ty = [float(r.randint(-4, 4)), 1.0], "Vector(2)"
            else:
                v, ty = r.randint(-3, 5), "I32"
            q = f"query u($s: String, $v: {ty}) {{ update {t['name']} set {{ {p}: $v }} where slug = $s }}"
            rc, out, txt = run(["mutate", "-e", q, "--params", json.dumps({"s": s, "v": v}), "--branch", b, "--json"] + T, check=False)
            if rc:
                F("update failed", out=txt[-600:])
            model[b][t["name"]][s][p] = v
            touched.add(f"node:{t['name']}")
            stat("updates")
        elif op == "delete":
            t = r.choice(types)
            if not model[b][t["name"]]:
                continue
            s = r.choice(sorted(model[b][t["name"]]))
            q = f"query d($s: String) {{ delete {t['name']} where slug = $s }}"
            rc, out, txt = run(["mutate", "-e", q, "--params", json.dumps({"s": s}), "--branch", b, "--json"] + T, check=False)
            if rc:
                F("delete failed", out=txt[-600:])
            del model[b][t["name"]][s]
            touched.add(f"node:{t['name']}")
            for e in edges:
                n0 = len(emodel[b][e["name"]])
                if (e["src"] == t["name"]) or (e["dst"] == t["name"]):
                    emodel[b][e["name"]] = [(x, y) for (x, y) in emodel[b][e["name"]]
                                            if not ((e["src"] == t["name"] and x == s) or (e["dst"] == t["name"] and y == s))]
                if len(emodel[b][e["name"]]) != n0:
                    touched.add(f"edge:{e['name']}")
            stat("deletes")
        elif op in ("build", "optimize", "ftrebuild"):
            maint = True
            pb = probes(b)
            args = {"build": ["index", "build"], "optimize": ["optimize"],
                    "ftrebuild": ["index", "rebuild", "--kind", "full-text"]}[op]
            rc, out, txt = run(args + ["--branch", b, "--json"] + T, check=False) if op != "optimize" else \
                run(args + ["--json"] + T, check=False)
            if rc:
                if op == "optimize" and b != "main":
                    stat("optimize_on_branch_refused")
                    continue
                F(f"{op} failed", out=txt[-800:])
            stat(op)
            pa = probes(b)
            if pa != pb:
                diff = {str(k): (pb.get(k), pa.get(k)) for k in set(pb) | set(pa) if pb.get(k) != pa.get(k)}
                F(f"answers changed across {op} (E7)", diff=diff)
        elif op == "branch":
            if len(live_branches) >= 3:
                continue
            nb = f"br{step}"
            src = r.choice(live_branches)
            rc, out, txt = run(["branch", "create", nb, "--from", src, "--json"] + T, check=False)
            if rc:
                F("branch create failed", out=txt[-600:])
            model[nb] = json.loads(json.dumps(model[src]))
            emodel[nb] = json.loads(json.dumps(emodel[src]))
            live_branches.append(nb)
            a = status_checked(nb, "fresh branch")
            sref = status(src)
            if [i for i in a["indexes"]] != [i for i in sref["indexes"]]:
                F("fresh branch status differs from its source", src=src, nb=nb, a=a["indexes"], s=sref["indexes"])
            prev[nb] = a
            stat("branches")
            continue
        elif op == "mergeb":
            others = [x for x in live_branches if x != "main"]
            if not others:
                continue
            src = r.choice(others)
            rc, out, txt = run(["branch", "merge", src, "--into", "main", "--json"] + T, check=False)
            if rc:
                # conflicts are possible: merge refuses divergent updates of one entity; drop the branch
                stat("merge_refused")
            else:
                # three-way: main = main + branch changes; we only keep model exact when main did not move
                stat("merges")
            # resync main's model from an export (merge semantics are tested elsewhere)
            rc2, out2, txt2 = run(["branch", "delete", src, "--json"] + T, check=False)
            live_branches.remove(src)
            del model[src]
            del emodel[src]
            prev.pop(src, None)
            resync("main")
            b = "main"
            prev["main"] = status_checked("main", "after merge")
            continue
        elif op == "apply":
            if live_branches != ["main"]:
                continue
            cands = [(t["name"], p) for t in types for p in t["plain"] if (t["name"], p) not in extra
                     and not (t["composite"] and p in t["composite"])]
            if not cands:
                continue
            added = r.choice(cands)
            extra.add(added)
            open(f"{D}/s.pg", "w").write(render(types, edges, extra))
            rc, out, txt = run(["schema", "apply", "--schema", f"{D}/s.pg", "--json"] + T, check=False)
            if rc:
                F("schema apply adding @index failed", out=txt[-800:])
            stat("applies")
            maint = True
        else:
            continue
        after = status_checked(b, op)
        # untouched types keep their rows
        if not maint:
            bt, at = rows_by_type(before), rows_by_type(after)
            for tk in bt:
                if tk not in touched and bt[tk] != at.get(tk):
                    F("status of an untouched type changed", op=op, type=tk, before=bt[tk], after=at.get(tk))
        if op == "build":
            for i in after["indexes"]:
                if i["state"] in ("unsupported", "unbuildable", "current"):
                    continue
                if i["kind"] == "full_text" and i["state"] == "lagging" and i.get("remedy") == "full_text_rebuild":
                    continue
                if i["kind"] == "vector" and i["state"] == "lagging":
                    tn = i["type_key"].split(":")[1]
                    vp = tmap[tn]["vec"]
                    if not any(rw.get(vp) is not None for rw in model[b][tn].values()):
                        stat("known_vector_lagging_without_vectors")
                        continue
                F("index not current after index build", row=i)
        if op == "ftrebuild":
            for i in after["indexes"]:
                if i["kind"] == "full_text" and i["state"] not in ("current", "unsupported"):
                    F("full-text index not current after rebuild", row=i)
        if op == "apply":
            for i in after["indexes"]:
                tn, p = i["type_key"].split(":")[1], i["property"]
                if (tn, p) == added and i["state"] not in ("missing", "current"):
                    F("new @index neither missing nor current", row=i)
        prev[b] = after

    # upgrade --check counts per branch
    rc, out, txt = run(["upgrade", "--check", "--json"] + T, check=False)
    if rc == 0 and out:
        secs = (out.get("indexes") or {}).get("branches")
        if secs is None:
            F("upgrade --check has no indexes section", out=out)
        seen = set()
        for ent in secs:
            br = ent.get("branch")
            seen.add(br)
            if br in live_branches:
                want = tally(unprobed(status(br)))
                got = {k: v for k, v in (ent.get("states") or {}).items() if v}
                if got != want or not ent.get("checked"):
                    F("upgrade --check counts differ from status", branch=br, got=ent, want=want)
                stat("upgrade_check_branches")
        if set(live_branches) - seen:
            F("upgrade --check omits a live branch", live=live_branches, seen=sorted(seen))
    else:
        stat("upgrade_check_refused")
        if VERB:
            print("upgrade --check:", rc, txt[-300:])
    return


# ---------------- served mode ----------------

POLICY = """version: 1
groups:
  ops: [act-a]
rules:
  - id: branch-actions
    allow:
      actors: { group: ops }
      actions: [read, export, change, maintain]
      branch_scope: any
  - id: graph-actions
    allow:
      actors: { group: ops }
      actions: [reclaim, invoke_query]
  - id: branch-to-branch
    allow:
      actors: { group: ops }
      actions: [branch_create, branch_merge, branch_delete]
      target_branch_scope: any
"""


def ulid():
    import secrets
    t = int(time.time() * 1000)
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    v = (t << 80) | secrets.randbits(80)
    out = ""
    for _ in range(26):
        out = alphabet[v & 31] + out
        v >>= 5
    return out


def free_port(first):
    import socket
    for k in range(100):
        port = 19200 + (first - 19200 + k) % 100
        with socket.socket() as so:
            try:
                so.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("no free port in 19200-19299")


def served_seed(seed):
    r = random.Random(seed)
    types, edges = gen_schema(r)
    D = f"/tmp/og/isfuzz-s{seed}"
    ROOT = f"{D}/root"
    PORT = free_port(19200 + seed % 100)
    BASE = f"http://127.0.0.1:{PORT}"
    shutil.rmtree(D, ignore_errors=True)
    os.makedirs(ROOT)
    open(f"{D}/g.pg", "w").write(render(types, edges))
    open(f"{D}/policy.yaml", "w").write(POLICY)
    open(f"{D}/cluster.yaml", "w").write(
        "version: 1\nmetadata:\n  name: isfuzz\ngraphs:\n  g:\n    schema: g.pg\n"
        "policies:\n  gp:\n    file: policy.yaml\n    applies_to: [g]\n")
    trail = []

    def F(msg, **kw):
        failures.append((seed, msg, kw, trail[-8:]))
        print(f"FAIL served seed={seed} {msg} {json.dumps(kw, default=str)[:1500]}\n  trail {trail[-8:]}", flush=True)
        raise Fail(msg)

    rc, out, txt = run(["cluster", "apply", "--target", ROOT, "--config", D, "--json"], check=False)
    if rc:
        F("cluster apply failed", out=txt[-800:])
    # release a retained admission lock, as bcat.py does
    rc, st, txt = run(["cluster", "status", "--target", ROOT, "--json"], check=False)
    import re
    for lid in re.findall(r'"lock_id": "([^"]+)"', txt):
        run(["cluster", "force-unlock", lid, "--target", ROOT, "--yes"], check=False)

    def http(method, path, body=None, timeout=120, auth=True):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(BASE + path, data=data, method=method)
        if auth:
            req.add_header("Authorization", "Bearer tok-a")
        req.add_header("Omnigraph-Http-Api", "0.14")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                b = resp.read()
                return resp.status, json.loads(b or b"null")
        except urllib.error.HTTPError as e:
            b = e.read()
            try:
                return e.code, json.loads(b)
            except Exception:
                return e.code, {"raw": b.decode()[:300]}
        except Exception as e:
            return None, {"exc": repr(e)[:200]}

    env = dict(os.environ)
    env["OMNIGRAPH_SERVER_BEARER_TOKENS_JSON"] = json.dumps({"act-a": "tok-a"})
    env["OMNIGRAPH_OPERATION_ROUTES"] = "true"
    server = subprocess.Popen([OGS, "--cluster", ROOT, "--bind", f"127.0.0.1:{PORT}"],
                              stdout=open(f"{D}/server.log", "a"), stderr=subprocess.STDOUT, env=env)
    try:
        for _ in range(240):
            st, out = http("GET", "/readyz", auth=False, timeout=5)
            if st == 200:
                break
            time.sleep(0.25)
        else:
            F("server not ready", log=open(f"{D}/server.log").read()[-800:])

        def sstatus(branch="main"):
            st, out = http("GET", f"/graphs/g/index-status?branch={branch}")
            if st != 200:
                F("served index-status failed", st=st, out=out)
            return out

        def dstatus(branch="main"):
            rc, out, txt = run(["index", "status", "--branch", branch, "--json", "--target", ROOT, "--graph", "g"], check=False)
            if rc:
                stat("direct_status_beside_server_refused")
                return None
            return out

        def counts_now():
            st, out = http("GET", "/readyz", auth=False, timeout=10)
            return (out or {}).get("index_counts")

        def full_tally(rep):
            c = {k: 0 for k in ("current", "missing", "lagging", "incompatible", "unbuildable", "unsupported")}
            for i in rep["indexes"]:
                c[i["state"]] += 1
            return c

        def wait_counts(want_rep, why, wait=200):
            want = full_tally(unprobed(want_rep))
            t0 = time.time()
            last = None
            while time.time() - t0 < wait:
                last = counts_now()
                if last == want:
                    stat("readyz_matches")
                    return
                time.sleep(3)
            F("readyz index_counts never matched main's status", why=why, last=last, want=want)

        trail.append("start")
        s0 = sstatus()
        d0 = dstatus()
        if d0 is not None and d0 != s0:
            F("served and direct status differ", served=s0, direct=d0)
        wait_counts(s0, "fresh graph")

        slugn = [0]
        lock = threading.Lock()
        live = {t["name"]: set() for t in types}
        receipts = []

        def loader(w):
            rr = random.Random(seed * 100 + w)
            for k in range(4):
                t = rr.choice(types)
                recs = []
                for _ in range(rr.randint(1, 4)):
                    with lock:
                        slugn[0] += 1
                        sl = f"w{w}x{slugn[0]}"
                    recs.append({"type": t["name"], "data": new_row(rr, t, sl)})
                st, out = http("POST", "/graphs/g/load", {"data": "\n".join(json.dumps(x) for x in recs) + "\n", "mode": "append"})
                if st != 200:
                    with lock:
                        receipts.append(("err", st, out))
                    continue
                with lock:
                    receipts.append(("ok", t["name"], out))

        for rnd in range(2):
            trail.append(f"loads{rnd}")
            ths = [threading.Thread(target=loader, args=(w + rnd * 10,)) for w in range(3)]
            done = threading.Event()
            torn = []
            reads = [0]

            def reader():
                last = -1
                while not done.is_set():
                    st, rep = http("GET", "/graphs/g/index-status?branch=main")
                    if st != 200:
                        torn.append(("status", st, rep))
                        continue
                    reads[0] += 1
                    bad = one_live_count_per_type(rep)
                    if bad:
                        torn.append(("torn", rep["graph_manifest_version"], bad))
                    if rep["graph_manifest_version"] < last:
                        torn.append(("went back", last, rep["graph_manifest_version"]))
                    last = rep["graph_manifest_version"]
            rt = threading.Thread(target=reader)
            rt.start()
            [t.start() for t in ths]
            [t.join() for t in ths]
            done.set()
            rt.join()
            stat("served_status_reads_during_loads", reads[0])
            if torn:
                F("index-status read during loads is not one snapshot", torn=torn[:3])
            for kind, a, out in receipts:
                if kind == "err":
                    stat("served_load_refused_" + str(a))
                    continue
                if out.get("index_check_error"):
                    F("receipt index_check_error", out=out)
                commit = out["commit"]["graph_commit_id"]
                for i in out.get("indexes_not_current") or []:
                    if i["type_key"] != f"node:{a}":
                        F("receipt names a type the load did not touch", type=a, row=i)
                    if i["state"] in ("current", "unsupported"):
                        F("receipt lists a current or unsupported index", row=i)
                    ix, ux = i.get("entities_indexed"), i.get("entities_unindexed")
                    if ix is None or ux is None:
                        continue
                    q = f"query c() {{ match {{ $x: {a} }} return {{ count($x) as n }} }}"
                    st, qo = http("POST", "/graphs/g/query", {"query": q, "params": {}, "snapshot": commit})
                    if st != 200:
                        F("count at receipt commit failed", st=st, out=qo)
                    n = qo["rows"][0]["n"]
                    if ix + ux != n:
                        F("receipt counts do not describe the load's own commit", row=i, live_at_commit=n, commit=commit)
                    stat("served_receipt_rows")
            receipts.clear()
            s1 = sstatus()
            d1 = dstatus()
            if d1 is not None and d1 != s1:
                F("served and direct status differ after loads", served=s1, direct=d1)
            wait_counts(s1, f"after loads {rnd}")
            if rnd == 0:
                trail.append("optimize")
                oid = ulid()
                st, out = http("POST", "/graphs/g/operations/optimize", {"operation_id": oid})
                if st not in (200, 202):
                    F("optimize submit refused", st=st, out=out)
                t0 = time.time()
                rec = None
                while time.time() - t0 < 300:
                    st, out = http("GET", f"/graphs/g/operations/{oid}")
                    rec = (out or {}).get("operation") or {}
                    if rec.get("state") in ("succeeded", "failed", "cancelled", "interrupted", "unsettled"):
                        break
                    time.sleep(0.5)
                stat("served_optimize_" + str(rec.get("state")))
                s2 = sstatus()
                if rec.get("state") == "succeeded":
                    for i in s2["indexes"]:
                        if i["state"] in ("missing",) or (i["state"] == "lagging" and i["kind"] != "full_text"):
                            stat("after_served_optimize_" + i["state"] + "_" + i["kind"])
                            if VERB:
                                print("after served optimize:", i, flush=True)
                wait_counts(s2, "after optimize")
        # branches
        trail.append("branch")
        st, out = http("POST", "/graphs/g/branches", {"name": "b1"})
        if st != 200:
            F("branch create failed", st=st, out=out)
        sb, sm = sstatus("b1"), sstatus("main")
        if sb["indexes"] != sm["indexes"]:
            F("fresh served branch status differs from main", b=sb, m=sm)
        st, out = http("GET", "/graphs/g/index-status?branch=nosuch")
        if st not in (404,) or not isinstance(out, dict) or not out.get("code"):
            F("index-status of a missing branch is not a typed 404", st=st, out=out)
        stat("served_seeds")
    finally:
        server.terminate()
        try:
            server.wait(60)
        except Exception:
            server.kill()
            server.wait()


if __name__ == "__main__":
    first, count = int(sys.argv[1]), int(sys.argv[2])
    for s in range(first, first + count):
        try:
            served_seed(s) if SERVED else one_seed(s)
        except Fail:
            pass
        except Exception as e:
            failures.append((s, "harness", repr(e)[:400]))
            print(f"HARNESS seed={s} {repr(e)[:600]}", flush=True)
    print(json.dumps({"seeds": count, "failures": len(failures), "stats": stats}), flush=True)
