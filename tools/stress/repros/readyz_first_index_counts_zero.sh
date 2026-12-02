#!/usr/bin/env bash
# The first /readyz index_counts after a server start is all zeros and is
# served for about a minute, although main has declared indexes. The first
# /readyz poll (an orchestrator polls it while the graph is still loading)
# takes the refresh ticket; the handler passes only GraphEntry::Ready engines,
# none yet, and index_coverage::probe sums nothing into a complete figure.
# REFRESH_AFTER (60 s) then keeps it. docs/user/operations/index-status.md:
# index_counts "is absent until the first probe finishes or when a graph could
# not be probed". The figure after a minute also counts a vector index with
# no vectors as missing where `index status` says unbuildable (unprobed read).
# Usage: OG=<cli> OGS=<server> repros/readyz_first_index_counts_zero.sh [port]
set -u
OG=${OG:-omnigraph}; OGS=${OGS:-omnigraph-server}; PORT=${1:-19299}
D=$(mktemp -d); cd "$D"; mkdir root
printf 'node P {\n  slug: String @key\n  v: Vector(2)? @index\n}\n' > g.pg
printf 'version: 1\nmetadata:\n  name: rz\ngraphs:\n  g:\n    schema: g.pg\n' > cluster.yaml
unlock() { lid=$("$OG" cluster status --target ./root --json 2>/dev/null | grep -o '"lock_id": "[^"]*"' | head -1 | cut -d'"' -f4); [ -n "$lid" ] && "$OG" cluster force-unlock "$lid" --target ./root --yes >/dev/null 2>&1; true; }
"$OG" cluster apply --target ./root --config . --json >/dev/null 2>&1; unlock
echo '{"type":"P","data":{"slug":"a"}}' > a.jsonl
"$OG" load --data a.jsonl --mode append --target ./root --graph g >/dev/null 2>&1
"$OG" index status --target ./root --graph g --json 2>/dev/null | python3 -c 'import json,sys; print("index status of main:", [(i["property"], i["state"]) for i in json.load(sys.stdin)["indexes"]])'
unlock
OMNIGRAPH_SERVER_BEARER_TOKENS_JSON='{"act-a":"tok-a"}' "$OGS" --cluster ./root --bind 127.0.0.1:$PORT > server.log 2>&1 & SP=$!
t0=$(date +%s)
for i in $(seq 1 40); do
  o=$(curl -s http://127.0.0.1:$PORT/readyz) && [ -n "$o" ] && echo "$(( $(date +%s)-t0 ))s $(echo "$o" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["status"], "ready_graphs", d["ready_graph_count"], "index_counts", d.get("index_counts"))')"
  sleep 2
done | uniq -f1
kill $SP; wait $SP 2>/dev/null
