#!/usr/bin/env bash
# On a graph stamped v19 by `omnigraph upgrade` (created by 0.17.x), a branch
# start at a commit that cleanup removed fails with code internal "is missing
# data". A fresh v20 graph answers 410 snapshot_released for the same steps.
# Usage: OG=<candidate cli> OLD=<0.17.x cli> repros/fork_released_commit_v19.sh
set -u
OG=${OG:?}; OLD=${OLD:?}
for kind in upgraded-v19 fresh-v20 old-0.17-v18; do
  D=$(mktemp -d); G=$D/g.omni
  printf 'node P {\n  slug: String @key\n  v: I64\n}\n' > "$D/s.pg"
  B=$OG; [ "$kind" = old-0.17-v18 ] && B=$OLD
  if [ "$kind" = fresh-v20 ]; then "$OG" init --schema "$D/s.pg" "$G" >/dev/null 2>&1
  else "$OLD" init --schema "$D/s.pg" "$G" >/dev/null 2>&1; [ "$kind" = upgraded-v19 ] && "$OG" upgrade --target "$G" >/dev/null 2>&1; fi
  ids=()
  for i in 1 2 3; do printf '{"type":"P","data":{"slug":"s%s","v":%s}}\n' $i $i > "$D/r.jsonl"
    ids+=("$("$B" load --data "$D/r.jsonl" --mode merge --target "$G" --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["commit"]["graph_commit_id"])')"); done
  "$B" cleanup --keep 1 --confirm --yes --target "$G" >/dev/null 2>&1
  out=$("$B" branch create probe --from-commit "${ids[0]}" --target "$G" --json 2>&1); rc=$?
  echo "$kind: fork at the first commit after cleanup --keep 1: exit=$rc $(echo "$out" | grep -o '"code": "[a-z_]*"' | head -1) $(echo "$out" | grep -o '"error": "[^"]*"' | head -1 | cut -c1-140)"
done
