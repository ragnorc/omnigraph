# Writing a query on the first attempt

The [GQ 3 RFC](https://github.com/ragnorc/omnigraph/blob/866d1da21f1fb634ba4b84492cfc4232afad75fd/docs/rfcs/2026-11-07-gq-3.md) sets two thresholds before scoring. Across five rounds, GQ 3 must finish within five accepted answers and five correct answers of GQ 2 or do better. Each edition has 225 attempts.

- **Acceptance** passed with 219 of 225 against a minimum of 212.
- **Correctness** passed with 212 of 225 against a minimum of 188.

| Round | GQ 2 accepted | GQ 2 correct | GQ 2 unjudged | GQ 3 accepted | GQ 3 correct | GQ 3 unjudged |
|---|---:|---:|---:|---:|---:|---:|
| 1 of 5 (45 tasks) | 44 | 38 | 3 | 44 | 43 | 0 |
| 2 of 5 (45 tasks) | 44 | 39 | 3 | 44 | 43 | 0 |
| 3 of 5 (45 tasks) | 43 | 38 | 3 | 44 | 42 | 1 |
| 4 of 5 (45 tasks) | 42 | 39 | 1 | 44 | 43 | 0 |
| 5 of 5 (45 tasks) | 44 | 39 | 2 | 43 | 41 | 1 |
| All 225 | 217 | 193 | 12 | 219 | 212 | 2 |

An accepted answer compiled. A correct answer also matched the expected seeded rows, including readbacks after writes. An accepted answer without a row verdict counts toward acceptance only. The correct and unjudged columns are subsets of accepted answers.

Even giving GQ 2 credit for all 12 unjudged answers and GQ 3 none, the correctness threshold would be 200. GQ 3 would still pass.

## Where the answers missed

- All 14 unjudged answers needed prose to connect several queries. The judge could not run that prose. On hybrid retrieval (r05), three GQ 3 answers and one GQ 2 answer produced a verified result. The rest were unjudged.
- Both versions missed all five attempts on t02. The question asked for names ordered by age. Every answer returned both names and ages. The extra column changes the result shape.
- On t33, removing employment links, four GQ 3 answers declared the same query twice. All five GQ 2 attempts succeeded. The harness takes all fenced blocks in the reply, so presenting competing definitions under one name fails the same check as a duplicate in a source file.
- The two other GQ 3 refusals involved a duplicate declaration on s09 and a missing binding inside the nearest-neighbour population on r03.
- The task about the reserved edge name (t13) is sensitive to the schema rename. Omitting that task as a sensitivity check leaves GQ 3 with 214 accepted and 207 correct out of 220, against 216 accepted and 192 correct for GQ 2. The small lead in acceptance reverses. The gate above uses the full task list fixed before scoring.

## What was held constant

- GQ 2 at `f058f13c28e5a1cfa0dcf04591a4c727a90b8706` and GQ 3 at `866d1da21f1fb634ba4b84492cfc4232afad75fd`. Both judges used their own compiler and engine with the same row checks. All 34 preflight checks passed before scoring.
- The 45 shared tasks cover 26 language tasks and 19 application tasks on four datasets. Both editions used the November intents. The GQ 3 schema renames the edge `In` to `InCollection` where the new grammar requires it. The GQ 3 card and syntax differ from GQ 2, so the test measures use of each language with its own documentation.
- Each round ran each edition once. Each prompt ran in a fresh Claude Code invocation without tools or conversation history. Every reply reported `claude-sonnet-5-5`. The journal and scores matched across 450 unique edition, task and round combinations. Transport retries totaled 0. No wrong answer was retried.
- Only first attempts were scored. The 18 GQ 2 and 24 GQ 3 seeded errors were checked offline for their diagnostic codes. That check does not measure whether the model can repair a query.
- The scores describe this model, these cards and the 45 tasks. They do not estimate correctness on arbitrary graphs or on another model.

### Card SHA-256

- GQ 2 `b8ba03aea7b3cae37e65ac9b7f87ed55f655378094d0b6176dd073b41b577106`
- GQ 3 `1b89228b56ff8904d1d2ba986bdf2b05ac4ef439f72b8d5381cc73fc7c7b37a5`

## By task

| Group or task | GQ 2 accepted | GQ 2 correct | GQ 2 unjudged | GQ 3 accepted | GQ 3 correct | GQ 3 unjudged |
|---|---:|---:|---:|---:|---:|---:|
| Language (130) | 123 | 111 | 0 | 126 | 121 | 0 |
| Applications (95) | 94 | 82 | 12 | 93 | 91 | 2 |
| a01 · sum per group, ordered by the aggregate | 5 | 5 | 0 | 5 | 5 | 0 |
| a02 · two hops from a keyed node, counted | 5 | 0 | 5 | 5 | 5 | 0 |
| a03 · filter on an edge property | 5 | 5 | 0 | 5 | 5 | 0 |
| a04 · insert a node and its edges | 5 | 5 | 0 | 5 | 5 | 0 |
| a07 · filter on a sum | 5 | 5 | 0 | 5 | 5 | 0 |
| a10 · count per value of a property | 5 | 5 | 0 | 5 | 5 | 0 |
| m3 · filter on an aggregate | 5 | 5 | 0 | 5 | 5 | 0 |
| r01 · lexical ranking with the score | 5 | 5 | 0 | 5 | 5 | 0 |
| r03 · a vector window over a traversal's population | 5 | 5 | 0 | 4 | 4 | 0 |
| r05 · hybrid search by fusion | 5 | 1 | 4 | 5 | 3 | 2 |
| r06 · insert an edge | 5 | 5 | 0 | 5 | 5 | 0 |
| r08 · count per destination | 5 | 5 | 0 | 5 | 5 | 0 |
| r09 · bounded multi-hop | 5 | 5 | 0 | 5 | 5 | 0 |
| s01 · one hop, ordered | 5 | 5 | 0 | 5 | 5 | 0 |
| s02 · group by a property | 5 | 5 | 0 | 5 | 5 | 0 |
| s03 · two aggregates over one traversal | 4 | 1 | 3 | 5 | 5 | 0 |
| s05 · insert an edge | 5 | 5 | 0 | 5 | 5 | 0 |
| s07 · distinct count under an existence test | 5 | 5 | 0 | 5 | 5 | 0 |
| s08 · filter on a count | 5 | 5 | 0 | 5 | 5 | 0 |
| s09 · two hops through a shared neighbour | 5 | 5 | 0 | 4 | 4 | 0 |
| t01 · key lookup | 5 | 5 | 0 | 5 | 5 | 0 |
| t02 · comparison filter | 5 | 0 | 0 | 5 | 0 | 0 |
| t03 · string predicate | 5 | 5 | 0 | 5 | 5 | 0 |
| t04 · membership in a list literal | 5 | 5 | 0 | 5 | 5 | 0 |
| t05 · membership in a list property | 5 | 5 | 0 | 5 | 5 | 0 |
| t06 · null test | 5 | 5 | 0 | 5 | 5 | 0 |
| t10 · one hop, edge bound | 5 | 5 | 0 | 5 | 5 | 0 |
| t11 · either orientation | 5 | 5 | 0 | 5 | 5 | 0 |
| t13 · edge whose name is a reserved word | 1 | 1 | 0 | 5 | 5 | 0 |
| t14 · traversal against schema order | 5 | 5 | 0 | 5 | 5 | 0 |
| t15 · count per group | 5 | 5 | 0 | 5 | 5 | 0 |
| t16 · distinct counts | 5 | 5 | 0 | 5 | 5 | 0 |
| t18 · count block with a parameter bound | 5 | 5 | 0 | 5 | 5 | 0 |
| t19 · existence and absence | 5 | 5 | 0 | 5 | 5 | 0 |
| t24 · nearest window | 5 | 5 | 0 | 5 | 5 | 0 |
| t25 · nearest with the distance returned | 5 | 5 | 0 | 5 | 5 | 0 |
| t27 · lexical ranking | 5 | 5 | 0 | 5 | 5 | 0 |
| t28 · lexical filter without a score | 5 | 5 | 0 | 5 | 5 | 0 |
| t29 · hybrid, fused | 5 | 5 | 0 | 5 | 5 | 0 |
| t32 · insert a node and a keyed edge | 5 | 5 | 0 | 5 | 5 | 0 |
| t33 · delete by predicate | 5 | 5 | 0 | 1 | 1 | 0 |
| t34 · write whose targets come from a traversal | 5 | 5 | 0 | 5 | 5 | 0 |
| t37 · unattached branch snapshot | 5 | 0 | 0 | 5 | 5 | 0 |
| t38 · the engine catalogue | 2 | 0 | 0 | 5 | 5 | 0 |
| t39 · annotations on a declaration | 5 | 5 | 0 | 5 | 5 | 0 |
