#!/bin/bash
# ingest.sh N BIN LABEL MODE : ingest N fresh rows into an empty graph in 8192-row chunks (the keyed cap)
set -euo pipefail
N=$1; BIN=$2; LABEL=$3; MODE=$4; B=/tmp/bench; D=$B/ingest/$LABEL-$MODE-$N; OUT=$B/out
rm -rf $D; mkdir -p $D
$BIN init --schema $B/schema.pg $D/g.omni >/dev/null 2>&1
t0=$(date +%s.%N); maxrss=0; chunks=0
for ((s=0; s<N; s+=8192)); do
  c=$((N-s<8192?N-s:8192))
  python3 -I $B/gen.py $s $c ing > $D/c.jsonl
  $BIN load --data $D/c.jsonl --mode $MODE --target $D/g.omni --yes --stats $D/s.json >/dev/null 2>&1
  r=$(python3 -c "import json;print(json.load(open('$D/s.json'))['peak_rss_bytes'])")
  [ $r -gt $maxrss ] && maxrss=$r
  chunks=$((chunks+1))
done
t1=$(date +%s.%N)
commits=$($BIN commit list --target $D/g.omni --json 2>/dev/null | python3 -c 'import sys,json;d=json.load(sys.stdin);print(len(d.get("commits",d)) if isinstance(d,dict) else len(d))')
files=$(find $D/g.omni -type f | wc -l)
rows=$($BIN query --help >/dev/null 2>&1; echo na)
echo "{\"n\":$N,\"mode\":\"$MODE\",\"label\":\"$LABEL\",\"chunks\":$chunks,\"total_s\":$(python3 -c "print(round($t1-$t0,1))"),\"commits\":$commits,\"files\":$files,\"max_chunk_peak_rss_mib\":$((maxrss/1048576))}" | tee $OUT/ingest-$LABEL-$MODE-$N.json
rm -rf $D
