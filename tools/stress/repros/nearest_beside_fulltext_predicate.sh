#!/usr/bin/env bash
# A full-text predicate (search, match_text or fuzzy) on the binding a
# `nearest` ordering ranks is refused with code internal: "storage: Invalid
# user input: Cannot have both nearest and full text search" (Lance 15
# scanner/plan.rs). The engine configures the ranked scan's full-text
# membership filter and the vector search on one Lance scanner. The docs
# (docs/user/search/index.md, contract read:4) say nearest applies the query's
# filters before it ranks. With or without `index build`; v0.17.1 does the same.
# `$d.body contains $q` (a substring test) is accepted.
# Usage: OG=<cli> repros/nearest_beside_fulltext_predicate.sh
set -u
OG=${OG:-omnigraph}
D=$(mktemp -d); G=$D/g.omni
printf 'node D {\n  slug: String @key\n  body: String @index\n  v: Vector(2)\n}\n' > "$D/s.pg"
printf '%s\n' '{"type":"D","data":{"slug":"a","body":"red fox","v":[0.0,1.0]}}' \
  '{"type":"D","data":{"slug":"b","body":"blue fox","v":[1.0,0.0]}}' \
  '{"type":"D","data":{"slug":"c","body":"red hen","v":[0.5,0.5]}}' > "$D/d.jsonl"
"$OG" init --schema "$D/s.pg" "$G" >/dev/null 2>&1
"$OG" load --data "$D/d.jsonl" --mode append --target "$G" >/dev/null 2>&1
"$OG" index build --target "$G" >/dev/null 2>&1
for pred in 'search($d.body, $q)' 'match_text($d.body, $q)' 'fuzzy($d.body, $q, 1)' '$d.body contains $q'; do
  Q="query q(\$q: String, \$vec: Vector(2)) { match { \$d: D
 $pred } return { \$d.slug } order { nearest(\$d.v, \$vec) } limit 2 }"
  out=$("$OG" query -e "$Q" --params '{"q":"red","vec":[0.0,1.0]}' --target "$G" --json 2>/dev/null)
  echo "$pred: $(echo "$out" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["rows"] if "rows" in d else (d.get("code"), d.get("error","")[:80]))')"
done
echo "expected for each: [{'d.slug': 'a'}, {'d.slug': 'c'}]"
