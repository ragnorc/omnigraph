#!/usr/bin/env bash
# Main writes L1, L2, L3; a branch started at the past commit L2 is deleted;
# `cleanup --keep 2` must keep L2 (main's second-newest commit). Below format 20
# (a 0.17.x graph at 18, or one stamped 19 by the candidate's upgrade) L2's
# table data is deleted and a read at L2 fails. 0.16.0 and a fresh v20 graph keep it. Runs the same steps on an upgraded v19
# graph, a fresh v20 graph and a 0.17.x graph (format 18).
# Usage: OG=<candidate cli> OLD=<0.17.x cli> repros/cleanup_retired_fork_removes_kept_commit.sh
set -u
OG=${OG:?}; OLD=${OLD:?}
for kind in upgraded-v19 fresh-v20 old-0.17-v18; do
  D=$(mktemp -d); G=$D/g.omni
  printf 'node P {\n  slug: String @key\n  v: I64\n}\n' > "$D/s.pg"
  B=$OG; [ "$kind" = old-0.17-v18 ] && B=$OLD
  if [ "$kind" = fresh-v20 ]; then "$OG" init --schema "$D/s.pg" "$G" >/dev/null 2>&1
  else "$OLD" init --schema "$D/s.pg" "$G" >/dev/null 2>&1; [ "$kind" = upgraded-v19 ] && "$OG" upgrade --target "$G" >/dev/null 2>&1; fi
  load() { printf '{"type":"P","data":{"slug":"s%s","v":%s}}\n' $1 $1 > "$D/r.jsonl"
    "$B" load --data "$D/r.jsonl" --mode merge --target "$G" --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["commit"]["graph_commit_id"])'; }
  read_at() { out=$("$B" query -e 'query q() { match { $p: P } return { $p.slug } }' --snapshot "$1" --target "$G" --json 2>&1)
    echo "$(echo "$out" | grep -o '"row_count": [0-9]*')$(echo "$out" | grep -o '"code": "[a-z_]*"' | head -1) $(echo "$out" | grep -o '"error": "[^"]*"' | head -1 | cut -c1-90)"; }
  echo -n "$kind: "
  L1=$(load 1); L2=$(load 2); L3=$(load 3)
  "$B" branch create probe --from-commit "$L2" --target "$G" >/dev/null 2>&1; echo -n "fork at L2 exit=$? "
  "$B" branch delete probe --target "$G" >/dev/null 2>&1; echo -n "delete exit=$? "
  "$B" cleanup --keep 2 --confirm --yes --target "$G" >/dev/null 2>&1; echo "cleanup --keep 2 exit=$?"
  echo "  main commits: $("$B" commit list --branch main --limit 2 --json --target "$G" 2>/dev/null | python3 -c 'import json,sys; print([c["graph_commit_id"][-6:] for c in json.load(sys.stdin)["commits"]])') (L2 ...${L2: -6}, L3 ...${L3: -6})"
  echo "  read at L2 (kept): $(read_at "$L2")"
  echo "  read at L3 (head): $(read_at "$L3")"
done
