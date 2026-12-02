#!/usr/bin/env bash
# `index status` reports a declared vector index on a type with no vectors as
# `unbuildable` (remedy load_vectors). `upgrade --check` counts the same index
# as `missing`, and so does `/readyz` (both call index_status_unprobed, which
# skips the trainability probe). docs/user/operations/index-status.md says
# both carry the state counts and exempts only the load receipt; an alert on
# `missing` then fires for an index that `index build` cannot build.
# Usage: OG=<cli> repros/index_counts_unbuildable_as_missing.sh
set -u
OG=${OG:-omnigraph}
D=$(mktemp -d); G=$D/g.omni
printf 'node P {\n  slug: String @key\n  v: Vector(2)? @index\n}\n' > "$D/s.pg"
"$OG" init --schema "$D/s.pg" "$G" >/dev/null 2>&1
echo '{"type":"P","data":{"slug":"a"}}' > "$D/a.jsonl"
"$OG" load --data "$D/a.jsonl" --mode append --target "$G" >/dev/null 2>&1
"$OG" index build --target "$G" >/dev/null 2>&1
"$OG" index status --target "$G" --json 2>/dev/null | python3 -c 'import json,sys; c={}; [c.__setitem__(i["state"], c.get(i["state"],0)+1) for i in json.load(sys.stdin)["indexes"]]; print("index status counts:  ", dict(sorted(c.items())))'
"$OG" upgrade --check --target "$G" --json 2>/dev/null | python3 -c 'import json,sys; s=json.load(sys.stdin)["indexes"]["branches"][0]["states"]; print("upgrade --check counts:", {k:v for k,v in sorted(s.items()) if v})'
