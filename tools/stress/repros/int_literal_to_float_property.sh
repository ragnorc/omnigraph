#!/usr/bin/env bash
# An integer literal assigned to an F64 or F32 property (`f: 3`) passes lint and
# typecheck, then the write is refused with bad_request "cannot convert
# Integer(3) to Float64" as soon as it touches a row. The same value is
# accepted in a list literal (`lf: [1, 2]`), in a JSONL load (`"f": 3`) and in a
# filter (`$p.f = 3`). An update that matches no row succeeds.
# Cause: literal_to_typed_array in crates/omnigraph/src/exec/mutation.rs has no
# (Literal::Integer, Float32 | Float64) arm; its list sibling
# typed_list_literal_to_array has one.
# Usage: OG=<cli> repros/int_literal_to_float_property.sh
set -u
OG=${OG:-omnigraph}
D=$(mktemp -d); G=$D/g.omni
printf 'node P {\n  slug: String @key\n  f: F64?\n  g: F32?\n  lf: [F64]?\n}\n' > "$D/s.pg"
printf 'query ins() { insert P { slug: "a", f: 3 } }\n' > "$D/q.gq"
"$OG" init --schema "$D/s.pg" "$G" >/dev/null 2>&1
echo "lint: $("$OG" lint --schema "$D/s.pg" --query "$D/q.gq" 2>&1 | grep -o 'Lint complete.*')"
for a in 'f: 3' 'g: -3' 'f: 3.0' 'lf: [1, 2]'; do
  out=$("$OG" mutate --target "$G" --json -e "query m() { insert P { slug: \"a\", $a } }" 2>/dev/null)
  echo "insert { $a }: $(echo "$out" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("ok" if d.get("commit") else (d.get("code"), d.get("error")))')"
done
echo '{"type":"P","data":{"slug":"j","f":3,"g":2,"lf":[1,2]}}' > "$D/j.jsonl"
"$OG" load --data "$D/j.jsonl" --mode merge --target "$G" >/dev/null 2>&1 && echo "JSONL load of f: 3: ok"
