#!/bin/bash
# usage: matrix.sh BIN LABEL ; 3 fresh processes per cell; prints jsonl
export OMNIGRAPH_QUERY_MEMORY_BYTES=$((24<<30))
BIN=$1; L=$2; cd /src/rb
for q in point hop1 hop2; do
  name=point; [ $q != point ] && name=hop
  reps=4000; [ $q = hop1 ] && reps=1500; [ $q = hop2 ] && reps=600
  for p in 1 2 3; do echo "$L single $($BIN g100k q/$q.gq $name data/vals_100000.txt $reps 1)"; done
done
for q in point hop2; do
  name=point; [ $q != point ] && name=hop
  for t in 1 2 4 8 16; do
    for p in 1 2 3; do
      reps=$((1500*t)); [ $q = hop2 ] && reps=$((300*t))
      echo "$L conc $($BIN g100k q/$q.gq $name data/vals_100000.txt $reps $t)"
    done
  done
done
