#!/bin/bash
# s3run.sh N RTT_LABEL  (RTT_LABEL 0 or 20) — each binary x op x rep on a shallow clone of one base in S3
set -uo pipefail
N=$1; RTT=$2; B=/src/bench-bin; OUT=$B/out; mkdir -p $OUT $B/data/$N
REPS=${REPS:-3}
. $B/env.sh
BASE=s3://omnigraph-ci/bench/$N/indexed.omni
if [ ! -f $B/data/$N/base.ok ]; then
  rm -rf $B/data/$N/local.omni
  python3 -I $B/gen.py 0 $N base > $B/data/$N/base.jsonl
  $B/og-v1 init --schema $B/schema.pg $B/data/$N/local.omni >/dev/null 2>&1
  $B/og-v1 load --data $B/data/$N/base.jsonl --mode overwrite --set load_source_max_bytes=4000000000 --set write_max_bytes=4000000000 --target $B/data/$N/local.omni --yes >/dev/null 2>$B/data/$N/base.err || { tail -3 $B/data/$N/base.err; exit 1; }
  $B/og-v1 index build --target $B/data/$N/local.omni >/dev/null 2>&1
  rm $B/data/$N/base.jsonl
  $B/upload.sh $B/data/$N/local.omni bench/$N/indexed.omni
  rm -rf $B/data/$N/local.omni; touch $B/data/$N/base.ok
fi
if [ $RTT = 0 ]; then PORT=9101; PST=$B/proxy0.json; elif [ $RTT = 20bw ]; then PORT=9102; PST=$B/proxy20bw.json; else PORT=9100; PST=$B/proxy20.json; fi
export AWS_ENDPOINT_URL=http://127.0.0.1:$PORT AWS_ENDPOINT_URL_S3=http://127.0.0.1:$PORT
for op in ${OPS:-mixed present new}; do
  python3 -I $B/gen2.py $op $N > $B/data/$N/$op.jsonl
  for label in ${LABELS:-before after}; do
    bin=$B/og-$label
    for rep in $(seq 1 $REPS); do
      cp $PST $B/pre.json; sleep 0.3; cp $PST $B/pre.json
      ok=0
      for attempt in 1 2 3; do
        tgt=s3://omnigraph-ci/bench/$N/run-$label-$op-$RTT-$rep-$attempt-$(date +%s%N).omni
        cp $PST $B/pre.json; sleep 0.3; cp $PST $B/pre.json
        if $bin load --data $B/data/$N/$op.jsonl --mode merge --base $BASE --target $tgt --yes --stats $OUT/s3-$RTT-$label-$op-$N-$rep.json >/dev/null 2>$B/data/$N/err.txt; then ok=1; break; fi
        echo "RETRY $label $op rep$rep attempt$attempt: $(tail -2 $B/data/$N/err.txt | head -1 | cut -c1-160)"
      done
      [ $ok = 1 ] || echo "FAILED $label $op $rep"
      sleep 0.3; cp $PST $OUT/s3-$RTT-$label-$op-$N-$rep.proxy-post.json; cp $B/pre.json $OUT/s3-$RTT-$label-$op-$N-$rep.proxy-pre.json
    done
    echo "done N=$N rtt=$RTT $op $label"
  done
done
