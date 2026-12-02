#!/usr/bin/env python3
"""Multi-statement mutation fuzzer (#1454, #1578, #1377).

Random schemas around a keyed node type A (every scalar kind, lists, an enum,
an optional @unique, a required property), an unkeyed node type B, an unkeyed
edge E and a keyed edge KE. Random mutations of two to six insert and update
statements: keyed upserts of one key several times, updates whose `where`
selects rows earlier statements inserted or changed, edge inserts to nodes the
same mutation inserted, empty-list assignments, negative literals and U64
values above the I64 range, as literals and as params. Also delete-only
mutations with overlapping statements, which all read the starting commit.

The model applies the statements in order (write:1 in docs/dev/contract.md),
checks the declared constraints on the final state, and predicts the receipt's
affected counts (inserts and updates: rows each statement matched, summed;
deletes: distinct entities removed, cascades included). After each mutation the
full `export`, whole-node point reads and a read with a random filter must
equal the model. Some seeds write on a branch while main writes disjoint new
entities, then merge into main.

Usage: OG=<cli> msfuzz.py <first seed> <count>"""
import json, os, random, shutil, subprocess, sys, datetime as dt

OG = os.environ.get("OG", "omnigraph")
ROOT = "/tmp/og/msfuzz-run"
FAIL = "/tmp/og/msfuzz-fail"

I32 = [-2147483648, -7, -1, 0, 1, 3, 2147483647]
I64 = [-9223372036854775808, -9, -1, 0, 2, 5, 9223372036854775807]
U64 = [0, 1, 7, 9223372036854775807, 9223372036854775808, 18446744073709551615]
F64 = [-2.5, -0.5, 0.0, 0.25, 1.0, 3.75]
DATE = ["1969-12-31", "1970-01-01", "2000-01-01", "2024-02-29"]
DTS = ["1960-01-01T00:00:00Z", "1970-01-01T00:00:00.001Z", "2024-01-01T12:00:00.500Z", "2024-01-01T12:00:00.501Z"]
ENUM = ["red", "green", "blue"]
STR = ["", "a", "ab", "b", "x y"]
TAGS = ["x", "y", "z"]
# comparison-only literals outside a property's own range (#1578)
CMP_EXTRA = {"I32": [-3000000000, 2147483648, 3000000000], "I64": [9223372036854775808, 18446744073709551615],
             "U64": [-1, -9223372036854775808]}

KIND_POOL = {"I32": I32, "I64": I64, "U64": U64, "F64": F64, "Date": DATE, "DateTime": DTS,
             "enum": ENUM, "Bool": [True, False], "String": STR}


COUNTS = {}


class Mismatch(Exception):
    pass


def run(args, timeout=300):
    return subprocess.run([OG] + args, capture_output=True, text=True, timeout=timeout)


def dt_ms(s):
    if s is None:
        return None
    s = s.rstrip("Z")
    if "." in s:
        base, frac = s.split(".")
        ms = int((frac + "000")[:3])
    else:
        base, ms = s, 0
    t = dt.datetime.fromisoformat(base).replace(tzinfo=dt.timezone.utc)
    return int(t.timestamp()) * 1000 + ms


# ---------- schema ----------

def gen_schema(r):
    a = {"slug": ("String", False, False), "r": ("I64", False, False)}
    for name, kind in [("i", "I32"), ("n", "I64"), ("u", "U64"), ("f", "F64"), ("d", "Date"),
                       ("t", "DateTime"), ("e", "enum"), ("b", "Bool"), ("s", "String"),
                       ("tags", "[String]"), ("li", "[I64]")]:
        if r.random() < 0.8:
            a[name] = (kind, r.random() < 0.85, False)
    if r.random() < 0.5:
        a["h"] = ("String", True, True)
    lines = ["node A {", "  slug: String @key"]
    for p, (k, nul, uniq) in a.items():
        if p == "slug":
            continue
        ty = "enum(red, green, blue)" if k == "enum" else k
        lines.append(f"  {p}: {ty}{'?' if nul else ''}{' @unique' if uniq else ''}")
    lines += ["}", "node B {", "  label: String", "  n: I64?", "  u: U64?", "}",
              "edge E: A -> A {", "  w: I32?", "}",
              "edge KE: A -> A {", "  @key(@src, @dst)", "  w: I64?", "}", ""]
    return a, "\n".join(lines)


B_PROPS = {"label": ("String", False, False), "n": ("I64", True, False), "u": ("U64", True, False)}


def rand_value(r, kind, nullable, null_p=0.15):
    if nullable and r.random() < null_p:
        return None
    if kind == "[String]":
        return r.sample(TAGS, r.randint(0, 3))
    if kind == "[I64]":
        return [r.choice(I64) for _ in range(r.randint(0, 3))]
    return r.choice(KIND_POOL[kind])


# ---------- rendering ----------

class Ctx:
    def __init__(self):
        self.sig, self.params, self.k = [], {}, 0

    def param(self, kind, v, nullable=True):
        self.k += 1
        name = f"p{self.k}"
        ty = "enum" if kind == "enum" else kind
        gty = {"enum": "String"}.get(ty, ty)
        self.sig.append(f"${name}: {gty}{'?' if nullable else ''}")
        if kind == "U64" and v is not None and v > 2**53:
            v = str(v)
        if kind == "[I64]" and v is not None:
            v = [str(x) if abs(x) > 2**53 else x for x in v]
        self.params[name] = v
        return "$" + name


def lit(kind, v):
    if kind in ("I32", "I64", "U64"):
        return str(v)
    if kind == "F64":
        return repr(float(v))
    if kind == "Date":
        return f'date("{v}")'
    if kind == "DateTime":
        return f'datetime("{v}")'
    if kind == "Bool":
        return "true" if v else "false"
    if kind in ("String", "enum"):
        return json.dumps(v)
    if kind == "[String]":
        return "[" + ", ".join(json.dumps(x) for x in v) + "]"
    if kind == "[I64]":
        return "[" + ", ".join(str(x) for x in v) + "]"
    raise ValueError(kind)


def value_expr(r, ctx, kind, v, nullable):
    """A literal (when the value has one) or a param."""
    if v is None:
        return ctx.param(kind, None, True)
    if kind == "enum":  # an enum literal is a string; a param is String too
        return json.dumps(v) if r.random() < 0.7 else ctx.param("String", v, nullable)
    return lit(kind, v) if r.random() < 0.55 else ctx.param(kind, v, nullable)


# ---------- predicates (three-valued) ----------

def gen_atom(r, props, ctx, sysprops=()):
    p = r.choice(list(props))
    kind, nullable, _ = props[p]
    if nullable and r.random() < 0.2:
        return ("isnull", p, r.random() < 0.5)
    if kind == "[String]":
        return ("lcontains", p, r.choice(TAGS))
    if kind == "[I64]":
        return ("lcontains", p, r.choice(I64))
    pool = list(KIND_POOL[kind]) + CMP_EXTRA.get(kind, [])
    if kind in ("Bool", "enum"):
        ops = ["=", "!=", "in"]
    elif kind == "String":
        ops = ["=", "!=", "<", ">", "in", "starts_with", "contains"]
    else:
        ops = ["=", "!=", "<", "<=", ">", ">=", "in"]
    op = r.choice(ops)
    if op == "in":
        vals = r.sample(pool, r.randint(1, min(3, len(pool))))
        # a list literal may not mix a negative and a value above I64 (T3)
        if any(isinstance(x, int) and not isinstance(x, bool) and x < 0 for x in vals) and \
                any(isinstance(x, int) and not isinstance(x, bool) and x > 2**63 - 1 for x in vals):
            vals = [x for x in vals if not (isinstance(x, int) and x < 0)] or [0]
        return ("in", p, kind, vals)
    if kind == "String" and op in ("starts_with", "contains"):
        return (op, p, r.choice(["a", "b", "", " "]))
    return ("cmp", p, kind, op, r.choice(pool))


def gen_pred(r, props, ctx, depth=0):
    x = r.random()
    if depth < 2 and x < 0.25:
        return ("and", gen_pred(r, props, ctx, depth + 1), gen_pred(r, props, ctx, depth + 1))
    if depth < 2 and x < 0.4:
        return ("or", gen_pred(r, props, ctx, depth + 1), gen_pred(r, props, ctx, depth + 1))
    if depth < 2 and x < 0.47:
        return ("not", gen_pred(r, props, ctx, depth + 1))
    return gen_atom(r, props, ctx)


def cmpval(kind, v):
    if kind == "DateTime":
        return dt_ms(v)
    return v


def ev(pred, row):
    t = pred[0]
    if t == "and":
        a, b = ev(pred[1], row), ev(pred[2], row)
        if a is False or b is False:
            return False
        return None if a is None or b is None else True
    if t == "or":
        a, b = ev(pred[1], row), ev(pred[2], row)
        if a is True or b is True:
            return True
        return None if a is None or b is None else False
    if t == "not":
        a = ev(pred[1], row)
        return None if a is None else (not a)
    if t == "isnull":
        return (row.get(pred[1]) is None) == pred[2]
    v = row.get(pred[1])
    if v is None:
        return None
    if t == "lcontains":
        return pred[2] in v
    if t == "starts_with":
        return v.startswith(pred[2])
    if t == "contains":
        return pred[2] in v
    if t == "in":
        kind = pred[2]
        return cmpval(kind, v) in [cmpval(kind, x) for x in pred[3]]
    _, p, kind, op, lv = pred
    a, b = cmpval(kind, v), cmpval(kind, lv)
    return {"=": a == b, "!=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]


def render_pred(r, ctx, pred, prefix=""):
    t = pred[0]
    if t in ("and", "or"):
        return f"({render_pred(r, ctx, pred[1], prefix)} {t} {render_pred(r, ctx, pred[2], prefix)})"
    if t == "not":
        return f"not ({render_pred(r, ctx, pred[1], prefix)})"
    p = prefix + pred[1]
    if t == "isnull":
        return f"{p} is null" if pred[2] else f"{p} is not null"
    if t == "lcontains":
        return f"{p} contains {json.dumps(pred[2]) if isinstance(pred[2], str) else pred[2]}"
    if t in ("starts_with", "contains"):
        return f"{p} {t} {json.dumps(pred[2])}"
    if t == "in":
        kind, vals = pred[2], pred[3]
        return f"{p} in [{', '.join(lit(kind, x) for x in vals)}]"
    _, _, kind, op, lv = pred
    in_range = lv in KIND_POOL[kind]
    rhs = value_expr(r, ctx, kind, lv, False) if (in_range and not prefix) else lit(kind, lv)
    return f"{p} {op} {rhs}"


# ---------- model ----------

def empty_state():
    return {"A": {}, "B": [], "E": [], "KE": {}}


def copy_state(s):
    return {"A": {k: dict(v) for k, v in s["A"].items()}, "B": [dict(x) for x in s["B"]],
            "E": list(s["E"]), "KE": dict(s["KE"])}


def check_constraints(aprops, s):
    if s.get("_null_required"):
        return "null to required"
    hs = [row.get("h") for row in s["A"].values() if row.get("h") is not None]
    if len(hs) != len(set(hs)):
        return "unique h"
    for row in s["A"].values():
        for p, (k, nul, _) in aprops.items():
            if not nul and row.get(p) is None:
                return f"required {p}"
    for (a, b, _) in s["E"]:
        if a not in s["A"] or b not in s["A"]:
            return "orphan E"
    for (a, b) in s["KE"]:
        if a not in s["A"] or b not in s["A"]:
            return "orphan KE"
    return None


def gen_constructive(r, aprops, s, slugs, ctx, nstmt, edge_slugs=None):
    st = copy_state(s)
    stmts, an, ae, notes = [], 0, 0, []
    for _ in range(nstmt):
        kind = r.choices(["insA", "updA", "insB", "updB", "insE", "insKE"], [5, 6, 2, 2, 2, 2])[0]
        if kind in ("updA",) and not st["A"]:
            kind = "insA"
        if kind == "updB" and (not st["B"] or edge_slugs):
            kind = "insB"
        if kind in ("insE", "insKE") and (len(st["A"]) < 1 or (edge_slugs and not any(x in st["A"] for x in edge_slugs))):
            kind = "insA"
        if kind == "insA":
            slug = r.choice(slugs)
            row = {"slug": slug}
            parts = [f"slug: {value_expr(r, ctx, 'String', slug, False)}"]
            for p, (k, nul, uniq) in aprops.items():
                if p == "slug":
                    continue
                v = rand_value(r, k, nul) if not uniq else (None if r.random() < 0.4 else r.choice(["h1", "h2", "h3"]))
                row[p] = v
                parts.append(f"{p}: {value_expr(r, ctx, k, v, nul)}")
            st["A"][slug] = row
            an += 1
            stmts.append("insert A { " + ", ".join(parts) + " }")
        elif kind == "updA":
            settable = [p for p in aprops if p != "slug"]
            fs = r.sample(settable, r.randint(1, min(3, len(settable))))
            vals = {}
            for p in fs:
                k, nul, uniq = aprops[p]
                if uniq:
                    vals[p] = None if r.random() < 0.3 else r.choice(["h1", "h2", "h3"])
                elif not nul and r.random() < 0.03:
                    vals[p] = None  # null to a required property: refused
                else:
                    vals[p] = rand_value(r, k, nul)
            if r.random() < 0.35:
                pred = ("in", "slug", "String", r.sample(slugs, r.randint(1, 2)))
            else:
                pred = gen_pred(r, {p: v for p, v in aprops.items()}, ctx)
            if edge_slugs:  # main beside a branch: touch only its own keys
                pred = ("and", pred, ("starts_with", "slug", "m"))
            m = [k for k, row in st["A"].items() if ev(pred, row) is True]
            if any(vals[p] is None and not aprops[p][1] for p in fs):
                st["_null_required"] = True  # refused before any row is matched (mutations guide)
            for k in m:
                for p in fs:
                    st["A"][k][p] = vals[p]
            an += len(m)
            sets = ", ".join(f"{p}: {value_expr(r, ctx, aprops[p][0], vals[p], True if vals[p] is None else aprops[p][1])}" for p in fs)
            stmts.append(f"update A set {{ {sets} }} where {render_pred(r, ctx, pred)}")
        elif kind == "insB":
            row = {"label": r.choice(["l1", "l2", "l3"]), "n": rand_value(r, "I64", True), "u": rand_value(r, "U64", True)}
            st["B"].append(row)
            an += 1
            parts = [f"{p}: {value_expr(r, ctx, B_PROPS[p][0], row[p], B_PROPS[p][1])}" for p in ("label", "n", "u")]
            stmts.append("insert B { " + ", ".join(parts) + " }")
        elif kind == "updB":
            fs = r.sample(["n", "u", "label"], r.randint(1, 2))
            vals = {p: rand_value(r, B_PROPS[p][0], B_PROPS[p][1]) for p in fs}
            pred = gen_pred(r, B_PROPS, ctx)
            m = [row for row in st["B"] if ev(pred, row) is True]
            for row in m:
                row.update(vals)
            an += len(m)
            sets = ", ".join(f"{p}: {value_expr(r, ctx, B_PROPS[p][0], vals[p], B_PROPS[p][1] or vals[p] is None)}" for p in fs)
            stmts.append(f"update B set {{ {sets} }} where {render_pred(r, ctx, pred)}")
        else:
            pool = edge_slugs if edge_slugs else list(st["A"])
            pool = [x for x in pool if x in st["A"]]
            a, b = r.choice(pool), r.choice(pool)
            if r.random() < 0.08:
                b = r.choice(slugs)  # maybe a node a later statement inserts, maybe none
            if kind == "insE":
                w = rand_value(r, "I32", True)
                st["E"].append((a, b, w))
                stmts.append(f"insert E {{ from: {json.dumps(a)}, to: {value_expr(r, ctx, 'String', b, False)}, w: {value_expr(r, ctx, 'I32', w, True)} }}")
            else:
                w = rand_value(r, "I64", True)
                st["KE"][(a, b)] = w
                stmts.append(f"insert KE {{ from: {json.dumps(a)}, to: {json.dumps(b)}, w: {value_expr(r, ctx, 'I64', w, True)} }}")
            ae += 1
    return st, stmts, an, ae


def gen_deletes(r, aprops, s, ctx):
    st = copy_state(s)
    stmts = []
    rmA, rmB, rmE, rmKE = set(), set(), set(), set()
    for _ in range(r.randint(1, 3)):
        kind = r.choice(["A", "A", "B", "E", "KE"])
        if kind == "A":
            pred = gen_pred(r, aprops, ctx) if r.random() < 0.6 else ("in", "slug", "String", r.sample(sorted(s["A"]) or ["zz"], min(2, max(1, len(s["A"])))))
            rmA |= {k for k, row in s["A"].items() if ev(pred, row) is True}
        elif kind == "B":
            pred = gen_pred(r, B_PROPS, ctx)
            rmB |= {i for i, row in enumerate(s["B"]) if ev(pred, row) is True}
        elif kind == "E":
            pred = gen_pred(r, {"w": ("I32", True, False)}, ctx)
            rmE |= {i for i, (_, _, w) in enumerate(s["E"]) if ev(pred, {"w": w}) is True}
        else:
            pred = gen_pred(r, {"w": ("I64", True, False)}, ctx)
            rmKE |= {k for k, w in s["KE"].items() if ev(pred, {"w": w}) is True}
        stmts.append(f"delete {kind} where {render_pred(r, ctx, pred)}")
    for i, (a, b, _) in enumerate(s["E"]):
        if a in rmA or b in rmA:
            rmE.add(i)
    for (a, b) in s["KE"]:
        if a in rmA or b in rmA:
            rmKE.add((a, b))
    st["A"] = {k: v for k, v in s["A"].items() if k not in rmA}
    st["B"] = [row for i, row in enumerate(s["B"]) if i not in rmB]
    st["E"] = [e for i, e in enumerate(s["E"]) if i not in rmE]
    st["KE"] = {k: v for k, v in s["KE"].items() if k not in rmKE}
    return st, stmts, len(rmA) + len(rmB), len(rmE) + len(rmKE)


# ---------- observation ----------

def norm_row(props, row):
    out = {}
    for p, (k, _, _) in props.items():
        v = row.get(p)
        if k == "DateTime":
            v = dt_ms(v)
        out[p] = v
    return out


def canon(aprops, s):
    A = {k: norm_row(aprops, v) for k, v in s["A"].items()}
    B = sorted(json.dumps(norm_row(B_PROPS, x), sort_keys=True) for x in s["B"])
    E = sorted(json.dumps(list(e)) for e in s["E"])
    KE = sorted(json.dumps([a, b, w]) for (a, b), w in s["KE"].items())
    return {"A": A, "B": B, "E": E, "KE": KE}


def export(g, br, aprops):
    p = run(["export", "--branch", br, "--target", g])
    if p.returncode != 0:
        raise Mismatch(f"export failed on {br}: {p.stderr[-1500:]}")
    s = empty_state()
    for line in p.stdout.splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if rec.get("type") == "A":
            s["A"][rec["data"]["slug"]] = rec["data"]
        elif rec.get("type") == "B":
            s["B"].append(rec["data"])
        elif rec.get("edge") == "E":
            s["E"].append((rec["from"], rec["to"], rec["data"].get("w")))
        elif rec.get("edge") == "KE":
            s["KE"][(rec["from"], rec["to"])] = rec["data"].get("w")
    return canon(aprops, s)


def compare(model, got):
    out = []
    for k in sorted(set(model["A"]) | set(got["A"])):
        if k not in got["A"]:
            out.append(f"A missing {k}")
        elif k not in model["A"]:
            out.append(f"A extra {k}: {got['A'][k]}")
        elif model["A"][k] != got["A"][k]:
            for p in model["A"][k]:
                if model["A"][k][p] != got["A"][k].get(p):
                    out.append(f"A {k}.{p}: model={model['A'][k][p]!r} got={got['A'][k].get(p)!r}")
    for t in ("B", "E", "KE"):
        if model[t] != got[t]:
            out.append(f"{t}: model={model[t]} got={got[t]}")
    return out


def check_reads(r, g, br, aprops, s, log):
    # whole-node point reads
    for slug in r.sample(sorted(s["A"]), min(2, len(s["A"]))):
        p = run(["query", "-e", "query q($s: String) { match { $a: A { slug: $s } } return { $a } }",
                 "--params", json.dumps({"s": slug}), "--branch", br, "--target", g, "--json"])
        if p.returncode != 0:
            raise Mismatch(f"point read {slug} failed: {p.stderr[-800:]}")
        rows = json.loads(p.stdout)["rows"]
        if len(rows) != 1:
            raise Mismatch(f"point read {slug}: {len(rows)} rows")
        got = norm_row(aprops, rows[0]["a"])
        want = norm_row(aprops, s["A"][slug])
        if got != want:
            raise Mismatch(f"point read {slug}: model={want} got={got}")
    # a read with a random filter
    ctx = Ctx()
    pred = gen_pred(r, aprops, ctx)
    src = f"query q() {{ match {{ $a: A\n {render_pred(r, ctx, pred, prefix='$a.')} }} return {{ $a.slug }} }}"
    p = run(["query", "-e", src, "--branch", br, "--target", g, "--json"])
    log.append({"read": src})
    if p.returncode != 0:
        raise Mismatch(f"filter read failed: {src}\n{p.stderr[-1500:]}")
    got = sorted(x["a.slug"] for x in json.loads(p.stdout)["rows"])
    want = sorted(k for k, row in s["A"].items() if ev(pred, row) is True)
    if got != want:
        raise Mismatch(f"filter read: {src}\nmodel={want}\ngot={got}")


def do_mutation(r, g, d, br, aprops, s, slugs, log, edge_slugs=None, deletes_ok=True):
    ctx = Ctx()
    if deletes_ok and s["A"] and r.random() < 0.25:
        st, stmts, an, ae = gen_deletes(r, aprops, s, ctx)
        kind = "delete"
    else:
        st, stmts, an, ae = gen_constructive(r, aprops, s, slugs, ctx, r.randint(2, 6), edge_slugs)
        kind = "write"
    err = check_constraints(aprops, st) if kind == "write" else None
    src = f"query m({', '.join(ctx.sig)}) {{\n  " + "\n  ".join(stmts) + "\n}"
    open(f"{d}/p.json", "w").write(json.dumps(ctx.params))
    p = run(["mutate", "-e", src, "--params-file", f"{d}/p.json", "--branch", br, "--target", g, "--json"])
    step = {"branch": br, "src": src, "params": ctx.params, "expect": err or "ok", "affected": [an, ae],
            "rc": p.returncode}
    log.append(step)
    COUNTS[kind] = COUNTS.get(kind, 0) + 1
    COUNTS["stmts"] = COUNTS.get("stmts", 0) + len(stmts)
    if err:
        COUNTS["refused:" + err] = COUNTS.get("refused:" + err, 0) + 1
        if p.returncode == 0:
            raise Mismatch(f"model expects refusal ({err}) but mutation succeeded:\n{src}\n{json.dumps(ctx.params)}")
        step["stderr"] = p.stderr[-600:]
        return s
    if p.returncode != 0:
        raise Mismatch(f"mutation refused, model expects success:\n{src}\nparams={json.dumps(ctx.params)}\n{p.stdout[-1200:]}")
    out = json.loads(p.stdout)
    got = [out.get("affected_nodes"), out.get("affected_edges")]
    if got != [an, ae]:
        raise Mismatch(f"affected counts: model={[an, ae]} got={got}\n{src}\nparams={json.dumps(ctx.params)}")
    return st


def one_seed(seed):
    r = random.Random(seed)
    aprops, schema = gen_schema(r)
    d = f"{ROOT}/{seed}"
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    g = f"{d}/g.omni"
    open(f"{d}/s.pg", "w").write(schema)
    p = run(["init", "--schema", f"{d}/s.pg", g])
    if p.returncode != 0:
        raise Mismatch(f"init failed: {p.stderr[-1000:]}")
    log = []
    slugs = ["a", "b", "c", "d", "e"]
    s = empty_state()
    try:
        for _ in range(r.randint(4, 9)):
            s = do_mutation(r, g, d, "main", aprops, s, slugs, log)
            got = export(g, "main", aprops)
            diff = compare(canon(aprops, s), got)
            if diff:
                raise Mismatch("export differs after last mutation:\n" + "\n".join(diff[:20]))
            if s["A"]:
                check_reads(r, g, "main", aprops, s, log)
        if r.random() < float(os.environ.get('MS_BRANCH', '0.5')):
            base = copy_state(s)
            p = run(["branch", "create", "--from", "main", "--target", g, "fb"])
            if p.returncode != 0:
                raise Mismatch(f"branch create failed: {p.stderr[-800:]}")
            sb, sm = copy_state(s), copy_state(s)
            for _ in range(r.randint(2, 5)):
                sb = do_mutation(r, g, d, "fb", aprops, sb, slugs, log)
                diff = compare(canon(aprops, sb), export(g, "fb", aprops))
                if diff:
                    raise Mismatch("branch export differs:\n" + "\n".join(diff[:20]))
                if r.random() < 0.6:  # main writes only new entities among its own keys
                    sm = do_mutation(r, g, d, "main", aprops, sm, ["m1", "m2", "m3"], log,
                                     edge_slugs=["m1", "m2", "m3"], deletes_ok=False)
            p = run(["branch", "merge", "fb", "--into", "main", "--target", g, "--json"])
            log.append({"merge": p.returncode, "out": p.stdout[-400:], "err": p.stderr[-400:]})
            # main's own writes: only keys m*, updates may only touch m* rows (they did not exist at the fork)
            merged = copy_state(sb)
            for k, v in sm["A"].items():
                if k.startswith("m"):
                    merged["A"][k] = v
            bm = [json.dumps(x, sort_keys=True) for x in base["B"]]
            extra_b = list(sm["B"])
            for x in base["B"]:
                extra_b.remove(x) if x in extra_b else None
            # main's B updates may have hit base rows: then the model is ambiguous; detect
            if len(extra_b) != len(sm["B"]) - len(base["B"]):
                return "skip-merge"
            merged["B"] += extra_b
            extra_e = list(sm["E"])
            for x in base["E"]:
                if x in extra_e:
                    extra_e.remove(x)
            merged["E"] += extra_e
            for k, v in sm["KE"].items():
                if k not in base["KE"]:
                    merged["KE"][k] = v
            changed_base_main = any(sm["A"].get(k) != v for k, v in base["A"].items()) or \
                sorted(map(json.dumps, sm["B"])) != sorted(map(json.dumps, base["B"] + extra_b)) or \
                any(sm["KE"].get(k) != v for k, v in base["KE"].items())
            if changed_base_main:
                return "skip-merge"  # main touched base rows; not modelled
            want = check_constraints(aprops, merged)
            if p.returncode != 0:
                if want:
                    try:
                        body = json.loads(p.stdout[p.stdout.find("{"):])
                        kinds = sorted({c.get("kind") for c in (body.get("merge_conflicts") or [])} - {None}) or [body.get("code")]
                    except ValueError:
                        kinds = ["unparsed"]
                    COUNTS[f"merge-refused:{want}:{kinds}"] = COUNTS.get(f"merge-refused:{want}:{kinds}", 0) + 1
                    return "merge-refused-expected"
                raise Mismatch(f"merge refused: {p.stdout[-1500:]}")
            if want:
                raise Mismatch(f"merge succeeded but the merged state breaks {want}: {p.stdout[-800:]}")
            diff = compare(canon(aprops, merged), export(g, "main", aprops))
            if diff:
                raise Mismatch("merged main differs:\n" + "\n".join(diff[:20]))
        return "ok"
    except Mismatch as ex:
        fd = f"{FAIL}/{seed}"
        shutil.rmtree(fd, ignore_errors=True)
        os.makedirs(fd)
        open(f"{fd}/schema.pg", "w").write(schema)
        open(f"{fd}/log.json", "w").write(json.dumps(log, indent=1))
        open(f"{fd}/error.txt", "w").write(str(ex))
        raise


def main():
    first, count = int(sys.argv[1]), int(sys.argv[2])
    stats, fails = {}, []
    for seed in range(first, first + count):
        try:
            res = one_seed(seed)
            stats[res] = stats.get(res, 0) + 1
        except Mismatch as ex:
            fails.append(seed)
            print(f"seed {seed} FAIL: {str(ex)[:1500]}", flush=True)
        except subprocess.TimeoutExpired as ex:
            fails.append(seed)
            print(f"seed {seed} TIMEOUT {ex}", flush=True)
        shutil.rmtree(f"{ROOT}/{seed}", ignore_errors=True)
    print(json.dumps({"first": first, "count": count, "stats": stats, "fails": fails, "steps": COUNTS}), flush=True)


if __name__ == "__main__":
    main()
