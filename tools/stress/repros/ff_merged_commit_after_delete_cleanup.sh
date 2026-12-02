#!/usr/bin/env bash
# A branch fast-forwarded into main and then deleted: reads at its commit,
# which is now in main's history, before and after cleanup.
# Usage: OG=<cli> repros/ff_merged_commit_after_delete_cleanup.sh [keep]
set -u
OG=${OG:-omnigraph}; KEEP=${1:-2}
D=$(mktemp -d); G=$D/g.omni
printf 'node P {\n  slug: String @key\n  v: I64\n}\n' > "$D/s.pg"
"$OG" init --schema "$D/s.pg" "$G" >/dev/null 2>&1
load() { printf '{"type":"P","data":{"slug":"%s","v":1}}\n' "$2" > "$D/r.jsonl"
  "$OG" load --data "$D/r.jsonl" --mode merge --branch "$1" --target "$G" --json 2>/dev/null \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["commit"]["graph_commit_id"])'; }
read_at() { out=$("$OG" query -e 'query q() { match { $p: P } return { $p.slug } }' --snapshot "$1" --target "$G" --json 2>&1); rc=$?
  echo "exit=$rc $(echo "$out" | grep -o '"code": "[a-z_]*"' | head -1) $(echo "$out" | grep -o '"error": "[^"]*"' | head -1 | cut -c1-120) $(echo "$out" | grep -o '"row_count": [0-9]*')"; }
load main a >/dev/null; load main b >/dev/null
"$OG" branch create feat --target "$G" >/dev/null 2>&1
C=$(load feat f)
M=$("$OG" branch merge feat --into main --target "$G" --json 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("outcome",{}).get("merge"), (d.get("commit") or {}).get("graph_commit_id"))')
echo "feat commit $C; merge: $M"
"$OG" branch delete feat --target "$G" >/dev/null 2>&1
L=$(load main c)
echo "main commits, newest first:"; "$OG" commit list --branch main --json --target "$G" 2>/dev/null | python3 -c 'import json,sys; [print("  ", c["graph_commit_id"], c.get("graph_branch")) for c in json.load(sys.stdin)["commits"]]'
echo "read at feat commit before cleanup: $(read_at "$C")"
"$OG" cleanup --keep "$KEEP" --confirm --yes --target "$G" --json >/dev/null 2>&1; echo "cleanup --keep $KEEP exit=$?"
echo "read at feat commit after cleanup:  $(read_at "$C")"
echo "read at main head after cleanup:    $(read_at "$L")"
