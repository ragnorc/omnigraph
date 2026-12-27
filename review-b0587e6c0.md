# GQ 3 after the shared-name fix

[Compiler and tests](https://github.com/ragnorc/omnigraph/tree/b0587e6c084989e2cafa81f9b136fd493c51d2d6) · [Captured checks](checks-b0587e6c0.txt) · [Parser ledger](parser-b0587e6c0.tsv) · [Earlier paired evaluation and diagnostic repairs](acceptance-decebf3ca.md)

## Which rows can change?

A node type can declare ordinary properties named `from` and `to`. When an edge type has the same name, the original GQ 3 branch accepted an old edge-shaped insert and wrote a node. A local execution against the schema below produced one node and zero edges before the change.

```pg
node Link { from: String  to: String  label: String? }
edge Link: Link -> Link
```

Now the compiler resolves the target before any assignment or key check. A bare shared name is T62 even with both endpoints present. A qualified name looks only in its own namespace. Update and delete already take a bound variable. A typed predicate on a qualified or ambiguous target gets Q008 and manual guidance. A suggested edit that dropped the prefix could change an edge delete into a node delete.

The two comparison fixtures preserve their schemas. All 31 results were compared. Four old typed predicate writes now fail during parsing. The node-only property on an edge update now fails the edge property check, replacing the blanket refusal of edge updates. The remaining two differences are the code for a keyless replacement and the code for an endpoint read on a node. Both editions refused all seven statements. No store request limit increased. A separate case writes an edge, changes its weight, reads it back and deletes it while the nodes remain.

### What the refusal tests caught

Lint used to suggest a node binding for a bare `delete Link where …` when the schema also declared a `Link` edge. The same mistake could hide in a later statement or reappear when the parser recovered from `==`. Lint and the migration tests now ask the same resolver used by named writes whether each target is unique. If the rewrite needs the author to choose a namespace, they get guidance without a replacement. With no schema, the parser labels the hypothetical rewrite for review. The read-only CLI probes also checked the source files byte for byte.

## Parser review

Both historical snapshots are unchanged. The review tries the raw text first and replays diagnostic edits on a private copy, in descending byte order within a suggestion. It stops on success, lack of an edit or a limit of 20 passes. No case hit that limit. Manual examples in the ledger do not count as successful suggestions. The compiler checks declarations against the evaluation schema as an additional observation. Many adversarial inputs use deliberately absent types or fields.

| Historical expectation | Original | Amended |
|---|---:|---:|
| Expected to parse | 230 | 218 |
| Parsed on the first attempt | 38 | 43 |
| Parsed after diagnostic edits | 185 | 169 |
| Required manual interpretation | 7 | 6 |
| Expected refusals that parsed immediately | 4 | 6 |
| Explicit match trees compared | 51 | 43 |

All explicit match trees agreed after translating three differences in the headers. A vertical bar separates elements, now commas. A property brace becomes an equality on the binding. The ranked column `embedding` becomes `$d.embedding`. The audit constructs a separate query from each translated header and compares the parsed pattern nodes. It also prints and reparses each successfully parsed declaration without settings. The printer covers declarations only. The audit checks statement kinds and settings separately.

**Tree agreement has limits.** In 1-29 the old header expects a comparison inside the value of a let, which reads the name being defined. The task asks for a negative filter after the binding. The header's tree gives T6. Writing a comma before the negative operand compiles. The ledger keeps both observations.

Four old successes use a quoted edge called `in`. The evaluation schema now uses `InCollection`. The optional nearest-neighbor case needs a distinct population binding, a named score and an explicit join on document identity. The SQL-style distinct call becomes `return distinct`. The six reviewed rewrites type-check. The remaining case is a schema declaration, verified separately as a .pg file.

Of the four original negative cases that now parse, two are supported writes and two are annotations rejected with T80. In the amended snapshot, a space before the nearest call parses but the unnamed score gives T85. The amended budget with `plan:` compiles, while the unknown annotation receives T80. Five original cases expected a repair and still lack a complete parser edit. Two use malformed edition headers, two expect list expansion and one asks for a traversal through a property path.

**Keep acceptance open.** A matching pattern is evidence about parsing. Most tasks do not specify an independent expected tree, and the checks above cannot certify that each rewritten query returns its intended rows. The historical evaluation used the commits named in the earlier review. No new model responses were requested.

## What counts as a comparison?

During local testing a rebuild replaced the executable while workers were running. Five cases in one measured run lost results. The runner labels both an interrupted worker and a difference in storage measurements as a replay mismatch. The comparator used to classify both as a cost warning. It now requires two successful executions that agree on the seed, environment and every observation except I/O evidence and timing before issuing that warning. The same interrupted reports now fail the comparison. Running the five cases again with a fixed executable recovered 47 paired results and 45 request totals.

A separate coverage hole affected four graph log fixtures. The runner exited successfully on the default catalog even though it selected zero workers. That made identical skips look like agreement. Both versions now run on the log when either header requires it. The comparator rejects a missing first trace, including when it reads saved reports. This recovers 55 results and 51 request totals. All agree across versions.

The [complete checks](checks-b0587e6c0.txt) use stable binaries. Both full runs started from scratch after the lint correction. Every fixture was checked against its version's source text with the same deterministic runner settings. The comparison used one executable per version throughout the retained results.

Of 3,327 GQ 2 inputs, 922 compiled as written and 2,266 with in-memory suggestions (2,205 without review edits). All 139 manual cases had a compiling counterpart. We excluded 51 inputs without a usable schema and 342 steps expecting errors. All 198 required plan comparisons passed.

The migration test applies suggestions to copies in memory. The CLI leaves files unchanged. Compilation alone cannot establish that a write affects the intended row.
