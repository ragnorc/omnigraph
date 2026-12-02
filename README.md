# Read-path profile and before/after (branch `perf/read-path-contention`)

Harness: in-process `Session::query` loop (`ogh.rs`, same shape as the relate-vs-omnigraph harness), release build,
100k Person nodes / 999,820 Knows edges (`gen.py`, seed 42), indexed (`schema_idx.pg`, `index build`), local disk,
2,000 fixed random keys. Machine: gVisor sandbox, 32 vCPU reported. Raw lines are in `raw_*.txt`.
RustFS/S3 was not measured: this box has no `OMNIGRAPH_S3_TEST_BUCKET`/`AWS_*` environment, no RustFS or MinIO binary and nothing listening on :9000. Everything here is local filesystem.

## 1. Where one point lookup goes (single reader, release, average per query)

Stage timers wrapped around the six stages of `Session::query` (temporary instrumentation, not in the PR):

| stage | single reader | 8 readers (before) | 8 readers (after) |
|---|---|---|---|
| capture_read_view (schema permit, freshness probe, catalog) | 200 us (probe alone 120 us = 2 HEADs) | 199 us | 192 us |
| compile (parse, typecheck, lower) | 2 us (cache hit: a compiled-query cache already exists) | 2 us | 2 us |
| gather planning inputs (stats, index facts, column bytes) | 82 us -> 50 us | 1664 us | 75 us |
| plan + accept (builds a Lance scan plan to inspect index access) | 408 us -> 370 us | 1863 us | 544 us |
| bind | 1 us | 1 us | 1 us |
| execute (DataFusion/Lance scan, index lookup, result) | 1343 us -> 1216 us | 2940 us | 1604 us |

CPU profile of the single reader (pprof, `flamegraphs/point_t1_*.svg`): user CPU is about 1.9 ms per query. Leaf time: 23 % raw
syscalls (gVisor), 12 % malloc + 4 % free, 8 % `open`. Lance opens the BTREE index and data files and builds an `IndexStore`
and `ScanScheduler` for every scan; the engine builds the Lance scan plan twice (once in `index_split` during planning, once
to execute). `NodeRead`-level schema copies (`Fields` collect, `to_arrow_schema`) add a few percent.

Findings against the report's hypotheses:
- Plan compilation per call: **false for compile** (2 us, cached), **true for planning** (about 20 % of the floor, rebuilt per call because the
  plan depends on parameter values).
- I/O-bound freshness check: the probe is 2 HEADs, about 120 us (7 %) of the floor. It is **not** what stops scaling: it costs the same at 1 and 8 readers.
- The 4-reader ceiling is a **lock convoy in `TableHandleCache`**: it held a `tokio::sync::Mutex`, taken several times per query
  (every `open_lance_dataset`), with only synchronous critical sections. Under contention each acquisition hands the permit through the
  scheduler, so pure-CPU stages (gather, plan) stretched 20-30x at 8 readers while CPU use stayed near 3.2 cores of 8.
  Worker count made no difference (`TOKIO_WORKER_THREADS` 2..32).

## 2. Before / after (same harness, 3 fresh processes per cell)

### Single-reader latency (µs, 100k nodes / 1.0M edges, indexed; median of 3 process p50s, range in brackets)

| query | p50 before | p50 after | p95 before | p95 after | p99 before | p99 after |
|---|---|---|---|---|---|---|
| point lookup by key | 1666 (1467–1710) | 1761 (1734–1968) | 2210 (2201–2367) | 2711 (2205–2791) | 2763 (2535–2964) | 3191 (2513–3319) |
| 1-hop (distinct count) | 4068 (3774–4340) | 4424 (4121–5581) | 4913 (4854–5577) | 6034 (5821–7879) | 5482 (5289–6190) | 7120 (6804–9049) |
| 2-hop (distinct count) | 7718 (7647–7885) | 8462 (8255–9055) | 9271 (9068–9294) | 10579 (10196–11017) | 10194 (10007–11523) | 11761 (11140–12058) |

### Reader concurrency, point lookup by key: throughput q/s and p50 / p99 latency µs (median of 3 processes)

| threads | q/s before | q/s after | speed-up | p50 before | p50 after | p99 before | p99 after |
|---|---|---|---|---|---|---|---|
| 1 | 584 | 570 | 0.98x | 1676 | 1705 | 2817 | 2960 |
| 2 | 944 | 1028 | 1.09x | 2060 | 1894 | 3115 | 2929 |
| 4 | 1476 | 1749 | 1.18x | 2617 | 2221 | 4428 | 3388 |
| 8 | 1161 | 3091 | 2.66x | 6748 | 2511 | 9865 | 3854 |
| 16 | 1160 | 3874 | 3.34x | 13265 | 3832 | 21655 | 6363 |

### Reader concurrency, 2-hop: throughput q/s and p50 / p99 latency µs (median of 3 processes)

| threads | q/s before | q/s after | speed-up | p50 before | p50 after | p99 before | p99 after |
|---|---|---|---|---|---|---|---|
| 1 | 118 | 95 | 0.81x | 8385 | 10417 | 10695 | 13993 |
| 2 | 223 | 196 | 0.88x | 8716 | 9230 | 11526 | 14339 |
| 4 | 435 | 408 | 0.94x | 8914 | 9506 | 12576 | 13412 |
| 8 | 661 | 586 | 0.89x | 11548 | 13307 | 21369 | 20634 |
| 16 | 712 | 704 | 0.99x | 20930 | 22021 | 41235 | 37738 |


### Single reader, interleaved A/B (6 alternating runs each; median p50 / p95 / p99 in us; range in brackets)

Single-reader latency does not move beyond run-to-run noise: the fixed floor is unchanged by this PR.

```
point before 2032 2719 3162
point after 1603 1945 2229
point before 1627 2194 2549
point after 1638 2002 2312
point before 1698 2299 2646
point after 1724 2430 2888
point before 1396 1774 2049
point after 1734 2233 2557
point before 1797 2389 2891
point after 1547 2136 2567
point before 1535 2082 2478
point after 1606 2440 2863
hop1 before 4228 5280 5785
hop1 after 4965 6191 6771
hop1 before 5409 7362 20507
hop1 after 4673 6086 6961
hop1 before 4059 5017 5810
hop1 after 3864 5191 5986
hop1 before 4349 5499 6056
hop1 after 4405 5670 6232
hop1 before 4056 5134 6171
hop1 after 4042 5082 6263
hop1 before 4990 6541 7265
hop1 after 4126 5235 6041
hop2 before 8105 9435 10338
hop2 after 7933 9157 9937
hop2 before 8295 10426 11606
hop2 after 8744 10271 11631
hop2 before 8529 10391 11270
hop2 after 8044 9691 11536
hop2 before 9741 13583 15410
hop2 after 8455 10145 11121
hop2 before 9220 13167 15975
hop2 after 8728 11247 12701
hop2 before 10343 13069 14371
hop2 after 9429 11534 12628
```

## Flamegraphs

- Point lookup, 1 reader: `flamegraphs/point_t1_before.svg`, `flamegraphs/point_t1_after.svg`
- Point lookup, 8 readers: `flamegraphs/point_t8_before.svg`, `flamegraphs/point_t8_after.svg`
- 1-hop, 1 reader: `flamegraphs/hop1_t1_before.svg`, `flamegraphs/hop1_t1_after.svg`

pprof samples CPU time only, so the convoy (a wait) shows up as the stage timers above, not as a flame.
