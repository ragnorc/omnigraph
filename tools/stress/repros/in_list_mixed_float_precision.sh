#!/usr/bin/env bash
# A list literal that mixes integers above 2^53 with a float compares the wrong
# values. `n in [9007199254740993, 2.0]` on an I64 property returns the row whose
# n is 9007199254740992 and misses the row holding 9007199254740993, though the
# equivalent `n = 9007199254740993 or n = 2.0` returns that row; a delete with
# that where removes the wrong row. `n in [9007199254740993, 0.5]` matches both
# rows. The same holds on v0.17.1.
# A list literal is one operand: one float member makes it [F64], and
# literal_type (typecheck.rs) types the list [F64]; comparison_types
# (crates/omnigraph-compiler/src/ir/coerce.rs) then either narrows the whole list
# to the column's type when every member round-trips (literal_round_trips first
# rounds each Integer member through f64, "an Integer element inside an F64 list
# is an F64 value before narrowing"), so 9007199254740993 becomes
# 9007199254740992, or compares column and members as F64 (common_numeric).
# Since #1578 the same holds for U64 members above the I64 range.
# Usage: OG=<cli> repros/in_list_mixed_float_precision.sh
set -u
OG=${OG:-omnigraph}
D=$(mktemp -d); G=$D/g.omni
printf 'node P {\n  slug: String @key\n  n: I64?\n  u: U64?\n}\n' > "$D/s.pg"
"$OG" init --schema "$D/s.pg" "$G" >/dev/null 2>&1
"$OG" mutate --target "$G" --params '{"u1":"18446744073709551614","u2":"18446744073709551615"}' \
  -e 'query m($u1: U64, $u2: U64) { insert P { slug: "a", n: 9007199254740993, u: $u1 } insert P { slug: "b", n: 9007199254740992, u: $u2 } }' >/dev/null 2>&1
for e in '$p.n in [9007199254740993, 2.0]' '$p.n = 9007199254740993 or $p.n = 2.0' '$p.n in [9007199254740993, 0.5]' '$p.n = 9007199254740993 or $p.n = 0.5' '$p.u in [18446744073709551615, 0.5]' '$p.u = 18446744073709551615 or $p.u = 0.5'; do
  out=$("$OG" query --target "$G" --json -e "query q() { match { \$p: P
 $e } return { \$p.slug } order { \$p.slug } }" 2>/dev/null)
  echo "$e -> $(echo "$out" | python3 -c 'import json,sys; d=json.load(sys.stdin); print([r["p.slug"] for r in d["rows"]] if "rows" in d else d.get("error"))')"
done
"$OG" mutate --target "$G" -e 'query d() { delete P where n in [9007199254740993, 2.0] }' >/dev/null 2>&1
echo "after delete where n in [9007199254740993, 2.0], left (expected only b, n=9007199254740992):"
"$OG" export --target "$G" 2>/dev/null
