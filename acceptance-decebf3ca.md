# GQ 3 acceptance review

**Keep the RFC in draft.** The first-attempt thresholds pass. The measured comparison now reaches the same number of results as the ordinary comparison. The historical parser corpus still needs a reviewed mapping to the grammar proposed for release.

This review covers [GQ 3 at decebf3ca](https://github.com/ragnorc/omnigraph/tree/decebf3cab8657193f59cc0c838d2fde5ba2b2b0) and [the stacked Lean revision](https://github.com/ragnorc/omnigraph/tree/e77246b5785f1e0726013124c99b2b638b5ce140). See the [RFC criteria](https://github.com/ragnorc/omnigraph/blob/decebf3cab8657193f59cc0c838d2fde5ba2b2b0/docs/rfcs/2026-11-07-gq-3.md) and [captured output](checks-decebf3ca.txt).

## What the evidence supports

| Question | Evidence | Decision |
|---|---|---|
| Can the two editions be compared without losing the concurrent writes? | Each run covers 571 cases and 3,931 paired results. The measured run checks 3,656 request totals. | The earlier coverage gap is closed. The 92 result differences and 77 cost increases still require the RFC reviewer's agreement. |
| Does the model meet the stated thresholds? | [Five rounds of 45 tasks per edition](paired-866d1da21.md). GQ 3 accepted 219 and got 212 right. Its floors were 212 and 188. | Both pass. The small advantage in acceptance reverses if the reserved-edge task is omitted. |
| Do the diagnostics support repair? | See the separate 210 responses below. The tasks and injected errors differ. | Report the rates. The RFC sets no minimum. |
| Do the core rules compose? | The compiler tests for the closure table, the term assigned to each surface form and the uniqueness of those terms passed. The GQT cases exercise planning and execution. | This supports the tested forms. The Lean oracle receives compiled terms, so agreement cannot prove the parser selected the intended term. |
| Are every historical parsing expectation and suggested edit verified? | The original and amended parser suites predate the current grammar. The migration tests also track [inputs requiring manual decisions](manual-866d1da21.md). | Open. A successful reparse alone cannot prove a repair has the intended meaning. |
| Is indexed lexical acceleration qualified? | The exact path has a [scoring oracle fixture](https://github.com/ragnorc/omnigraph/blob/decebf3cab8657193f59cc0c838d2fde5ba2b2b0/crates/omnigraph-gqt/cases/bm25_v1_matches_the_lexical_scoring_oracle.gqt). The historical Lance 13 prototype is separate evidence. | Retain exact evaluation. Require the inversion and parity checks on the actual Lance version before enabling the proposed acceleration. |
| Will the later RFCs need another syntax break? | [Polymorphism](https://github.com/ModernRelay/omnigraph/pull/884) inspects type on a bound node. [Namespaces](https://github.com/ModernRelay/omnigraph/pull/1015) reserves graph qualification and requires stable resolution for stored imports. | The drafts now agree on the boundary. Neither endpoint storage nor federation is approved by this change. |

## Why the measurement missed results

A scripted request advances the global cursor when its work completes or the request is dropped. The old scheduler also waited until then to mark the entry taken. During modeled latency, two in-flight requests from one session could take the same turn. Four manifest checks appeared in the trace, but the session finished before reaching the third scripted check. The comparison treated matching failures as agreement and omitted later results.

The scheduler now reserves the entry at grant. A parked request owns its matching release. Other requests still run freely when the script does not name them. The test module is shared for the comparison. The GQ 2 compiler, engine, cost ledger and case inputs remain pinned. The CLI has no new behavior. Replaying the old failures now fails the comparison. The two cases pass at seeds 0 and 42 with the fixed gate, recovering 20 result comparisons and 14 request totals. No cost limit changed.

## Diagnostic-only repairs

Each response got a task, faulty text and the diagnostic, without a card or schema. The run used the same judges as the [first attempts](paired-866d1da21.md), GQ 2 at `f058f13c2` and GQ 3 at `866d1da21`. The subsequent commits changed test infrastructure and documentation. Every request reported `claude-sonnet-5-5`. There were 210 unique edition, seed and trial combinations and no retries. The offline judge reproduced all verdicts. A separate replay with read-only lint reproduced all 120 GQ 3 compilation outcomes and the first code on each refusal.

| Trial | GQ 2 accepted / 18 | GQ 2 correct / 18 | GQ 3 accepted / 24 | GQ 3 correct / 17 with expected rows | GQ 3 accepted without expected rows / 7 |
|---|---:|---:|---:|---:|---:|
| 1 | 15 | 15 | 19 | 15 | 4 |
| 2 | 17 | 17 | 19 | 15 | 4 |
| 3 | 17 | 17 | 19 | 15 | 4 |
| 4 | 16 | 16 | 19 | 15 | 4 |
| 5 | 17 | 17 | 19 | 15 | 4 |
| Pooled | 82/90 | 82/90 | 95/120 | 75/85 | 20/35 |

All 75 accepted answers with known rows matched them. The other 20 accepted GQ 3 answers have no row verdict. Across the nine shared task IDs, GQ 2 got 44 of 45 right and GQ 3 got 45 of 50 right. Even there the injected errors differ. No rates here estimate a paired causal effect.

### Where a second diagnostic appeared

Five GQ 3 seeds failed all five trials. The other 19 passed compilation on every trial. The first diagnostic on the repaired text always differed from the one supplied.

| Injected problem | Next diagnostic in the five responses |
|---|---|
| SQL `having` | Four missing inner bindings, one bare alias |
| `optional` missing its block | Five missing local bindings. Adding braces alone still leaves the employer unbound. |
| SQL `count(*)` | Five missing commas |
| Nested aggregates in a single return | Five syntax errors |
| Two rankings drawing the same name | Three missing commas, one T41 and one T79 |

The next diagnostic experiment should pin a valid query and its expected output for each task, show that the injected fault and its intended repair preserve the rest of that query, and check whether the diagnostic explains the whole legal replacement. In particular, an optional traversal needs an explicit local binding. Keep lint read-only.

## Parser corpus

The [original corpus](https://github.com/ragnorc/omnigraph/tree/b75fe3eae7bbbe9c3a848119ab78ff1b2342bd1d/docs/spikes/gq3-redteam/corpus) contained 395 texts. The [historical report](https://github.com/ragnorc/omnigraph/blob/9fef4cf3a9637a8f21f5a2a993e76bb060fd84c8/docs/spikes/gq3-grammar2.md) recorded 43 mismatches against those headers and six against 397 amended texts. The table uses the production parser on each file as written, without adding the retired edition header. It records parse acceptance only. It does not award credit for suggested edits or judge results.

| Old headers | Expected success now refused | Expected refusal now parsed |
|---|---:|---:|
| Original 395 | 192 | 4 |
| Amended 397 | 175 | 6 |

I separately compiled the four original expected refusals that now parse against the evaluation schema. Two are now supported writes, a delete with an explicit match and an edge insert using `@src` and `@dst`. Both compiled. The parser accepts the other two as annotations, but the type checker refuses `@valid` and `@budget` with T80. A parser-only mismatch therefore has two different explanations even within these four examples.

Of the 192 original expected successes now refused, 118 first report Q016, 31 Q013 and 27 Q026. The original task set needs reviewed corrections for commas, write forms and aliases. Freeze the original tasks, retain deliberate negative cases, explain each changed expectation and check the intended tree or result before counting it as resolved. See the [individual outcomes](parser-decebf3ca.tsv).

The repair archive SHA-256 is `8294a6ea882bcc0afcdbb57ffdb572dad67fde8b627c4ededed4b790cba67391`. Only aggregate repair data and parser case identifiers are included here.
