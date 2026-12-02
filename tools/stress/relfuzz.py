#!/usr/bin/env python3
"""Cleanup releases on a fresh format-20 graph (#1618, #1597), against a model.

A random history on main and on branches started from main's head or from a past
commit of a live branch: loads of new and updated rows (each branch life writes
only its own slugs, so every merge is clean), merges into main, branch deletes
and names created again. At random points `cleanup --keep N` runs; just before
it, the newest N commits of every live branch are recorded as the keep set.

After every cleanup, for every commit id the run has seen:
- a read at that commit returns exactly the model's rows at that commit, or is
  refused with a typed code and exit 1 (never exit 2, never `internal`);
- a commit in the keep set (and every live head) must still be readable;
- `branch create --from-commit` either succeeds and the new branch exports the
  model's rows at that commit, or is refused with a typed code; a commit in the
  keep set must be forkable (docs/user/branching/index.md: only a commit outside
  the completed release returns 410 snapshot_released).
Then live branches are merged into main and every live branch must export its
model. Codes of refusals are counted and printed.

With OLD set to a 0.17.x CLI the graph is created by OLD and upgraded to format 19
by the candidate first, so cleanup runs without v20 release records.

Usage: OG=... [OLD=...] relfuzz.py <seed> <count> [steps]"""
import json, os, random, shutil, subprocess, sys

OG = os.environ.get("OG", "omnigraph")
SEED0, COUNT = int(sys.argv[1]), int(sys.argv[2])
STEPS = int(sys.argv[3]) if len(sys.argv) > 3 else 40
SCHEMA = "node Item {\n  slug: String @key\n  v: I64\n}\n"
BAD = []


def runner(G):
    def run(args, timeout=600):
        p = subprocess.run([OG] + args + ["--target", G], capture_output=True, text=True, timeout=timeout)
        if os.environ.get("TRACE") and args[0] in ("load", "branch", "cleanup"):
            print("TRACE", " ".join(a for a in args if not a.startswith("/tmp")), "->", p.returncode, flush=True)
        try:
            out = json.loads(p.stdout) if p.stdout.strip().startswith("{") else None
        except Exception:
            out = None
        return p.returncode, out, p.stdout + p.stderr
    return run


def code_of(text):
    import re
    m = re.search(r'"code":\s*"([a-z_]+)"', text)
    return m.group(1) if m else ("snapshot_released" if "snapshot_released" in text else "-")


def one(seed):
    r = random.Random(seed)
    D = f"/tmp/og/relfuzz-{seed}"
    G = f"{D}/g.omni"
    shutil.rmtree(D, ignore_errors=True)
    os.makedirs(D)
    open(f"{D}/s.pg", "w").write(SCHEMA)
    run = runner(G)
    errs = []
    codes = {}
    OLD = os.environ.get("OLD")
    p = subprocess.run([OLD or OG, "init", "--schema", f"{D}/s.pg", G], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    if OLD:
        # OLD (0.17.x) writes the graph at format 18; the candidate stamps it 19 with the offline
        # upgrade, so the run exercises cleanup and forks on an upgraded graph, without v20 releases
        p = subprocess.run([OG, "upgrade", "--json", "--target", G], capture_output=True, text=True)
        assert p.returncode == 0, p.stdout + p.stderr
    live = {"main": {}}          # branch -> rows {slug: v}
    commits = {}                 # commit id -> rows at that commit
    heads = {}                   # branch -> head commit id
    life = {}                    # branch -> life counter (for slug tags)
    dropped = set()              # commits some cleanup did not keep
    main_commits = set()         # commits published on main
    nb = 0

    def load(b, rows):
        path = f"{D}/l.jsonl"
        with open(path, "w") as f:
            for s, v in rows.items():
                f.write(json.dumps({"type": "Item", "data": {"slug": s, "v": v}}) + "\n")
        rc, out, txt = run(["load", "--data", path, "--mode", "merge", "--branch", b, "--json"])
        if rc:
            errs.append(f"load {b}: rc={rc} {txt[-300:]}")
            return
        live[b].update(rows)
        cid = out["commit"]["graph_commit_id"]
        commits[cid] = dict(live[b])
        if b == "main":
            main_commits.add(cid)
        heads[b] = cid

    def tag(b):
        return f"{b}@{life.get(b, 0)}#"

    def export(b):
        rc, _, txt = run(["export", "--branch", b])
        if rc:
            return f"rc={rc} {code_of(txt)}"
        rows = {}
        for line in txt.splitlines():
            if line.startswith("{"):
                x = json.loads(line)
                if x.get("type") == "Item":
                    rows[x["data"]["slug"]] = x["data"]["v"]
        return rows

    def read_at(cid):
        rc, out, txt = run(["query", "-e", "query a() { match { $i: Item } return { $i.slug, $i.v } }",
                            "--snapshot", cid, "--json"])
        if rc:
            return rc, code_of(txt), txt
        return 0, {x["i.slug"]: x["i.v"] for x in out["rows"]}, txt

    load("main", {f"m{i}": i for i in range(5)})
    for step in range(STEPS):
        x = r.random()
        names = [b for b in live if b != "main"]
        if x < 0.25:
            # update and add rows on main
            rows = {f"m{r.randrange(0, 40)}": r.randrange(1000) for _ in range(r.randrange(1, 4))}
            load("main", rows)
        elif x < 0.45 and len(names) < 8:
            nb += 1
            b = f"b{nb % 6}"
            if b in live:
                continue
            args = ["branch", "create", b, "--json"]
            src_rows = dict(live["main"])
            if main_commits and r.random() < 0.4:
                # merged branches start on main's line, so a merge carries only their own rows;
                # forks from other branches' commits are covered by the probes after cleanup
                cid = r.choice(sorted(main_commits))
                args += ["--from-commit", cid]
                src_rows = dict(commits[cid])
            rc, out, txt = run(args)
            if rc:
                c = code_of(txt)
                v19 = c == "internal" and "is missing data for" in txt
                codes["create:" + (c + " (known, v19)" if v19 else c)] = codes.get("create:" + c, 0) + 1
                if rc != 1 or (c in ("internal", "outcome_unknown", "-") and not v19):
                    errs.append(f"step {step} create {b}: rc={rc} {code_of(txt)} {txt[-300:]}")
                continue
            life[b] = life.get(b, 0) + 1
            live[b] = src_rows
            load(b, {f"{tag(b)}{i}": i for i in range(r.randrange(1, 4))})
        elif x < 0.65 and names:
            b = r.choice(names)
            load(b, {f"{tag(b)}{r.randrange(0, 6)}": r.randrange(1000) for _ in range(r.randrange(1, 3))})
        elif x < 0.78 and names:
            b = r.choice(names)
            rc, out, txt = run(["branch", "merge", b, "--into", "main", "--json"])
            if rc:
                errs.append(f"step {step} merge {b}: rc={rc} {code_of(txt)} {txt[-300:]}")
                continue
            # clean three-way merge: main gets the branch's own rows
            for s, v in live[b].items():
                if s.startswith(tag(b)):
                    live["main"][s] = v
            c = (out or {}).get("commit") or {}
            if c.get("graph_commit_id"):
                commits[c["graph_commit_id"]] = dict(live["main"])
                main_commits.add(c["graph_commit_id"])
                heads["main"] = c["graph_commit_id"]
        elif x < 0.86 and names:
            b = r.choice(names)
            rc, out, txt = run(["branch", "delete", b, "--json"])
            if rc:
                errs.append(f"step {step} delete {b}: rc={rc} {code_of(txt)} {txt[-300:]}")
                continue
            del live[b]
            heads.pop(b, None)
        else:
            keep = r.choice([1, 1, 2, 3])
            kept = set(heads.values())
            kept_by = {c: f"head of {b}" for b, c in heads.items()}
            for b in live:
                rc, out, txt = run(["commit", "list", "--branch", b, "--limit", str(keep), "--json"])
                for c in (out or {}).get("commits") or []:
                    # --keep counts the commits on the branch's own manifest chain (collector.rs
                    # retained_by_position), not the ancestors `commit list --branch` also lists
                    if c.get("graph_branch") != (None if b == "main" else b):
                        continue
                    kept.add(c["graph_commit_id"])
                    kept_by.setdefault(c["graph_commit_id"], f"newest {keep} of {b}: {json.dumps(c)[:300]}")
            # A release is permanent: a commit an earlier cleanup did not keep stays released even
            # though `commit list` still lists its record (contract D1), so it is never "kept" again.
            kept -= dropped
            dropped |= set(commits) - kept
            rc, out, txt = run(["cleanup", "--keep", str(keep), "--confirm", "--yes", "--json"])
            if rc:
                errs.append(f"step {step} cleanup --keep {keep}: rc={rc} {code_of(txt)} {txt[-400:]}")
                continue
            # every known commit: read and fork
            for cid, rows in list(commits.items()):
                rc, got, txt = read_at(cid)
                if rc == 0:
                    if got != rows:
                        errs.append(f"step {step} read at {cid}: wrong rows: missing {sorted(set(rows)-set(got))[:4]} extra {sorted(set(got)-set(rows))[:4]} changed {[k for k in rows if k in got and got[k]!=rows[k]][:4]}")
                else:
                    known = got == "internal" and ("was reclaimed" in txt or "Ref not found error" in txt)
                    key = ("read:internal-reclaimed (known)" if "was reclaimed" in txt else "read:internal-ref-not-found (known)") if known else "read:" + got
                    codes[key] = codes.get(key, 0) + 1
                    # the known findings og-stress-read-reclaimed-commit-internal and
                    # og-stress-read-retired-branch-commit-internal are counted, not reported
                    if rc != 1 or (got in ("internal", "outcome_unknown", "-") and not known):
                        errs.append(f"step {step} read at {cid}: rc={rc} {got} {txt[-300:]}")
                    if cid in kept:
                        errs.append(f"step {step} read at kept commit {cid} refused: {got} (kept as {kept_by.get(cid)}) {txt[-300:]}")
                if r.random() < 0.5 or cid in kept:
                    rc, out, txt = run(["branch", "create", "probe", "--from-commit", cid, "--json"])
                    if rc == 0:
                        got = export("probe")
                        if got != rows:
                            errs.append(f"step {step} fork at {cid}: export != model ({str(got)[:200]})")
                        run(["branch", "delete", "probe", "--json"])
                    else:
                        c = code_of(txt)
                        v19 = c == "internal" and "is missing data for" in txt and cid not in kept
                        if v19:
                            c = "internal-missing-data (known, v19)"
                        codes["fork:" + c] = codes.get("fork:" + c, 0) + 1
                        # og-stress-v19-fork-released-commit-reports-missing-data is counted, not reported
                        if rc != 1 or (c in ("internal", "outcome_unknown", "-") and not v19):
                            errs.append(f"step {step} fork at {cid}: rc={rc} {c} {txt[-300:]}")
                        if cid in kept and "branch_deleted" not in txt:
                            errs.append(f"step {step} fork at kept commit {cid} refused: {c} {txt[-300:]}")
        for b in list(live):
            got = export(b)
            if got != live[b]:
                errs.append(f"step {step} export {b} != model: {str(got)[:200]} vs {str(live[b])[:200]}")
                live[b] = got if isinstance(got, dict) else live[b]
        if errs:
            break
    return errs, codes


def main():
    allcodes = {}
    nbad = 0
    for seed in range(SEED0, SEED0 + COUNT):
        errs, codes = one(seed)
        for k, v in codes.items():
            allcodes[k] = allcodes.get(k, 0) + v
        if errs:
            nbad += 1
            print("SEED", seed, "FAIL", flush=True)
            for e in errs[:5]:
                print("  ", e[:600], flush=True)
        else:
            print("SEED", seed, "ok", flush=True)
    print(json.dumps({"seeds": COUNT, "failed": nbad, "codes": allcodes}))
    sys.exit(1 if nbad else 0)


if __name__ == "__main__":
    main()
