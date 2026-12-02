#!/usr/bin/env bash
# Reads at graph commits that `cleanup --keep 1` removed. Each read must be a
# typed refusal; the candidate answers some of them with code internal
# ("historical published dataset version N was reclaimed"), which the server
# maps as "an internal retention surprise" (omnigraph-server lib.rs).
# Usage: OG=<cli> repros/read_reclaimed_commit_internal.sh
set -u
OG=${OG:-omnigraph}
D=$(mktemp -d); G=$D/g.omni
printf 'node P {\n  slug: String @key\n  v: I64\n}\n' > "$D/s.pg"
"$OG" init --schema "$D/s.pg" "$G" >/dev/null 2>&1
ids=()
load() { printf '{"type":"P","data":{"slug":"%s","v":%s}}\n' "$2" "$3" > "$D/r.jsonl"
  "$OG" load --data "$D/r.jsonl" --mode merge --branch "$1" --target "$G" --json 2>/dev/null \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["commit"]["graph_commit_id"])'; }
ids+=("$(load main a 1)"); ids+=("$(load main b 2)")
"$OG" branch create feat --target "$G" >/dev/null 2>&1
ids+=("$(load feat f 1)"); ids+=("$(load main a 3)"); ids+=("$(load feat f 2)"); ids+=("$(load main c 4)")
"$OG" cleanup --keep 1 --confirm --yes --target "$G" --json >/dev/null 2>&1; echo "cleanup --keep 1 exit=$?"
for c in "${ids[@]}"; do
  out=$("$OG" query -e 'query q() { match { $p: P } return { $p.slug } }' --snapshot "$c" --target "$G" --json 2>&1); rc=$?
  code=$(echo "$out" | grep -o '"code": "[a-z_]*"' | head -1)
  msg=$(echo "$out" | grep -o '"error": "[^"]*"' | head -1 | cut -c1-110)
  echo "read at $c: exit=$rc ${code:-rows} $msg"
done
