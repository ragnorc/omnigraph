#!/bin/bash
export OMNIGRAPH_QUERY_MEMORY_BYTES=$((24<<30)); cd /src/rb
for q in "point point 3000" "hop1 hop 1200" "hop2 hop 500"; do set -- $q
 for r in 1 2 3 4 5 6; do for b in before after; do
  echo "$1 $b $(./ogh-$b g100k q/$1.gq $2 data/vals_100000.txt $3 1 | python3 -c 'import sys,json;j=json.load(sys.stdin);print(j["p50_us"],j["p95_us"],j["p99_us"])')"
 done; done; done
