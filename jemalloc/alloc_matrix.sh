#!/bin/bash
# usage: alloc_matrix.sh BIN_PREFIX OUT ; allocators interleaved per cell, 3 fresh processes each
export OMNIGRAPH_QUERY_MEMORY_BYTES=$((24<<30)); cd /src/rb
for q in point hop1 hop2; do
  name=hop; [ $q = point ] && name=point
  for t in 1 2 4 8 16; do
    reps=$((1500*t)); [ $q = hop1 ] && reps=$((500*t)); [ $q = hop2 ] && reps=$((200*t))
    for p in 1 2 3; do for a in system jemalloc mimalloc; do
      echo "$q $(./bin/$1-$a g100k q/$q.gq $name data/vals_100000.txt $reps $t)"
    done; done
  done
done
