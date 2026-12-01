# Nested results

A read returns rows. A nested result is a row whose cells hold records and
lists, so one row per person can carry that person's friends. Nesting is
grouping plus a value: a [correlated block](index.md#correlated-blocks) groups
the rows that belong to each outer row, and `collect` turns them into one list
value. Three constructs give it, each usable on its own:

- a **record** value, `{ name: $f.name, age: $f.age }`;
- **`collect` over any value**: a scalar, a record, a node or edge, or a list;
- a block's own **`order` and `limit`**, which order and cut its rows per outer
  row before its aggregate reads them.

```gq
query friends_of($h: String) {
    match { $p: Person } where $p.handle = $h
    return {
        $p.name,
        collect({ name: $f.name, age: $f.age }) {
            $f: Person, $p knows $f
            order { $f.age desc }
            limit 3
        } as oldest_friends,
    }
}
```

```json
[{"p.name": "Ann", "oldest_friends": [{"name": "Cyd", "age": 40}, {"name": "Dan", "age": 25}]}]
```

## Records

A record is written `{ field: value, … }`: identifiers for names, any value
for each field, a comma between fields. It stands wherever a value does: a
`return` item, a `let`, an argument of `if` or `coalesce`, and `collect`.

- Its fields keep their written order, and each field's type and nullability
  are its value's. A record itself is never null, so a record whose fields
  are all null is still a record: `{ age: $p.age }` over a person with no age
  is `{}` in JSON, not `null`.
- A field holding a node or an edge is that node's or edge's object, the one a
  returned `$p` is.
- A field named twice is refused (`T94`), with the later field renamed as the
  fix.
- A record cannot be compared with `=` or `<`, tested with `in`, or summed
  (`T7`, `T8`). It can be an `order` key, a `return distinct` item and a group
  key.
- A parameter cannot be a record (`Q023`): build one in the read from scalar
  parameters.

## `collect` over any value

`collect(x)` gathers a group's non-null values whole. With a record, a node or
an edge it returns a list of them: `collect($f) { $f: Person, $p knows $f }` is
each person's friends as node objects. With a list it returns a list of lists.
Over no rows it is `[]`, never null. A list nests as deep as the records it
holds: a record may hold a `collect` block of its own.

```gq
query circles() {
    match { $p: Person }
    return {
        $p.handle,
        collect({ name: $f.name, knows: collect($g.handle) { $g: Person, $f knows $g } }) {
            $f: Person, $p knows $f
        } as friends,
    }
}
```

## A block's `order` and `limit`

After its `where`, a block can take `order { … }` and `limit n` (`n` a
literal or an integer parameter). They order and cut the block's rows for each
outer row before its aggregate reads them, for every block: `collect`,
`count`, `sum`, `avg`, `min`, `max`, `exists`.

- `collect`'s elements come in the block's `order`, the value order breaking
  ties; with no `order` they follow the value order alone.
- Keys follow a read's `order` rules: `desc` puts nulls first, and `nulls
  first` or `nulls last` places them. Rows that tie on every key are cut by
  the tie rule (the identities of the block's bindings), so a cut is
  deterministic.
- The cut is a per-group top-k: it keeps at most the limit's rows for each
  outer row instead of sorting the block's rows.
- An `optional` takes no `order` or `limit` (`Q020`): draw ordered, cut rows
  with `from` over an inline read.

## The value order of lists and records

Lists and records order and compare by one rule, so `order`, `distinct`,
grouping and the tie rule accept them like any value:

- a list element by element, a shorter prefix first (`[]` before `["a"]`
  before `["a", "c"]`);
- a record field by field, in its written order;
- a null element or field after every value; a null list or record after
  every list or record.

## Encoding

A nested value is encoded the same way at every door. In JSON a record is an
object, a list an array, and a nested node or edge the object a returned one
is; a null field is left out of its object as a null cell is left out of its
row. In Arrow a record is a `Struct` whose fields are all nullable, a list a
`List`, and a node or edge the `Struct` a returned one is. The CLI's table and
CSV formats print a nested cell as its JSON.

## What stays out

A list is a value. It is not turned back into rows or taken apart:

| Written | Refused with | Write instead |
|---|---|---|
| `unwind $l as $x`, `for $x in $l` | `Q012`, `Q014` | the nodes and edges the list stands for, in `match`; `<value> in $l` |
| `$l[0]`, `$l[1..2]` | `Q022` | `<value> in $l`, or a block's `order` and `limit` |
| `[x in $l \| f(x)]` | `Q022` | `collect(f(…)) { … }` over the rows |
| `$p { .name, .age }` (Cypher) | `Q014`, fixed | `{ name: $p.name, age: $p.age }` |
| `$p { name, friends { name } }` (GraphQL) | `Q014` | a record and a `collect` block |
| a relation as a column | `T69` | a `collect` block |
