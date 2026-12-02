#!/usr/bin/env bash
# A graph that 0.17.x (format 18) wrote with one named branch, then `cleanup`
# by the candidate, which cannot open that branch's tree (Lance 15 needs a
# native ref; documented in docs/user/operations/upgrade.md). Shows the
# cleanup's answer and exit code, whether any file under the root changed, and
# whether 0.17.x still reads the branch and its history afterwards.
# Usage: OLD=<0.17.x cli> NEW=<candidate cli> repros/cleanup_on_017_graph.sh
set -u
OLD=${OLD:?}; NEW=${NEW:?}
D=$(mktemp -d); G=$D/g.omni
printf 'node P {\n  slug: String @key\n  v: I64?\n}\n' > "$D/s.pg"
"$OLD" init --schema "$D/s.pg" "$G" >/dev/null 2>&1
row() { printf '{"type":"P","data":{"slug":"%s","v":%s}}\n' "$1" "$2" > "$D/r.jsonl"; }
for i in 1 2 3; do row "m$i" $i; "$OLD" load --data "$D/r.jsonl" --mode merge --target "$G" >/dev/null 2>&1; done
"$OLD" branch create feat --target "$G" >/dev/null 2>&1
for i in 1 2 3; do row "f$i" $i; "$OLD" load --data "$D/r.jsonl" --mode merge --branch feat --target "$G" >/dev/null 2>&1; done
for i in 4 5; do row "m$i" $i; "$OLD" load --data "$D/r.jsonl" --mode merge --target "$G" >/dev/null 2>&1; done
view() { # $1 = binary: branch list, feat export, feat commit count, main export
  echo "  branches: $("$1" branch list --target "$G" --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("branches"))' 2>/dev/null)"
  echo "  feat rows: $("$1" export --branch feat --target "$G" 2>/dev/null | wc -l)  main rows: $("$1" export --target "$G" 2>/dev/null | wc -l)"
  echo "  feat commits: $("$1" commit list --branch feat --target "$G" --json 2>/dev/null | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["commits"]))' 2>/dev/null)"
}
files() { (cd "$G" && find . -type f | sort | sha256sum | cut -c1-16; cd "$G" && find . -type f | wc -l); }
echo "0.17.x view before:"; view "$OLD"
echo "candidate view before:"; view "$NEW"
F0=$(files | tr '\n' ' ')
out=$("$NEW" cleanup --keep 1 --confirm --yes --json --target "$G" 2>&1); rc=$?
echo "candidate cleanup exit=$rc code=$(echo "$out" | python3 -c 'import json,sys,re; t=sys.stdin.read(); m=re.search(r"\"code\": \"([a-z_]+)\"",t); print(m.group(1) if m else "-")') effects=$(echo "$out" | grep -o '"effects": "[a-z]*"' | head -1)"
echo "$out" | grep -o '"error": "[^"]*"' | head -1 | cut -c1-300
F1=$(files | tr '\n' ' ')
echo "files (digest count) before: $F0 after: $F1"
echo "0.17.x view after:"; view "$OLD"
