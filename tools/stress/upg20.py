#!/usr/bin/env python3
"""A graph the previous release (OLD, 0.17.x, storage format 18 on Lance 14) wrote, used by
the candidate (NEW, format 20 on Lance 15) with and without `omnigraph upgrade`.

Phase A, no upgrade: NEW reads every branch, its commit list and older commits, and must
answer as OLD does. NEW then writes (loads, merges, branch delete and create, cleanup), which
keeps the graph at format 18. OLD must then read exactly what NEW reads, or refuse cleanly
(the contract's Boundary, Versions: an older release never misreads). OLD writes again and
NEW must read that too.
Phase B: on a fresh copy of OLD's graph, NEW runs `omnigraph upgrade` (format 18 to 19); the
answers must not change, OLD must refuse the upgraded graph, and NEW then writes, merges,
deletes and cleans up. KILLS=N SIGKILLs the upgrade after a random delay up to KMAX seconds on
N copies; the rerun must complete with the same answers.

Uses the branch shapes and helpers of upg18.py.
Usage: OLD=... NEW=... upg20.py <seed>"""
import os, random, shutil, signal, subprocess, sys, time, json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import upg18 as u  # noqa: E402

SEED = u.SEED
u.D = f"/tmp/og/upg20-{SEED}"
u.G = f"{u.D}/g.omni"
OLD, NEW = u.OLD, u.NEW
KILLS = int(os.environ.get("KILLS", "0"))
r = random.Random(SEED * 7 + 1)
errs = u.errs
notes = []


def clean_refusal(snap):
    """True when every read in the snapshot refused (rc=...), false when any read answered."""
    vals = [v for k, v in snap.items() if k != "branches"]
    return snap.get("branches") == [] and all(isinstance(v, str) and v.startswith("rc=") for v in vals)


def new_writes(g, tag):
    """NEW writes on the graph without upgrading it."""
    bl = (u.j(u.run(NEW, ["branch", "list", "--json"], g=g)) or {}).get("branches") or []
    for b in bl[:6]:
        u.load(NEW, b, u.items(b, 600, 603, f"{b}#{tag}"), g=g)
    others = [b for b in bl if b != "main"]
    r.shuffle(others)
    for b in others[:2]:
        u.run(NEW, ["branch", "merge", b, "--into", "main", "--json"], g=g)
    for b in others[2:4]:
        u.run(NEW, ["branch", "delete", b, "--json"], g=g)
    for b in others[4:5]:
        u.run(NEW, ["branch", "delete", b, "--json"], g=g)
        u.run(NEW, ["branch", "create", b, "--json"], g=g)
        u.load(NEW, b, u.items(b, 700, 702, f"{b}#{tag}again"), g=g)
    u.run(NEW, ["branch", "create", f"{tag}/new", "--json"], g=g)
    u.load(NEW, f"{tag}/new", u.items("n", 0, 4, f"{tag}/new#"), g=g)
    u.run(NEW, ["mutate", "-e", 'query q($s: String) { update Item set { v: 4242 } where slug = $s }',
                "--params", json.dumps({"s": "m1"}), "--json"], g=g)


def old_vs_new(what, g=None):
    so = u.snapshot(OLD, g=g)
    sn = u.snapshot(NEW, g=g)
    if clean_refusal(so):
        notes.append(f"{what}: OLD refuses every read")
        print("NOTE", notes[-1], flush=True)
        return sn
    u.compare(sn, so, f"{what}: NEW vs OLD")
    return sn


def phase_a():
    u.build()
    base = f"{u.D}/base18"
    shutil.copytree(u.G, base)
    print("stamp", u.stamp(NEW))
    old_vs_new("as OLD wrote it")
    new_writes(u.G, "na")
    print("stamp after NEW writes", u.stamp(NEW))
    old_vs_new("after NEW writes")
    p = u.run(NEW, ["cleanup", "--keep", "1", "--confirm", "--yes", "--json"], ok=False)
    print("NEW cleanup", p.returncode, (p.stdout + p.stderr)[-300:])
    old_vs_new("after NEW cleanup")
    # OLD writes again on what NEW wrote, NEW must read it
    bl = (u.j(u.run(OLD, ["branch", "list", "--json"], ok=False)) or {}).get("branches") or []
    if bl:
        for b in bl[:4]:
            u.load(OLD, b, u.items(b, 800, 802, f"{b}#ob"))
        others = [b for b in bl if b != "main"]
        if others:
            u.run(OLD, ["branch", "merge", others[0], "--into", "main", "--json"])
        u.run(OLD, ["branch", "create", "ob/new", "--json"])
        old_vs_new("after OLD writes on NEW's writes")
    return base


def phase_b(base):
    g = f"{u.D}/up.omni"
    shutil.copytree(base, g)
    s18 = u.snapshot(NEW, g=g)
    p = u.run(NEW, ["upgrade", "--json"], g=g)
    print("upgrade", p.returncode, p.stdout[-600:])
    print("stamp after upgrade", u.stamp(NEW, g=g))
    s19 = u.snapshot(NEW, g=g)
    u.compare(s18, s19, "NEW before vs after upgrade")
    o = u.run(OLD, ["branch", "list", "--json"], ok=False, g=g)
    if o.returncode == 0:
        errs.append("OLD reads the upgraded graph: " + o.stdout[-200:])
    u.post_upgrade_writes(g)
    for t in range(KILLS):
        gk = f"{u.D}/k{t}.omni"
        shutil.rmtree(gk, ignore_errors=True)
        shutil.copytree(base, gk)
        delay = r.uniform(0.01, float(os.environ.get("KMAX", "2.5")))
        pr = subprocess.Popen([NEW, "upgrade", "--json", "--target", gk], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        time.sleep(delay)
        killed = pr.poll() is None
        if killed:
            pr.send_signal(signal.SIGKILL)
        pr.wait()
        if killed:
            mid = u.snapshot(NEW, g=gk, deep=False)
            for k, v in mid.items():
                if isinstance(v, str) and v.startswith("rc=") and "upgrade" not in v.lower() and "format" not in v.lower():
                    print("mid-upgrade read", k, v[:200], flush=True)
            mo = u.run(OLD, ["branch", "list", "--json"], ok=False, g=gk)
            if mo.returncode == 0:
                notes.append(f"kill {t}: OLD reads a graph whose upgrade stopped")
        p = u.run(NEW, ["upgrade", "--json"], g=gk, ok=False)
        if p.returncode:
            errs.append(f"kill {t} after {delay:.2f}s: rerun of upgrade rc={p.returncode} {(p.stdout+p.stderr)[-400:]}")
            print("ERR", errs[-1], flush=True)
            continue
        s = u.snapshot(NEW, g=gk)
        bad = u.compare(s19, s, f"kill {t} after {delay:.2f}s (killed={killed})")
        u.post_upgrade_writes(gk)
        print("kill", t, f"{delay:.2f}", "killed" if killed else "finished", "diffs", bad, flush=True)


def main():
    base = phase_a()
    phase_b(base)
    print(json.dumps({"seed": SEED, "errors": len(errs), "notes": notes}))
    sys.exit(1 if errs else 0)


if __name__ == "__main__":
    main()
