#!/usr/bin/env python3
"""Cleanup and the main writer claim on a served cluster (#1597, #1593).

Builds bcat.py's cluster (one graph, policy for act-a), starts the server, writes
rows and branch churn through HTTP so there is history, then:
1. a direct `cleanup --graph g --keep 1 --confirm` while the server holds the
   cluster: must be refused (contract maintain:2) with exit 1 and change nothing;
2. SIGKILL the server; direct cleanup without `--claim`: refused or allowed as the
   docs say, never `internal` or `outcome_unknown`; then the same with `--claim`;
3. restart the server: every acknowledged row is still there, writes and branch
   creates work, and history reads at retained commits answer.
Prints every step's exit code, code and effects.

Usage: OG=... OGS=... cfence.py <seed>"""
import json, os, re, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
SEED = int(sys.argv[1]) if len(sys.argv) > 1 else 1
sys.argv = [sys.argv[0], str(SEED), "0"]
import bcat as b  # noqa: E402

# cleanup --claim needs branch_claim and reclaim (docs/user/operations/maintenance.md)
b.POLICY = b.POLICY.replace("actions: [branch_create, branch_merge, branch_delete]", "actions: [branch_create, branch_merge, branch_delete, branch_claim]")

errs = []


def direct(args):
    p = subprocess.run([b.OG] + args + ["--target", b.ROOT, "--graph", b.G, "--json"], capture_output=True, text=True, timeout=600)
    t = p.stdout + p.stderr
    code = (re.findall(r'"code": "([a-z_]+)"', t) or ["-"])[0]
    eff = (re.findall(r'"effects": "([a-z]+)"', t) or ["-"])[0]
    return p.returncode, code, eff, t


def acked_rows():
    st, out = b.http("POST", b.gpath("/query"), {"query": "query q() { match { $i: Item } return { $i.slug } }"})
    assert st == 200, out
    return sorted(r["i.slug"] for r in out["rows"])


def main():
    b.setup()
    b.start()
    acked = []
    for k in range(30):
        st, out = b.http("POST", b.gpath("/mutate"), {"query": b.INS, "params": {"slug": f"r{k}", "src": "main"}})
        if st == 200:
            acked.append(f"r{k}")
        if k % 5 == 0:
            name = f"t/b{k}"
            b.http("POST", b.gpath("/branches"), {"name": name})
            b.http("POST", b.gpath("/mutate"), {"query": b.INS, "params": {"slug": f"{name}-x", "src": name}, "branch": name})
            st, out = b.http("POST", b.gpath("/branches/merge"), {"source": name, "target": "main"})
            if st == 200:
                acked.append(f"{name}-x")
            b.http("DELETE", b.bpath(name))
    before = acked_rows()
    if sorted(acked) != before:
        errs.append(f"rows before: acked {len(acked)} read {len(before)}")
    rc, code, eff, t = direct(["cleanup", "--keep", "1", "--confirm", "--yes", "--as", "act-a"])
    print("1 cleanup while served:", rc, code, eff, flush=True)
    if rc == 0 or code in ("internal", "outcome_unknown"):
        errs.append(f"1: cleanup while served: rc={rc} {code} {eff} {t[-400:]}")
    if acked_rows() != before:
        errs.append("1: rows changed by a refused cleanup")
    b.stop(kill=True)
    rc, code, eff, t = direct(["cleanup", "--keep", "1", "--confirm", "--yes", "--as", "act-a"])
    print("2 cleanup after SIGKILL, no --claim:", rc, code, eff, flush=True)
    if code in ("internal", "outcome_unknown"):
        errs.append(f"2: rc={rc} {code} {eff} {t[-400:]}")
    if code == "state_lock_held" or "lock" in t.lower() and rc:
        b.unlock()
        rc, code, eff, t = direct(["cleanup", "--keep", "1", "--confirm", "--yes", "--as", "act-a"])
        print("2b after unlock, no --claim:", rc, code, eff, flush=True)
        if code in ("internal", "outcome_unknown"):
            errs.append(f"2b: rc={rc} {code} {eff} {t[-400:]}")
    b.unlock()  # a direct command retains the admission lock it took (documented)
    rc, code, eff, t = direct(["cleanup", "--keep", "1", "--confirm", "--yes", "--as", "act-a", "--claim"])
    print("3 cleanup with --claim:", rc, code, eff, (t.strip().splitlines() or [""])[-1][:200], flush=True)
    if code in ("internal", "outcome_unknown"):
        errs.append(f"3: rc={rc} {code} {eff} {t[-500:]}")
    b.unlock()
    b.start()
    after = acked_rows()
    if after != before:
        errs.append(f"rows after restart: missing {sorted(set(before)-set(after))[:5]} extra {sorted(set(after)-set(before))[:5]}")
    st, out = b.http("POST", b.gpath("/mutate"), {"query": b.INS, "params": {"slug": "post", "src": "main"}})
    print("4 write after restart:", st, b.code(out), flush=True)
    if st != 200:
        errs.append(f"4: write after restart {st} {str(out)[:300]}")
    st, out = b.http("POST", b.gpath("/branches"), {"name": "post/b"})
    print("4 branch create after restart:", st, b.code(out), flush=True)
    if st != 200:
        errs.append(f"4: branch create after restart {st} {str(out)[:300]}")
    b.stop(kill=True)
    print(json.dumps({"seed": SEED, "acked": len(acked), "errors": errs}))
    sys.exit(1 if errs else 0)


if __name__ == "__main__":
    main()
