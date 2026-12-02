#!/bin/bash
# run.sh N  — builds the base once, then measures each binary on a fresh copy.
set -euo pipefail
N=$1; B=/tmp/bench; D=$B/data/$N; OUT=$B/out; mkdir -p $D $OUT
BEFORE=/tmp/og-before; AFTER=${AFTER:-/tmp/og-after}
if [ ! -d $D/base.omni ]; then
  python3 -I $B/gen.py 0 $N base > $D/base.jsonl
  $BEFORE init --schema $B/schema.pg $D/base.omni >/dev/null
  $BEFORE load --data $D/base.jsonl --mode overwrite --set load_source_max_bytes=4000000000 --set write_max_bytes=4000000000 --target $D/base.omni --yes --stats $OUT/base-$N.json >/dev/null
  $BEFORE index build --target $D/base.omni --stats $OUT/index-$N.json >/dev/null
  rm $D/base.jsonl
fi
REPS=${REPS:-5}
for mode in mixed new; do
  python3 -I $B/gen2.py $mode $N > $D/$mode.jsonl
  lm=merge; [ $mode = new ] && lm=append
  for label in before after; do
    bin=$BEFORE; [ $label = after ] && bin=$AFTER
    for rep in $(seq 1 $REPS); do
      rm -rf $D/run.omni; cp -r $D/base.omni $D/run.omni
      c0=$($bin commit list --target $D/run.omni --json 2>/dev/null | python3 -c 'import sys,json;d=json.load(sys.stdin);print(len(d.get("commits",d)) if isinstance(d,dict) else len(d))')
      f0=$(find $D/run.omni -type f | wc -l)
      s=$OUT/$label-$mode-$N-$rep.json
      $bin load --data $D/$mode.jsonl --mode $lm --target $D/run.omni --yes --stats $s >/dev/null 2>&1
      c1=$($bin commit list --target $D/run.omni --json 2>/dev/null | python3 -c 'import sys,json;d=json.load(sys.stdin);print(len(d.get("commits",d)) if isinstance(d,dict) else len(d))')
      f1=$(find $D/run.omni -type f | wc -l)
      echo "{\"n\":$N,\"mode\":\"$lm\",\"label\":\"$label\",\"rep\":$rep,\"commits_added\":$((c1-c0)),\"files_added\":$((f1-f0))}" > $OUT/$label-$mode-$N-$rep.meta.json
    done
    echo "done N=$N $lm $label"
  done
done
