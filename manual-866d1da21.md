# GQ 2 inputs that need a person to choose a GQ 3 form

These examples pair the original text and the successful declaration used by the fixture. Entries group identical pairs across files and occurrences. The diagnostic is the first remaining refusal after applying suggested edits in memory. The left side shows the original input before any edits.

Read each pair with its schema, setup and expected result. Some fixtures exercise a different operation to preserve a specific check, such as inserting two keys to exercise input admission. Neither successful compilation nor a matching result on one seed establishes general equivalence. Never mechanically combine writes that depend on a previous result. In particular, the age example relies on the last predicate being false for the fixture.

Reproduce with the pinned GQ 2 checkout, the GQ 3 checkout and the migration replay described in the test ownership guide. Set `OMNIGRAPH_FIX_GQ_2_SHOW=1` and pass `--nocapture` to see the inputs and counterparts.

## T4

Use the spelling derived from the declared edge type.

### duplicate_members

- `crates/omnigraph-gqt/cases/issue_659_edge_selection_semantics.gqt` #1

GQ 2

```gq
query duplicate_members() {
    match {
        $from: Person { name: "a" }
        $from (knows | kNOWS | likes | likes) $to
    }
    return { $to.name as destination }
}
```

GQ 3

```gq
query duplicate_members() {
    match { $from: Person, $from (knows | knows | likes | likes) $to, $from.name = "a" }
    return { $to.name as $destination }
}
```

## T42

An aggregate cannot order by an ungrouped field. Check that the discarded order is immaterial.

### aggregate_metadata_name_still_orders

- `crates/omnigraph-gqt/cases/issue_955_aggregate_comparison.gqt` #1

GQ 2

```gq
query aggregate_metadata_name_still_orders() {
    match { $p: Person }
    return { count($p.@id), count($p) > 0 as present }
    order { $p.@id }
}
```

GQ 3

```gq
query aggregate_metadata_without_order() {
    match { $p: Person }
    return { count($p.@id), count($p) > 0 as $present }
}
```

### constant_edge_type_still_orders_groups

- `crates/omnigraph-gqt/cases/issue_955_aggregate_comparison.gqt` #1

GQ 2

```gq
query constant_edge_type_still_orders_groups() {
    match { $f: Forum $f $e:hasMember $p }
    return { $f.title as title, count($p) > 0 as present }
    order { $e.@type }
}
```

GQ 3

```gq
query groups_without_constant_order() {
    match { $f: Forum, $f $e:hasMember $p }
    return { $f.title as $title, count($p) > 0 as $present }
}
```

### aggregate_identity_order

- `crates/omnigraph-gqt/cases/meta_fields_resolve_by_role.gqt` #1

GQ 2

```gq
query aggregate_identity_order() {
    match { $p: Person }
    return { count($p.@id) }
    order { $p.@id }
}
```

GQ 3

```gq
query aggregate_identity_without_order() {
    match { $p: Person }
    return { count($p.@id) }
}
```

## T65

Draw a ranking with from and use the score column. Verify the candidate population and window.

### distinct_literal_order

- `crates/omnigraph-gqt/cases/bm25_distinct_scores_rank_descending.gqt` #1

GQ 2

```gq
query distinct_literal_order($q: String) {
    match { $n: Note }
    return distinct { $n.slug, 1 as one }
    order { bm25($n.body, $q), 1 }
    limit 3
}
```

GQ 3

```gq
query distinct_literal_order($q: String) {
    match { let $pop = { match { $n: Note } return { $n } }, from bm25($pop, $n.body, $q) as $score }
    return distinct { $n.slug, 1 as $one }
    order { 1 }
    limit 3
}
```

### count_nearest_with_edges

- `crates/omnigraph-gqt/cases/count_over_traversal_nearest_counts_window.gqt` #1

GQ 2

```gq
query count_nearest_with_edges($q: Vector(4)) {
    match {
        $d: Doc
        $d knows $t
    }
    return { count($d) as total }
    order { nearest($d.embedding, $q) }
    limit 2
}
```

GQ 3

```gq
query count_nearest_with_edges($q: Vector(4)) {
    match {
      let $pop = { match { $d: Doc, $t: Doc, $d knows $t } return { $d, $t } },
      from nearest($pop, $d.embedding, $q, k: 2) as $distance,
    }
    return { count($d) as $total }
    limit 2
}
```

### recall_count

- `crates/omnigraph-gqt/cases/issue_563_aggregate_uncapped.gqt` #1

GQ 2

```gq
query recall_count($q: String) {
    match {
        $c: Chunk
        search($c.text, $q)
    }
    return { count($c) as total }
    order { bm25($c.text, $q) }
    limit 2
}
```

GQ 3

```gq
query recall_count($q: String) {
    match {
      let $pop = { match { $c: Chunk, match_terms($c.text, terms($q, mode: any)) } return { $c } },
      from bm25($pop, $c.text, $q) as $score,
    }
    return { count($c) as $total }
    limit 2
}
```

### largest_group

- `crates/omnigraph-gqt/cases/issue_788_search_led_aggregate_order_keys.gqt` #1

GQ 2

```gq
set engine = v2;
query largest_group($t: String) {
    match { $d: Doc }
    return { $d.kind, count($d) as n }
    order { bm25($d.text, $t), n desc }
    limit 1
}
```

GQ 3

```gq
query largest_group($t: String) {
    match { let $pop = { match { $d: Doc } return { $d } }, from bm25($pop, $d.text, $t) as $score }
    return { $d.kind, count($d) as $n }
    order { $n desc }
    limit 1
}
```

### smallest_group

- `crates/omnigraph-gqt/cases/issue_788_search_led_aggregate_order_keys.gqt` #1

GQ 2

```gq
set engine = v2;
query smallest_group($t: String) {
    match { $d: Doc }
    return { $d.kind, count($d) as n }
    order { bm25($d.text, $t), n asc }
    limit 1
}
```

GQ 3

```gq
query smallest_group($t: String) {
    match { let $pop = { match { $d: Doc } return { $d } }, from bm25($pop, $d.text, $t) as $score }
    return { $d.kind, count($d) as $n }
    order { $n asc }
    limit 1
}
```

### every_group_ordered

- `crates/omnigraph-gqt/cases/issue_788_search_led_aggregate_order_keys.gqt` #1

GQ 2

```gq
set engine = v2;
query every_group_ordered($t: String) {
    match { $d: Doc }
    return { $d.kind, count($d) as n }
    order { bm25($d.text, $t), n desc }
    limit 10
}
```

GQ 3

```gq
query every_group_ordered($t: String) {
    match { let $pop = { match { $d: Doc } return { $d } }, from bm25($pop, $d.text, $t) as $score }
    return { $d.kind, count($d) as $n }
    order { $n desc }
    limit 10
}
```

### fused_largest_group

- `crates/omnigraph-gqt/cases/issue_788_search_led_aggregate_order_keys.gqt` #1

GQ 2

```gq
set engine = v2;
query fused_largest_group($t: String) {
    match { $d: Doc }
    return { $d.kind, count($d) as n }
    order { rrf(bm25($d.text, $t), bm25($d.text, $t)), n desc }
    limit 1
}
```

GQ 3

```gq
query fused_largest_group($t: String) {
    match { let $all = { match { $d: Doc } return { $d } }, from rrf(bm25($all, $d.text, $t), bm25($all, $d.text, "needle needle"), rank_constant: 60) as $score, $d: Doc }
    return { $d.kind, count($d) as $n }
    order { $n desc }
    limit 1
}
```

### fused_smallest_group

- `crates/omnigraph-gqt/cases/issue_788_search_led_aggregate_order_keys.gqt` #1

GQ 2

```gq
set engine = v2;
query fused_smallest_group($t: String) {
    match { $d: Doc }
    return { $d.kind, count($d) as n }
    order { rrf(bm25($d.text, $t), bm25($d.text, $t)), n asc }
    limit 1
}
```

GQ 3

```gq
query fused_smallest_group($t: String) {
    match { let $all = { match { $d: Doc } return { $d } }, from rrf(bm25($all, $d.text, $t), bm25($all, $d.text, "needle needle"), rank_constant: 60) as $score, $d: Doc }
    return { $d.kind, count($d) as $n }
    order { $n asc }
    limit 1
}
```

### bm25_threshold

- `crates/omnigraph-gqt/cases/rank_call_nested_in_a_boolean_projection.gqt` #1

GQ 2

```gq
set engine = v2;
query bm25_threshold($q: String) {
    match { $d: Doc }
    return { $d.slug, bm25($d.text, $q) > 0.0 as hit }
    order { bm25($d.text, $q) desc }
    limit 2
}
```

GQ 3

```gq
query bm25_threshold($q: String) {
    match { let $pop = { match { $d: Doc } return { $d } }, from bm25($pop, $d.text, $q) as $score }
    return { $d.slug, $score > 0.0 as $hit }
    order { $score desc }
    limit 2
}
```

### nearest_threshold

- `crates/omnigraph-gqt/cases/rank_call_nested_in_a_boolean_projection.gqt` #1

GQ 2

```gq
set engine = v2;
query nearest_threshold($v: Vector(2)) {
    match { $d: Doc }
    return { $d.slug, nearest($d.embedding, $v) < 1.0 as close }
    order { nearest($d.embedding, $v) }
    limit 2
}
```

GQ 3

```gq
query nearest_threshold($v: Vector(2)) {
    match { let $pop = { match { $d: Doc } return { $d } }, from nearest($pop, $d.embedding, $v, k: 2) as $distance }
    return { $d.slug, $distance < 1.0 as $close }
    order { $distance }
    limit 2
}
```

### nearest_threshold_expression

- `crates/omnigraph-gqt/cases/rank_call_nested_in_a_boolean_projection.gqt` #1

GQ 2

```gq
set engine = v2;
query nearest_threshold_expression($v: Vector(2)) {
    match { $d: Doc }
    return { $d.slug, nearest($d.embedding, $v) < 1.0 as close }
    order { nearest($d.embedding, $v), (nearest($d.embedding, $v) < 1.0) asc }
    limit 2
}
```

GQ 3

```gq
query nearest_threshold_expression($v: Vector(2)) {
    match { let $pop = { match { $d: Doc } return { $d } }, from nearest($pop, $d.embedding, $v, k: 2) as $distance }
    return { $d.slug, $distance < 1.0 as $close }
    order { $distance, ($distance < 1.0) asc }
    limit 2
}
```

### nearest_threshold_alias

- `crates/omnigraph-gqt/cases/rank_call_nested_in_a_boolean_projection.gqt` #1

GQ 2

```gq
set engine = v2;
query nearest_threshold_alias($v: Vector(2)) {
    match { $d: Doc }
    return { $d.slug, nearest($d.embedding, $v) < 1.0 as close }
    order { nearest($d.embedding, $v), close asc }
    limit 2
}
```

GQ 3

```gq
query nearest_threshold_alias($v: Vector(2)) {
    match { let $pop = { match { $d: Doc } return { $d } }, from nearest($pop, $d.embedding, $v, k: 2) as $distance }
    return { $d.slug, $distance < 1.0 as $close }
    order { $distance, $close asc }
    limit 2
}
```

### bm25_threshold_expression

- `crates/omnigraph-gqt/cases/rank_call_nested_in_a_boolean_projection.gqt` #1

GQ 2

```gq
set engine = v2;
query bm25_threshold_expression($q: String) {
    match { $d: Doc }
    return { $d.slug, bm25($d.text, $q) > 0.18 as hit }
    order { bm25($d.text, $q) desc, (bm25($d.text, $q) > 0.18) asc }
    limit 2
}
```

GQ 3

```gq
query bm25_threshold_expression($q: String) {
    match { let $pop = { match { $d: Doc } return { $d } }, from bm25($pop, $d.text, $q) as $score }
    return { $d.slug, $score > 0.18 as $hit }
    order { $score desc, ($score > 0.18) asc }
    limit 2
}
```

### bm25_threshold_alias

- `crates/omnigraph-gqt/cases/rank_call_nested_in_a_boolean_projection.gqt` #1

GQ 2

```gq
set engine = v2;
query bm25_threshold_alias($q: String) {
    match { $d: Doc }
    return { $d.slug, bm25($d.text, $q) > 0.18 as hit }
    order { bm25($d.text, $q) desc, hit asc }
    limit 2
}
```

GQ 3

```gq
query bm25_threshold_alias($q: String) {
    match { let $pop = { match { $d: Doc } return { $d } }, from bm25($pop, $d.text, $q) as $score }
    return { $d.slug, $score > 0.18 as $hit }
    order { $score desc, $hit asc }
    limit 2
}
```

### rrf_threshold_expression

- `crates/omnigraph-gqt/cases/rank_call_nested_in_a_boolean_projection.gqt` #1

GQ 2

```gq
set engine = v2;
query rrf_threshold_expression($v: Vector(2), $q: String) {
    match { $d: Doc }
    return { $d.slug, rrf(nearest($d.embedding, $v), bm25($d.text, $q)) > 0.0325 as high }
    order { rrf(nearest($d.embedding, $v), bm25($d.text, $q)), (rrf(nearest($d.embedding, $v), bm25($d.text, $q)) > 0.0325) asc }
    limit 2
}
```

GQ 3

```gq
query rrf_threshold_expression($v: Vector(2), $q: String) {
    match { let $all = { match { $d: Doc } return { $d } }, from rrf(nearest($all, $d.embedding, $v, k: 2), bm25($all, $d.text, $q), rank_constant: 60) as $score, $d: Doc }
    return { $d.slug, $score > 0.0325 as $high }
    order { $score desc, ($score > 0.0325) asc }
    limit 2
}
```

### rrf_threshold_alias

- `crates/omnigraph-gqt/cases/rank_call_nested_in_a_boolean_projection.gqt` #1

GQ 2

```gq
set engine = v2;
query rrf_threshold_alias($v: Vector(2), $q: String) {
    match { $d: Doc }
    return { $d.slug, rrf(nearest($d.embedding, $v), bm25($d.text, $q)) > 0.0325 as high }
    order { rrf(nearest($d.embedding, $v), bm25($d.text, $q)), high asc }
    limit 2
}
```

GQ 3

```gq
query rrf_threshold_alias($v: Vector(2), $q: String) {
    match { let $all = { match { $d: Doc } return { $d } }, from rrf(nearest($all, $d.embedding, $v, k: 2), bm25($all, $d.text, $q), rank_constant: 60) as $score, $d: Doc }
    return { $d.slug, $score > 0.0325 as $high }
    order { $score desc, $high asc }
    limit 2
}
```

### recursive_rank_keys

- `crates/omnigraph-gqt/cases/rank_call_nested_in_a_boolean_projection.gqt` #1

GQ 2

```gq
set engine = v2;
query recursive_rank_keys($v: Vector(2)) {
    match { $d: Doc }
    return {
        $d.slug,
        not (nearest($d.embedding, $v) < 1.0) as far,
        nearest($d.embedding, $v) is null as missing,
        nearest($d.embedding, $v) in [0.0] as exact,
        nearest($d.embedding, $v) < 1.0 and $d.n > 5 as eligible
    }
    order {
        nearest($d.embedding, $v),
        (not (nearest($d.embedding, $v) < 1.0)) desc,
        (nearest($d.embedding, $v) is null) desc,
        (nearest($d.embedding, $v) in [0.0]) asc,
        (nearest($d.embedding, $v) < 1.0 and $d.n > 5) asc
    }
    limit 2
}
```

GQ 3

```gq
query recursive_rank_keys($v: Vector(2)) {
    match { let $pop = { match { $d: Doc } return { $d } }, from nearest($pop, $d.embedding, $v, k: 2) as $distance }
    return {
        $d.slug,
        not ($distance < 1.0) as $far,
        $distance is null as $missing,
        $distance in [0.0] as $exact,
        $distance < 1.0 and $d.n > 5 as $eligible
    }
    order {
        $distance,
        (not ($distance < 1.0)) desc,
        ($distance is null) desc,
        ($distance in [0.0]) asc,
        ($distance < 1.0 and $d.n > 5) asc
    }
    limit 2
}
```

## T68

Rename the conflicting binding while preserving the result column.

### node_0_main

- `benchmarks/fixtures/branch_merge_d50.gqt` #1
- `benchmarks/fixtures/branch_merge_d50_history64.gqt` #1
- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1
- `benchmarks/workloads/branch_merge_d50_cold.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #2

GQ 2

```gq
query node_0_main() {
    match { $n: BenchN000 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_0_main() {
    match { $node: BenchN000 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

### node_1_main

- `benchmarks/fixtures/branch_merge_d50.gqt` #1
- `benchmarks/fixtures/branch_merge_d50_history64.gqt` #1
- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1
- `benchmarks/workloads/branch_merge_d50_cold.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #2

GQ 2

```gq
query node_1_main() {
    match { $n: BenchN001 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_1_main() {
    match { $node: BenchN001 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

### node_2_main

- `benchmarks/fixtures/branch_merge_d50.gqt` #1
- `benchmarks/fixtures/branch_merge_d50_history64.gqt` #1
- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1
- `benchmarks/workloads/branch_merge_d50_cold.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #2

GQ 2

```gq
query node_2_main() {
    match { $n: BenchN002 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_2_main() {
    match { $node: BenchN002 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

### node_3_main

- `benchmarks/fixtures/branch_merge_d50.gqt` #1
- `benchmarks/fixtures/branch_merge_d50_history64.gqt` #1
- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1
- `benchmarks/workloads/branch_merge_d50_cold.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #2

GQ 2

```gq
query node_3_main() {
    match { $n: BenchN003 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_3_main() {
    match { $node: BenchN003 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

### node_0_bench_source

- `benchmarks/fixtures/branch_merge_d50.gqt` #1
- `benchmarks/fixtures/branch_merge_d50_history64.gqt` #1
- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1
- `benchmarks/workloads/branch_merge_d50_cold.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #2

GQ 2

```gq
query node_0_bench_source() {
    match { $n: BenchN000 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_0_bench_source() {
    match { $node: BenchN000 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

### node_1_bench_source

- `benchmarks/fixtures/branch_merge_d50.gqt` #1
- `benchmarks/fixtures/branch_merge_d50_history64.gqt` #1
- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1
- `benchmarks/workloads/branch_merge_d50_cold.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #2

GQ 2

```gq
query node_1_bench_source() {
    match { $n: BenchN001 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_1_bench_source() {
    match { $node: BenchN001 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

### node_2_bench_source

- `benchmarks/fixtures/branch_merge_d50.gqt` #1
- `benchmarks/fixtures/branch_merge_d50_history64.gqt` #1
- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1
- `benchmarks/workloads/branch_merge_d50_cold.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #2

GQ 2

```gq
query node_2_bench_source() {
    match { $n: BenchN002 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_2_bench_source() {
    match { $node: BenchN002 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

### node_3_bench_source

- `benchmarks/fixtures/branch_merge_d50.gqt` #1
- `benchmarks/fixtures/branch_merge_d50_history64.gqt` #1
- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1
- `benchmarks/workloads/branch_merge_d50_cold.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #2

GQ 2

```gq
query node_3_bench_source() {
    match { $n: BenchN003 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_3_bench_source() {
    match { $node: BenchN003 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

### node_0_bench_target

- `benchmarks/fixtures/branch_merge_d50.gqt` #1
- `benchmarks/fixtures/branch_merge_d50_history64.gqt` #1
- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1
- `benchmarks/workloads/branch_merge_d50_cold.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #2

GQ 2

```gq
query node_0_bench_target() {
    match { $n: BenchN000 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_0_bench_target() {
    match { $node: BenchN000 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

### node_1_bench_target

- `benchmarks/fixtures/branch_merge_d50.gqt` #1
- `benchmarks/fixtures/branch_merge_d50_history64.gqt` #1
- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1
- `benchmarks/workloads/branch_merge_d50_cold.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #2

GQ 2

```gq
query node_1_bench_target() {
    match { $n: BenchN001 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_1_bench_target() {
    match { $node: BenchN001 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

### node_2_bench_target

- `benchmarks/fixtures/branch_merge_d50.gqt` #1
- `benchmarks/fixtures/branch_merge_d50_history64.gqt` #1
- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1
- `benchmarks/workloads/branch_merge_d50_cold.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #2

GQ 2

```gq
query node_2_bench_target() {
    match { $n: BenchN002 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_2_bench_target() {
    match { $node: BenchN002 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

### node_3_bench_target

- `benchmarks/fixtures/branch_merge_d50.gqt` #1
- `benchmarks/fixtures/branch_merge_d50_history64.gqt` #1
- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1
- `benchmarks/workloads/branch_merge_d50_cold.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #1
- `benchmarks/workloads/branch_merge_d50_warm.gqt` #2

GQ 2

```gq
query node_3_bench_target() {
    match { $n: BenchN003 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_3_bench_target() {
    match { $node: BenchN003 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

### series_for_scenario

- `crates/omnigraph-gqt/cases/bench_results_graph_queries.gqt` #1

GQ 2

```gq
query series_for_scenario($scenario: String) {
    match {
        $s: Scenario { name: $scenario }
        $r ran $s
        $r measures $p
        $r built $c
    }
    return {
        $s.name as scenario
        $p.point_name as point
        $c.sha as commit
        $r.invoked_at_unix_ms as invoked_at_unix_ms
        $r.min_us as min_us
        $r.p50_us as p50_us
        $r.max_us as max_us
        $r.observed_repetitions as repetitions
        $r.claim_eligible as claim_eligible
    }
    order { invoked_at_unix_ms asc }
}
```

GQ 3

```gq
query series_for_scenario($name: String) {
    match {
        $s: Scenario,
        $r ran $s,
        $r measures $p,
        $r built $c,
        $s.name = $name,
    }
    return {
        $s.name as $scenario,
        $p.point_name as $point,
        $c.sha as $commit,
        $r.invoked_at_unix_ms as $invoked_at_unix_ms,
        $r.min_us as $min_us,
        $r.p50_us as $p50_us,
        $r.max_us as $max_us,
        $r.observed_repetitions as $repetitions,
        $r.claim_eligible as $claim_eligible
    }
    order { $invoked_at_unix_ms }
}
```

### overwrite_has_no_row_cap

- `crates/omnigraph-gqt/cases/load_csv_statement_keeps_input_admission_in_overwrite.gqt` #1

GQ 2

```gq
query overwrite_has_no_row_cap() { match { $n: Text } return { count($n) as n } }
```

GQ 3

```gq
query overwrite_has_no_row_cap() { match { $t: Text } return { count($t) as $n } }
```

### per_batch_bound_admits_the_whole_input

- `crates/omnigraph-gqt/cases/load_csv_statement_keeps_input_admission_in_overwrite.gqt` #1

GQ 2

```gq
query per_batch_bound_admits_the_whole_input() { match { $n: Counter } return { count($n) as n } }
```

GQ 3

```gq
query per_batch_bound_admits_the_whole_input() { match { $c: Counter } return { count($c) as $n } }
```

### node_0_bench_target_head_unchanged

- `benchmarks/workloads/branch_merge_d50_as_commit.gqt` #1

GQ 2

```gq
query node_0_bench_target_head_unchanged() {
    match { $n: BenchN000 }
    return { $n.cohort as cohort, count($n.name) as n, count($n.payload) as payloads, min($n.val) as lo, max($n.val) as hi }
}
```

GQ 3

```gq
query node_0_bench_target_head_unchanged() {
    match { $node: BenchN000 }
    return { $node.cohort as $cohort, count($node.name) as $n, count($node.payload) as $payloads, min($node.val) as $lo, max($node.val) as $hi }
}
```

## T7

Give an empty list an element type through a parameter.

### empty_list_literal

- `crates/omnigraph-gqt/cases/projection_returns_a_bare_node_and_typed_literals.gqt` #1

GQ 2

```gq
query empty_list_literal() {
    match { $p: Person { name: "alice" } }
    return { [] as empty }
}
```

GQ 3

```gq
query typed_empty_list($empty: [String]) {
    match { $p: Person, $p.name = "alice" }
    return { $empty }
}
```

## T75

Check the ranking arms, weights and score scale. Repeating an arm is disallowed.

### fused_types

- `crates/omnigraph-gqt/cases/issue_659_rrf_typed_edge_identity.gqt` #1

GQ 2

```gq
query fused_types() {
    match {
        $p: Person
        $p $e:(likes | knows) $q
    }
    return { $e.@type as edge_type, $e.@id as edge_id }
    order { rrf(bm25($p.text, "needle"), bm25($p.text, "needle")) }
    limit 2
}
```

GQ 3

```gq
query fused_types() {
    match {
      let $all = { match { $p: Person } return { $p } },
      from rrf(bm25($all, $p.text, "needle"), bm25($all, $p.text, "hay"), rank_constant: 60) as $score,
      $p: Person,
      $p $e:(likes | knows) $q,
    }
    return { $e.@type as $edge_type, $e.@id as $edge_id }
    order { $score desc }
    limit 2
}
```

### fused_type_page

- `crates/omnigraph-gqt/cases/issue_659_rrf_typed_edge_identity.gqt` #1

GQ 2

```gq
query fused_type_page() {
    match {
        $p: Person
        $p $e:(likes | knows) $q
    }
    return { $e.@type as edge_type, $e.@id as edge_id }
    order { rrf(bm25($p.text, "needle"), bm25($p.text, "needle")) }
    limit 1
}
```

GQ 3

```gq
query fused_type_page() {
    match {
      let $all = { match { $p: Person } return { $p } },
      from rrf(bm25($all, $p.text, "needle"), bm25($all, $p.text, "hay"), rank_constant: 60) as $score,
      $p: Person,
      $p $e:(likes | knows) $q,
    }
    return { $e.@type as $edge_type, $e.@id as $edge_id }
    order { $score desc }
    limit 1
}
```

### fused_wildcard_type_page

- `crates/omnigraph-gqt/cases/issue_659_rrf_typed_edge_identity.gqt` #1

GQ 2

```gq
query fused_wildcard_type_page() {
    match {
        $p: Person
        $q: Person
        $p $e:* $q
    }
    return { $e.@type as edge_type, $e.@id as edge_id }
    order { rrf(bm25($p.text, "needle"), bm25($p.text, "needle")) }
    limit 1
}
```

GQ 3

```gq
query fused_wildcard_type_page() {
    match {
      let $all = { match { $p: Person } return { $p } },
      from rrf(bm25($all, $p.text, "needle"), bm25($all, $p.text, "hay"), rank_constant: 60) as $score,
      $p: Person,
      $q: Person,
      $p $e:* $q,
    }
    return { $e.@type as $edge_type, $e.@id as $edge_id }
    order { $score desc }
    limit 1
}
```

### secondary_key_orders_fanout_rows

- `crates/omnigraph-gqt/cases/issue_787_rrf_order_keys_after_fused_score.gqt` #1

GQ 2

```gq
query secondary_key_orders_fanout_rows() {
    match {
        $d: Doc
        $d cites $c
    }
    return { $c.slug }
    order { rrf(bm25($d.text, "needle"), bm25($d.text, "needle")), $c.slug desc }
    limit 1
}
```

GQ 3

```gq
query secondary_key_orders_fanout_rows() {
    match {
      let $all = { match { $d: Doc } return { $d } },
      from rrf(bm25($all, $d.text, "needle"), bm25($all, $d.text, "alpha"), rank_constant: 60) as $score,
      $d: Doc,
      $d cites $c,
    }
    return { $c.slug }
    order { $score desc, $c.slug desc }
    limit 1
}
```

### fused

- `crates/omnigraph-gqt/cases/rrf_cross_join_batch_order_preserves_rank.gqt` #1

GQ 2

```gq
query fused($t: String) {
    match {
        $d: Doc
        $p: Probe
        $d.n = $p.n
    }
    return { $d.slug }
    order { rrf(bm25($d.text, $t), bm25($d.text, $t)) }
    limit 1
}
```

GQ 3

```gq
query fused($t: String) {
    match {
      let $all = { match { $d: Doc } return { $d } },
      from rrf(bm25($all, $d.text, $t), bm25($all, $d.text, "needle needle"), rank_constant: 60) as $score,
      $d: Doc,
      $p: Probe,
      $d.n = $p.n,
    }
    return { $d.slug }
    order { $score desc }
    limit 1
}
```

### typed_rrf_option

- `crates/omnigraph-gqt/cases/typed_search_options.gqt` #1

GQ 2

```gq
set engine = v2;
query typed_rrf_option($k: U32) {
    match { $d: Doc }
    return { $d.key }
    order { rrf(bm25($d.text, "needle"), bm25($d.text, "needle"), $k) }
    limit 1
}
```

GQ 3

```gq
query typed_rrf_option($k: U32) {
    match { let $all = { match { $d: Doc } return { $d } }, from rrf(bm25($all, $d.text, "needle"), bm25($all, $d.text, "needle needle"), rank_constant: $k) as $score }
    return { $d.key }
    order { $score desc }
    limit 1
}
```

### narrow_fused_limit

- `crates/omnigraph-gqt/cases/v2/rrf_narrow_limit_memory.gqt` #1 → `crates/omnigraph-gqt/cases/rrf_narrow_limit_memory.gqt`

GQ 2

```gq
set engine = v2;
set query_memory_bytes = 4194304;
query narrow_fused_limit() {
  match { $d: Doc }
  return { 1 as one }
  order { rrf(bm25($d.text, "needle"), bm25($d.text, "needle")) }
  limit 1
}
```

GQ 3

```gq
set query_memory_bytes = 4194304;
query narrow_fused_limit() {
  match { let $all = { match { $d: Doc } return { $d } }, from rrf(bm25($all, $d.text, "needle"), bm25($all, $d.text, "needle needle"), rank_constant: 60) as $score }
  return { 1 as $one }
  order { $score desc }
  limit 1
}
```

### fused_v2

- `crates/omnigraph-gqt/cases/v2/rrf_tied_rows_under_limit.gqt` #1 → `crates/omnigraph-gqt/cases/rrf_tied_rows_under_limit.gqt`

GQ 2

```gq
set engine = v2;
query fused_v2($t: String) {
    match {
        $d: Doc
        $p: Probe
        $d.n = $p.n
    }
    return { $p.slug }
    order { rrf(bm25($d.text, $t), bm25($d.text, $t)) }
    limit 5
}
```

GQ 3

```gq
query fused_v2($t: String) {
    match {
      let $all = { match { $d: Doc } return { $d } },
      from rrf(bm25($all, $d.text, $t), bm25($all, $d.text, "hay"), rank_constant: 60) as $score,
      $d: Doc,
      $p: Probe,
      $d.n = $p.n,
    }
    return { $p.slug }
    order { $score desc }
    limit 5
}
```

### fused_explicit_id

- `crates/omnigraph-gqt/cases/v2/rrf_tied_rows_under_limit.gqt` #1 → `crates/omnigraph-gqt/cases/rrf_tied_rows_under_limit.gqt`

GQ 2

```gq
set engine = v2;
query fused_explicit_id($t: String) {
    match {
        $d: Doc
        $p: Probe
        $d.n = $p.n
    }
    return { $p.slug }
    order { rrf(bm25($d.text, $t), bm25($d.text, $t)), $p.@id }
    limit 1
}
```

GQ 3

```gq
query fused_explicit_id($t: String) {
    match {
      let $all = { match { $d: Doc } return { $d } },
      from rrf(bm25($all, $d.text, $t), bm25($all, $d.text, "hay"), rank_constant: 60) as $score,
      $d: Doc,
      $p: Probe,
      $d.n = $p.n,
    }
    return { $p.slug }
    order { $score desc, $p.@id }
    limit 1
}
```

### fused_covered_return

- `crates/omnigraph-gqt/cases/v2/rrf_tied_rows_under_limit.gqt` #1 → `crates/omnigraph-gqt/cases/rrf_tied_rows_under_limit.gqt`

GQ 2

```gq
set engine = v2;
query fused_covered_return($t: String) {
    match {
        $d: Doc
        $p: Probe
        $d.n = $p.n
    }
    return { $p.slug }
    order { rrf(bm25($d.text, $t), bm25($d.text, $t)), $p.slug }
    limit 1
}
```

GQ 3

```gq
query fused_covered_return($t: String) {
    match {
      let $all = { match { $d: Doc } return { $d } },
      from rrf(bm25($all, $d.text, $t), bm25($all, $d.text, "hay"), rank_constant: 60) as $score,
      $d: Doc,
      $p: Probe,
      $d.n = $p.n,
    }
    return { $p.slug }
    order { $score desc, $p.slug }
    limit 1
}
```

## T91

Check what each statement must see, which rows it changes and whether it must publish atomically.

### carry_after_refusal

- `crates/omnigraph-gqt/gq-2/write_max_bytes_update_same_row.gqt` #1 → `crates/omnigraph-gqt/cases/write_max_bytes_update_same_row.gqt`

GQ 2

```gq
set write_max_bytes = 2114;
query carry_after_refusal() {
    update Doc set { note: "probe" } where slug = "twice"
    update Doc set { note: "none" } where slug = "never"
}
```

GQ 3

```gq
set write_max_bytes = 2114;
query carry_after_refusal() {
    match { $d: Doc, $d.slug = "twice" }
    update $d set { note: "probe" }
    match { false }
    insert Doc { slug: "never", note: "none" }
}
```

### assign_then_update_twice

- `crates/omnigraph-gqt/gq-2/write_max_bytes_update_same_row.gqt` #1 → `crates/omnigraph-gqt/cases/write_max_bytes_update_same_row.gqt`

GQ 2

```gq
set write_max_bytes = 4230;
query assign_then_update_twice($payload: Blob) {
    update Doc set { content: $payload } where slug = "twice"
    update Doc set { note: "u" } where slug = "twice"
    update Doc set { note: "v" } where slug = "twice"
}
```

GQ 3

```gq
set write_max_bytes = 4230;
query assign_then_update_twice($payload: Blob) {
    match { $x: Doc, $x.slug = "twice" }
    update $x set { content: $payload }
    update $x set { note: "u" }
    update $x set { note: "v" }
}
```

### insert_then_assign_second

- `crates/omnigraph-gqt/cases/blob_update_carries_unassigned_blobs.gqt` #1

GQ 2

```gq
query insert_then_assign_second($first: Blob?, $second: Blob?) {
    insert Doc { slug: "c", first: $first, title: "gamma", rank: 3 }
    update Doc set { second: $second } where slug = "c"
}
```

GQ 3

```gq
query insert_then_assign_second($first: Blob?, $second: Blob?) {
    insert Doc { slug: "c", first: $first, title: "gamma", rank: 3 }
    upsert Doc { slug: "c", second: $second }
}
```

### mixed_write

- `crates/omnigraph-gqt/cases/detached_abandoned_mixed_write_stays_invisible.gqt` #1

GQ 2

```gq
query mixed_write() { update Person set { age: 31 } where name = "alice" update Person set { age: 41 } where name = "bob" insert Person { name: "carol", age: 20 } }
```

GQ 3

```gq
query mixed_write() {
    match { $x: Person, $x.name in ["alice", "bob"] }
    update $x set { age: if($x.name = "alice", 31, 41) }
    insert Person { name: "carol", age: 20 }
}
```

### source_changes

- `crates/omnigraph-gqt/cases/detached_merge_publish_outcome_in_doubt.gqt` #1
- `crates/omnigraph-gqt/cases/detached_rewriting_merge_fails_between_phases.gqt` #1

GQ 2

```gq
query source_changes() {
    insert Person { name: "carol", age: 50 }
    update Person set { age: 31 } where name = "alice"
}
```

GQ 3

```gq
query source_changes() {
    match { $a: Person, $a.name = "alice" }
    update $a set { age: 31 }
    insert Person { name: "carol", age: 50 }
}
```

### delete_after_disjoint_negated_statements

- `crates/omnigraph-gqt/cases/issue_1277_composed_and_wide_predicates_keep_null_rows_out.gqt` #1

GQ 2

```gq
query delete_after_disjoint_negated_statements() {
    delete Item where not (s in ["y"])
    delete Item where not (s in ["x"])
    delete Item where t = "k"
}
```

GQ 3

```gq
query delete_disjoint_negated_disjuncts() {
    match { $x: Item, not ($x.s in ["y"]) or not ($x.s in ["x"]) or $x.t = "k" }
    delete $x
}
```

### retitle_apart_doc_in_two_statements

- `crates/omnigraph-gqt/cases/issue_1303_update_admission_ignores_fragment_neighbours.gqt` #1

GQ 2

```gq
set write_max_bytes = 2048;
query retitle_apart_doc_in_two_statements() {
    update ApartDocTwice set { title: "twice" } where slug = "row000"
    update ApartDocTwice set { title: "twice" } where slug = "nobody"
}
```

GQ 3

```gq
set write_max_bytes = 2048;
query retitle_apart_doc_in_two_statements() {
    match { $x: ApartDocTwice, $x.slug = "row000" }
    update $x set { title: "twice" }
    match { false }
    replace ApartDocTwice { slug: "never", title: "never" }
}
```

### retitle_shared_doc_in_two_statements

- `crates/omnigraph-gqt/cases/issue_1303_update_admission_ignores_fragment_neighbours.gqt` #1

GQ 2

```gq
set write_max_bytes = 2048;
query retitle_shared_doc_in_two_statements() {
    update SharedDocTwice set { title: "twice" } where slug = "row000"
    update SharedDocTwice set { title: "twice" } where slug = "nobody"
}
```

GQ 3

```gq
set write_max_bytes = 2048;
query retitle_shared_doc_in_two_statements() {
    match { $x: SharedDocTwice, $x.slug = "row000" }
    update $x set { title: "twice" }
    match { false }
    replace SharedDocTwice { slug: "never", title: "never" }
}
```

### three_updates_same_keyed_row

- `crates/omnigraph-gqt/cases/issue_925_multi_update_reads_latest_pending_version.gqt` #1

GQ 2

```gq
query three_updates_same_keyed_row() {
    update Person set { score: 1.0 } where email = "a@x"
    update Person set { score: 2.0 } where email = "a@x"
    update Person set { score: 3.0 } where email = "a@x"
}
```

GQ 3

```gq
query three_updates_same_keyed_row() {
    match { $p: Person, $p.email = "a@x" }
    update $p set { score: 1.0 }
    update $p set { score: 2.0 }
    update $p set { score: 3.0 }
}
```

### insert_then_two_updates

- `crates/omnigraph-gqt/cases/issue_925_multi_update_reads_latest_pending_version.gqt` #1

GQ 2

```gq
query insert_then_two_updates() {
    insert Person { email: "b@x", handle: "bob", age: 15 }
    update Person set { score: 1.5 } where email = "b@x"
    update Person set { score: 2.5 } where email = "b@x"
}
```

GQ 3

```gq
query insert_then_two_updates() {
    insert Person { email: "b@x", handle: "bob", age: 15 }
    upsert Person { email: "b@x", score: 1.5 }
    upsert Person { email: "b@x", score: 2.5 }
}
```

### stale_pending_version_must_not_match_later_where

- `crates/omnigraph-gqt/cases/issue_925_multi_update_reads_latest_pending_version.gqt` #1

GQ 2

```gq
query stale_pending_version_must_not_match_later_where() {
    update Person set { age: 35 } where email = "a@x"
    update Person set { age: 20 } where email = "a@x"
    update Person set { flag: true } where age > 30
}
```

GQ 3

```gq
query age_twice() {
    match { $p: Person, $p.email = "a@x" }
    update $p set { age: 35 }
    update $p set { age: 20 }
}
```

### partial_batch_eviction_preserves_untouched_sibling

- `crates/omnigraph-gqt/cases/issue_925_multi_update_reads_latest_pending_version.gqt` #1

GQ 2

```gq
query partial_batch_eviction_preserves_untouched_sibling() {
    update Person set { score: 10.0 } where age <= 20
    update Person set { score: 11.0 } where email = "a@x"
    update Person set { flag: false } where score >= 10.0
}
```

GQ 3

```gq
query partial_batch_eviction_preserves_untouched_sibling() {
    match { $p: Person, $a: Person, $p.age <= 20 and $a.email = "a@x" }
    update $p set { score: 10.0 }
    update $a set { score: 11.0 }
    update $p set { flag: false }
}
```

### unkeyed_four_updates_count_accurately

- `crates/omnigraph-gqt/cases/issue_925_multi_update_reads_latest_pending_version.gqt` #1

GQ 2

```gq
query unkeyed_four_updates_count_accurately() {
    update Note set { step: 1 } where label = "n1"
    update Note set { step: 2 } where label = "n1"
    update Note set { step: 3 } where label = "n1"
    update Note set { step: 4 } where label = "n1"
}
```

GQ 3

```gq
query unkeyed_four_updates_count_accurately() {
    match { $n: Note, $n.label = "n1" }
    update $n set { step: 1 }
    update $n set { step: 2 }
    update $n set { step: 3 }
    update $n set { step: 4 }
}
```

### change_covered_rows

- `crates/omnigraph-gqt/cases/list_membership_over_indexed_columns_across_writes_and_restart.gqt` #1

GQ 2

```gq
query change_covered_rows() {
    update Item set { code: 10, day: date("2024-10-10"), word: "outside" } where slug = "a"
    update Item set { code: 7, day: date("2024-07-07"), word: "theta" } where slug = "b"
}
```

GQ 3

```gq
query change_covered_rows($outside: I32, $inside: I32) {
    match { $x: Item, $x.slug in ["a", "b"] }
    update $x set {
        code: if($x.slug = "a", $outside, $inside),
        day: if($x.slug = "a", date("2024-10-10"), date("2024-07-07")),
        word: if($x.slug = "a", "outside", "theta")
    }
}
```

### delete_three_overlapping

- `crates/omnigraph-gqt/cases/overlapping_delete_predicates_count_the_union.gqt` #1

GQ 2

```gq
query delete_three_overlapping($threshold: I32) {
    delete Person where team = "red"
    delete Person where age > $threshold
    delete Person where name = "Alice"
}
```

GQ 3

```gq
query delete_overlapping($threshold: I32) {
    match { $x: Person, $x.team = "red" or $x.age > $threshold or $x.name = "Alice" }
    delete $x
}
```

### chained_updates

- `crates/omnigraph-gqt/cases/reserved_word_property_in_mutation_predicate.gqt` #1

GQ 2

```gq
query chained_updates() {
    update Span set { exists: 5 } where trim = 3
    update Span set { trim: 7 } where exists = 5
    update Span set { interval: 8 } where trim = 7
    update Span set { exists: 6 } where interval = 8
}
```

GQ 3

```gq
query chained_updates() {
    match { $x: Span, $x.trim = 3 and $x.exists = 3 and $x.interval = 3 }
    update $x set { exists: 5 }
    update $x set { trim: 7 }
    update $x set { interval: 8 }
    update $x set { exists: 6 }
}
```

### rewrite_scores

- `crates/omnigraph-gqt/cases/update_column_patch_matches_whole_row_update.gqt` #1

GQ 2

```gq
query rewrite_scores() {
    update Doc set { score: 5 } where age >= 2
    update Doc set { score: 0 } where slug = "nobody"
}
```

GQ 3

```gq
query rewrite_scores() {
    match { $x: Doc, $x.age >= 2 }
    update $x set { score: 5 }
    match { false }
    replace Doc { slug: "never", age: 0 }
}
```

### rewrite_again

- `crates/omnigraph-gqt/cases/update_column_patch_matches_whole_row_update.gqt` #1

GQ 2

```gq
query rewrite_again() {
    update Doc set { score: 7 } where age < 4
    update Doc set { score: 0 } where slug = "nobody"
}
```

GQ 3

```gq
query rewrite_again() {
    match { $x: Doc, $x.age < 4 }
    update $x set { score: 7 }
    match { false }
    replace Doc { slug: "never", age: 0 }
}
```

### rewrite_on_feature

- `crates/omnigraph-gqt/cases/update_column_patch_matches_whole_row_update.gqt` #1

GQ 2

```gq
query rewrite_on_feature() {
    update Doc set { score: 9 } where age = 5
    update Doc set { score: 0 } where slug = "nobody"
}
```

GQ 3

```gq
query rewrite_on_feature() {
    match { $x: Doc, $x.age = 5 }
    update $x set { score: 9 }
    match { false }
    replace Doc { slug: "never", age: 0 }
}
```

### rewrite_on_rows

- `crates/omnigraph-gqt/cases/update_column_patch_matches_whole_row_update.gqt` #1

GQ 2

```gq
query rewrite_on_rows() {
    update Doc set { score: 8 } where age = 0
    update Doc set { score: 0 } where slug = "nobody"
}
```

GQ 3

```gq
query rewrite_on_rows() {
    match { $x: Doc, $x.age = 0 }
    update $x set { score: 8 }
    match { false }
    replace Doc { slug: "never", age: 0 }
}
```

### update_every_row_three_times

- `crates/omnigraph-gqt/cases/update_scan_holds_pending_and_matched_rows.gqt` #1

GQ 2

```gq
query update_every_row_three_times() {
    update Item set { n: 1 } where n >= 0
    update Item set { n: 2 } where n >= 0
    update Item set { n: 3 } where n >= 0
}
```

GQ 3

```gq
query update_every_row_three_times() {
    match { $i: Item, $i.n >= 0 }
    update $i set { n: 1 }
    update $i set { n: 2 }
    update $i set { n: 3 }
}
```

### insert_then_update_twice

- `crates/omnigraph-gqt/cases/write_max_bytes_insert_then_update_same_row.gqt` #1

GQ 2

```gq
set write_max_bytes = 4230;
query insert_then_update_twice($payload: Blob) {
    insert Doc { slug: "twice", content: $payload, note: "n" }
    update Doc set { note: "u" } where slug = "twice"
    update Doc set { note: "v" } where slug = "twice"
}
```

GQ 3

```gq
set write_max_bytes = 4230;
query insert_then_update_twice($payload: Blob) {
    insert Doc { slug: "twice", content: $payload, note: "n" }
    upsert Doc { slug: "twice", note: "u" }
    upsert Doc { slug: "twice", note: "v" }
}
```

### carry_exact

- `crates/omnigraph-gqt/cases/write_max_bytes_superseded_upsert_payload.gqt` #1
- `crates/omnigraph-gqt/cases/write_max_bytes_update_after_duplicate_upserts.gqt` #1

GQ 2

```gq
set write_max_bytes = 15999;
query carry_exact() {
    update Doc set { note: "carried" } where slug = "same"
    update Doc set { note: "none" } where slug = "nobody"
}
```

GQ 3

```gq
set write_max_bytes = 15999;
query carry_exact() {
    match { $d: Doc, $d.slug = "same" }
    update $d set { note: "carried" }
    match { false }
    insert Doc { slug: "never", note: "none" }
}
```

### upsert_then_assign

- `crates/omnigraph-gqt/cases/write_max_bytes_update_after_duplicate_upserts.gqt` #1

GQ 2

```gq
set write_max_bytes = 30000;
query upsert_then_assign($payload: Blob) {
    upsert Doc { slug: "same", note: "first" }
    upsert Doc { slug: "same", note: "second" }
    update Doc set { content: $payload } where slug = "same"
}
```

GQ 3

```gq
set write_max_bytes = 30000;
query upsert_then_assign($payload: Blob) {
    replace Doc { slug: "same", note: "first" }
    replace Doc { slug: "same", note: "second" }
    upsert Doc { slug: "same", content: $payload }
}
```

### retitle_exact

- `crates/omnigraph-gqt/cases/write_max_bytes_update_carried_blob.gqt` #1

GQ 2

```gq
set write_max_bytes = 2048;
query retitle_exact() {
    update Doc set { title: "new" } where slug = "big"
    update Doc set { title: "none" } where slug = "nobody"
}
```

GQ 3

```gq
set write_max_bytes = 2048;
query retitle_exact() {
    match { $x: Doc, $x.slug = "big" }
    update $x set { title: "new" }
    match { false }
    replace Doc { slug: "never", title: "never" }
}
```
