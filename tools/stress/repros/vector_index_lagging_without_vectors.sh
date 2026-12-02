#!/usr/bin/env bash
# A vector index that was built while the type held vectors, after which no
# live entity holds a vector, reports `lagging` / `uncovered_entities` with
# remedy `index_build`. `index build` cannot clear it (KMeans has no vector to
# train on; it lists the index as pending), so the status stays `lagging` and
# keeps naming a command that cannot help. docs/user/operations/index-status.md
# names this data condition `unbuildable` with remedy `load_vectors`.
# Usage: OG=<cli> repros/vector_index_lagging_without_vectors.sh
set -u
OG=${OG:-omnigraph}
D=$(mktemp -d); G=$D/g.omni
printf 'node P {\n  slug: String @key\n  v: Vector(2)? @index\n}\n' > "$D/s.pg"
"$OG" init --schema "$D/s.pg" "$G" >/dev/null 2>&1
st() { "$OG" index status --target "$G" --json 2>/dev/null | python3 -c 'import json,sys; [print("  status v:", i["state"], i.get("reason"), i.get("remedy"), i.get("entities_indexed"), i.get("entities_unindexed")) for i in json.load(sys.stdin)["indexes"] if i["property"]=="v"]'; }
echo '{"type":"P","data":{"slug":"a","v":[1.0,2.0]}}' > "$D/a.jsonl"
"$OG" load --data "$D/a.jsonl" --mode append --target "$G" >/dev/null 2>&1
"$OG" index build --target "$G" >/dev/null 2>&1
echo "after load with a vector and index build:"; st
"$OG" mutate -e 'query d() { delete P where slug = "a" }' --target "$G" >/dev/null 2>&1
echo '{"type":"P","data":{"slug":"b"}}' > "$D/b.jsonl"
"$OG" load --data "$D/b.jsonl" --mode append --target "$G" >/dev/null 2>&1
echo "after delete of a and load of b with no vector:"; st
"$OG" index build --target "$G" --json 2>/dev/null | python3 -c 'import json,sys; [print("  index build pending:", p["property"], p["reason"][:150]) for p in json.load(sys.stdin)["pending_indexes"] if p["property"]=="v"]'
echo "after index build:"; st
echo "for comparison, the same type never built reads:"
G2=$D/g2.omni; "$OG" init --schema "$D/s.pg" "$G2" >/dev/null 2>&1
"$OG" load --data "$D/b.jsonl" --mode append --target "$G2" >/dev/null 2>&1
"$OG" index status --target "$G2" --json 2>/dev/null | python3 -c 'import json,sys; [print("  status v:", i["state"], i.get("reason"), i.get("remedy")) for i in json.load(sys.stdin)["indexes"] if i["property"]=="v"]'
