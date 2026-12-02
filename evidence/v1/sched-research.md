# How other systems schedule work and bound capacity, and what Omnigraph should do

Follow-up to #1613 (`cpu_threads` sizes pools; `compute_inflight_max` admits compute operations
with one guard type carrying a weight). Source was read, not docs, except Kubernetes (docs,
marked). Per-system detail with `file:line` permalinks for the upstream libraries is in the two
appendices below (Lance `d66ff69` / 13.0.0, LanceDB `0abc7d4` in appendix A; DataFusion, tokio, tower and
Kubernetes in appendix B). Other systems were also read; their notes are not reproduced, and
what they showed is stated here as generic patterns. This part is the synthesis.

## 1. What the systems do (unit, weight, queue or refuse, fairness, maintenance)

| System | Unit of admission | Weighted? | Queue or refuse | Per-tenant fairness | Maintenance vs serving |
|---|---|---|---|---|---|
| Lance 13.0.0 | `spawn_cpu` thread of one process pool; bytes inside one vector build | build-local only (512 MiB partition budget, oversized job runs alone) | queue (unbounded blocking queue); AIMD sleeps | none | none; Rayon is global and unbounded by it |
| Lance main | same; `with_compute_concurrency` is a task-local width hint | no | no | no | `configure(ComputeConfig)` merged 2026-12-02 (lance#11714); memory admission (#10802, #11159) open |
| LanceDB OSS | nothing | no | nothing | no | pass-through |
| LanceDB Cloud | durable job (`Queued`, `InProgress`) per index build, compaction, cleanup | per fragment event (inferred) | **queue** for maintenance; **429 + client retry** for serving | not visible | separate executors (inferred; server not public) |
| DataFusion | bytes (`MemoryReservation::try_grow`) | bytes | refuse; caller spills | among spillable operators only | embedder's job |
| tokio / tower | permit | `acquire_many` (fair FIFO) | wait with no timeout; `load_shed` refuses; `spawn_blocking` queue unbounded | no | separate runtimes by convention |
| Common designs in other systems (patterns, not named) | compound permits, CPU slots, cost points or transaction starts | priority classes or cost points | serving refuses at once or after a short bound; background work queues, or is shed first | per-key caps or tags | maintenance is a separate class on the same scheduler, or a shared cost budget |
| Kubernetes (docs) | CPU millicores | requests are weights | limits throttle | per container | requests are a floor that idle capacity can borrow |

## 2. Findings that bear on the design

1. **Weight = how much of the resource the work can take, and a permit that can never fit must
   still run.** Weighted forms are tokio `acquire_many`, Lance's partition budget, and
   reservations or transaction counts in other systems. The oversize rule is the same in Lance (an
   oversized job is charged at the cap and runs alone) and in designs that run with fewer workers, down to zero.
   So the weight is clamped to the class capacity and the operation is then held to what it was
   granted.
2. **Serving refuses, background waits, both bounded.** Common designs refuse interactive work
   immediately or after a short bound. Background work queues (LanceDB Cloud jobs and similar
   job queues, batch priority classes, scheduling groups). Unbounded waiting is the failure
   mode (tower `ConcurrencyLimit`, `spawn_blocking`). The counter-case is a build that
   cannot get workers and runs smaller rather than waiting.
3. **Maintenance is separated by a class with its own cap, not by a separate runtime**, in every
   system that has a CPU-sharing problem (workload classes, priority classes, CPU shares, a cost
   multiplier for the cleaner). The cap on the background class is what reserves serving a
   floor, and idle capacity stays borrowable (Kubernetes requests, not limits).
4. **Per-tenant fairness is a per-key cap or a per-key queue** (per user, per
   limit-key, per tag). It is always keyed by an identity the server already has. None of the
   embedded engines (DataFusion, Lance, LanceDB OSS) has it, because tenants are
   the server's concept.
5. **Lance 13.0.0 cannot narrow a build to a number of cores.** Rayon (kmeans, HNSW, RQ) is global;
   FTS and NGram build on the caller's tokio workers; IVF training runs inline on a tokio worker.
   `with_compute_concurrency` (main) is a width hint, not a pool, and does not reach Rayon. So a
   permit's weight cannot be made true by passing a thread count to a vector build: a build can
   take the whole Rayon pool, which under #1613 is `cpu_threads`.
6. **Upstream is moving toward byte admission** (lance#10802 read budget, queue; lance#11159
   `MemoryReserver`, refuse for builds), unmerged. #724 (memory) and #1609 (scratch) are the same
   shape, so weight must be one field of one guard that can grow a second dimension.

## 3. What this says about Omnigraph

The work (docs/dev/workload.md): 10 to 100 reads per write; the reads an agent step waits for are
first; bulk import, sync and maintenance are last; tens of actors, not thousands. LCY-04.3 asks
for: one active maintenance operation per cluster; finite cell-wide bounds on CPU, memory,
scratch and storage traffic; native admission that a direct call cannot bypass; fair across
organizations and clusters; serving capacity preserved; queue time reported apart from compute
time.

- **Admission unit.** A **compute slot, one core of the process budget**, flat for serving (an
  operation is one slot) and weighted for bulk work by the cores it can take. Not bytes now:
  memory (#724) and scratch (#1609) are different dimensions with different owners, and the guard
  gains a field for each when they land; Lance's own byte admission is not in 13.0.0 to reuse.
- **Two classes** by what the work is: *serving* (query, mutation, load, merge: a caller waits on
  it) and *bulk* (optimize and the index builds it runs, export and change baseline). Bulk has its
  own cap, so serving keeps `cap - bulk_cap` slots and can borrow what bulk does not use.
- **Policy.** Serving: refuse at once with 429 (unchanged: E5, nobody to wait, Retry-After).
  Bulk: wait in a FIFO queue for a **bounded time**, then refuse with the same 429 and the same
  "did not start" meaning. Optimize is already asynchronous (a record with `accepted` and
  `running` states and `queued_ms`), so the wait is its queue and shows on its record; an export
  waits before its stream starts. The wait is bounded because an unbounded one is the tower failure
  mode and a caller cannot tell it from a hang.
- **Weight of bulk work** = the cores a step can occupy, clamped to the bulk cap. An optimize that
  rebuilds a vector or FTS index can take the whole Rayon/Lance pool, so it claims the whole bulk
  share and runs alone, as Lance's oversized job does; export is one sequential scan, 1.
- **Per-actor fairness: not in this change.** Research supports a per-key cap, but a server serves
  one cluster (one organization), so organization fairness (LCY-04.3) is cell placement across
  processes, not an in-process queue; within an organization the existing per-actor in-flight cap
  already bounds writes. Extending it to reads needs a measured case of one actor starving
  others; none exists. Deferred with the evidence it would need.
- **Not done here:** memory and scratch dimensions (#724, #1609), cross-process cell budget,
  Lance's `with_compute_concurrency` (needs the pin bump), Rayon narrowing, queue-depth cap
  (a queue is at most one optimize per cluster plus exports, so depth is already bounded by the
  record's one active slot and the export count).


---

# Appendix A: lance notes

# Lance / LanceDB scheduling and admission: source notes (extends cpu-research.md)

Read from source. Does not repeat cpu-research.md (runtime sizing, `LANCE_CPU_THREADS`, `io_parallelism`, "LanceDB has no admission").

Pins and checkouts (read on 2026-12-02):

| Name | What | Where |
|---|---|---|
| 13.0.0 | the Omnigraph pin; tag `v13.0.0` = `7738eaf168cd9de58cce0c2973c79befd063b5a0`; the crates.io copy matched the tag at 4 spot checks | `~/.cargo/registry/src/index.crates.io-1949cf8c6b5b557f/lance-*-13.0.0/` |
| Lance main | `d66ff695f53e2aa6ab696b8db4c82d112ab13f38` (2026-12-01 16:58 -0800), shallow | `/tmp/r/lance-main` |
| LanceDB main | `0abc7d48be451e2965d57efa92491645e91a4810`, shallow; depends on lance `v16.0.0-beta.6` (`Cargo.toml:22`), not 13.0.0 | `/tmp/r/lancedb-main` |

Link prefixes used below (append `path#Lnn`):

- `[M]` = `https://github.com/lancedb/lance/blob/d66ff695f53e2aa6ab696b8db4c82d112ab13f38/` (Lance main)
- `[13]` = `https://github.com/lancedb/lance/blob/v13.0.0/` (13.0.0; `lance-index-13.0.0/src/x` on crates.io is `rust/lance-index/src/x` in the repo)
- `[DB]` = `https://github.com/lancedb/lancedb/blob/0abc7d48be451e2965d57efa92491645e91a4810/`

The repo moved to `lance-format/lance`; `lancedb/lance` URLs redirect. Unless a prefix is shown, a bare `file#Lnn` under section 2 and 3 means the 13.0.0 copy (`[13]rust/<crate>/src/...`).

## 0. Headline findings that change cpu-research.md

1. **The upstream request drafted in cpu-research.md is already merged.** lance#11714 "fix: support programmatic compute and I/O configuration" merged 2026-12-02 00:07Z and is in main at `d66ff69`. It adds `lance_core::utils::tokio::configure(ComputeConfig { cpu_threads, io_core_reservation })` (one-shot, validated, returns `InvalidInput` if already fixed by first use; `[M]rust/lance-core/src/utils/tokio.rs#L64-L69`) and `ObjectStoreParams::io_parallelism` / `ObjectStore::with_io_parallelism` (`[M]rust/lance-io/src/object_store.rs#L562`). `LANCE_IO_THREADS` is now captured at store construction and 0 is rejected. Not in 13.0.0. Do not file the drafted issue.
2. **The AIMD request-rate controller is already in 13.0.0**, not only main: `lance-core-13.0.0/src/utils/aimd.rs`, `lance-io-13.0.0/src/object_store/throttle.rs`.
3. **13.0.0 vector builds already contain a weighted byte-budget admission stage**, but it is per build and its limits are constants (2.1).
4. Main's `OptimizeOptions::num_threads` and `with_compute_concurrency` are per-call width hints, not permit pools (section 1).
5. Main's `configure` makes `LANCE_CPU_THREADS` reservation default `min(cpus/4, 2)` (`tokio.rs` `default_io_core_reservation`); 13.0.0 default reservation is a flat 2 (`lance-core-13.0.0/src/utils/tokio.rs#L62-L75`).

## 1. `with_compute_concurrency` / `limit_compute_concurrency` / `capture_compute_concurrency` on Lance main

Source: `[M]rust/lance-core/src/utils/tokio.rs`.

**State.** `tokio::task_local! static COMPUTE_CONCURRENCY: Option<NonZeroUsize>` (`#L127`). A task-local, not a counter or semaphore. No permit, no wait, no queue.

**Functions.**
- `with_compute_concurrency(limit: NonZeroUsize, fut)` (`#L184-L191`): scopes the task-local while `fut` runs. With an outer scope the value is `min(outer, limit)` (nesting by min; an inner scope can only tighten).
- `limit_compute_concurrency(parallelism)` (`#L162`): `min(parallelism, limit)` if in scope, else unchanged. Pure arithmetic on the caller's own width.
- `get_num_compute_intensive_cpus()` (`#L145`) = `limit_compute_concurrency(get_global_num_compute_intensive_cpus())`. Every call site that sizes a `buffered(n)`, `buffer_unordered(n)` or worker count from it is narrowed automatically.
- `get_global_num_compute_intensive_cpus()` (`#L140`): ignores scopes; sizes the shared runtime (`max_blocking_threads(...)`, `#L261`) and cached defaults.
- `capture_compute_concurrency(fut)` (`#L213`): captures the current limit when called and re-scopes it around `fut`, for `JoinSet::spawn` and raw `tokio::spawn`, which do not inherit task-locals.

**Propagation.** Lance's own `spawn` (`#L340-L351`) and `spawn_cpu` (`#L568`; scope restored inside the blocking closure, `#L636-L641`) carry it. Plain `tokio::spawn`, `spawn_blocking` and Rayon threads do not.

**Documented scope** (`#L196-L202`; `[M]rust/lance-index/src/optimize.rs#L14-L24`): "does not resize shared runtimes or limit Rayon, I/O, or unrelated operations"; "does not impose a process-wide CPU or thread limit".

**Permit pool or width hint? Width hint.** Two operations each scoped to 4 on a 16-thread pool run 8 wide, plus any unscoped work. The only shared bound on CPU work is still the `spawn_cpu` blocking pool (`N` threads, tokio's queue). No weights, no per-operation share.

**Who consults it (main):**
- Public entry: only `Dataset::optimize_indices` when `OptimizeOptions::num_threads` is `Some` (`[M]rust/lance/src/index/lifecycle.rs#L2071-L2078` validation, `#L2141-L2144` scope). Zero is rejected.
- Indirectly via `get_num_compute_intensive_cpus()` / `limit_compute_concurrency()`: vector partition builder (`rust/lance/src/index/vector/builder.rs#L855,#L1949,#L2942`), BTree, bitmap, zoned, FTS (`rust/lance-index/src/scalar/inverted/builder.rs#L3231` merge semaphore; `builder/pipeline.rs#L151,#L180,#L191` use `capture_...`; `#L389` merge workers), NGram (`ngram.rs#L1433,#L1462,#L1768`), FM-index (`fmindex.rs#L1721`), scanner `target_parallelism` default, take/knn/filtered-read nodes.
- **Not used by compaction.** `CompactionOptions::num_threads` on main is only the `buffer_unordered` width (`[M]rust/lance-table-runtime/src/optimize.rs#L136-L139,#L151-L159`). Compaction moved from `lance/src/dataset/optimize.rs` to `lance-table-runtime`.
- **Not used by `create_index`.** No thread option on the create-index builder; a caller must wrap the call itself.

**Not covered (confirmed):** Rayon (global pool; no `ThreadPoolBuilder` outside tests/benches in either version), DataFusion `target_partitions`, I/O width, tokio workers running plain async code.

**What adopting it would need in Omnigraph.**
1. Bump the pin from 13.0.0 to a release containing the lifecycle scope (16.0.0-beta.x). The crate layout changed (`lance-table-runtime`, `lance-index-core`); API churn is unverified.
2. Outside `optimize_indices`, wrap the call: `with_compute_concurrency(NonZeroUsize::new(k).unwrap(), lance_future).await`. It composes by `min`, so a server-level wrapper plus a per-op `num_threads` is safe.
3. Treat it as a width hint. Admission (who starts, how many, weights) stays Omnigraph's job; a weighted `tokio::sync::Semaphore` granting `k` permits, then passing `k` to the scope, is the natural pairing.
4. Bound what it cannot: Rayon (`RAYON_NUM_THREADS`, global, read once), DataFusion partitions, I/O.
5. Replace env-before-first-use with `configure(ComputeConfig)` for pool size.

## 2. Index-build and maintenance parallelism, per kind

Legend. **lance-cpu** = Lance's process-global tokio runtime (1 async worker, `max_blocking_threads = N`; `spawn_cpu` runs a closure on a blocking thread, excess queues). **Rayon** = process-global rayon pool (default all logical cores; ignores `LANCE_CPU_THREADS`). **tokio-caller** = the embedder's runtime. `N = get_num_compute_intensive_cpus()`.

**Rayon in lance-index 13.0.0 (item 4).** `rayon::` / `par_*` appear only in: `vector/kmeans.rs` (14 sites: L470, 528, 540, 566, 607, 629, 685, 720, 1168, 1417; the `ThreadPoolBuilder` at L2722 is in `mod tests`), `vector/hnsw/builder.rs:1773` (`into_par_iter` over nodes in `HNSW::build`), `vector/hnsw/remap.rs:482`, `vector/bq/builder.rs` (13 sites, RabitQ), `scalar/minhash_lsh/mod.rs:87` (`par_sort`), `vector/utils.rs:354` (test). Elsewhere: `lance-13.0.0/src/dataset/mem_wal/hnsw/graph.rs:1210` (`rayon::current_num_threads()`), `lance-linalg-13.0.0/src/distance/hamming.rs:646,728`. **All use the implicit global pool**; nothing builds or installs a custom pool outside tests. In 13.0.0 PQ training is sequential across sub-vectors (`pq/builder.rs` ~L147-L170), each `train_kmeans` parallel inside through kmeans' Rayon loops. Main makes sub-vector training `into_par_iter` (`[M]rust/lance-index/src/vector/pq/builder.rs#L180`), nested in kmeans Rayon loops, and adds `train_on_this_thread` for hierarchical k-means (`kmeans.rs#L715`).

### 2.1 Vector: IVF_PQ, IVF_HNSW_*, IVF_RQ (13.0.0, `rust/lance/src/index/vector/...`)

1. **IVF training (kmeans).** `build_ivf_model` -> `train_ivf_model` -> `do_train_ivf_model` (`ivf.rs#L3170`) calls `train_kmeans` (`ivf.rs#L3208`; fn at `lance-index/src/vector/kmeans.rs#L1941`) **synchronously inside the async fn, with no `spawn_cpu` or `spawn_blocking`**. It holds the polling tokio worker of whichever runtime drives the build, and its loops run on the **global Rayon pool**. `N` is consulted only to pick a chunk count in one loop (`kmeans.rs#L600-L604`). Knobs: `IvfBuildParams { num_partitions, sample_rate, max_iters }`; `train_kmeans` samples `sample_rate * k` rows (`kmeans.rs#L1959-L1969`). No thread knob. Memory: the sample is held in RAM; no spill.
2. **PQ training.** `build_pq_model_in_fragments` calls `ProductQuantizer::build` inline (`pq.rs#L644`): caller's tokio worker + global Rayon. `PQBuildParams { num_sub_vectors, num_bits, max_iters, kmeans_redos, sample_rate }`; samples `sample_rate * 2^num_bits` rows.
3. **Shuffle.** v3 shuffler (`lance-index/src/vector/v3/shuffler.rs`): assignment via `spawn_cpu` (`#L235`), stream width `buffered(N)` (`#L270`), sort via `spawn_cpu` (`#L788`). Output is **on-disk spill** (temp shuffle files). Knobs: `LANCE_LEGACY_SHUFFLER`, `LANCE_SHUFFLE_BATCH_BYTES` (`#L527`), `LANCE_SHUFFLE_MAX_PRELOADED_OFFSETS_BYTES` (`#L496`).
4. **Transform/quantize.** `builder.rs#L2238-L2252`: `num_workers = N`, each batch `spawn_cpu(transform)`. lance-cpu.
5. **Per-partition build.** Fresh build: `build_fresh_partitions_windowed` (`builder.rs#L1326`). Width `N` (`#L1336`); `cpu_permits = Semaphore::new(N)` (`#L1338`) acquired before each `spawn_cpu` (`#L1455-L1465`). **This is a weighted admission stage**: `BoundedPartitionStream` (`bounded_partition_stream.rs#L98-L170` `Budget { max_bytes, max_entries }`; `WeightedJob { weight_bytes }`; `AdmissionPermit::reconcile` shrinks a pre-decode estimate to actual decoded bytes; an oversized job is charged at the cap and runs alone). Limits: `PARTITION_BUILD_BUDGET_BYTES = 512 MiB` (`builder.rs#L141`), `PARTITION_BUILD_ENTRIES_PER_WORKER = 2`, `DEFAULT_PARTITION_WINDOW_BYTES`. It **queues**: a job waits until bytes and entries fit. The limits are **per build instance**, `pub(super)` constants, not configurable, not shared between concurrent builds. Non-fresh builds (optimize with existing indices, `#L1203`) skip it: `.buffered(N)` with `Budgeted::untracked` (`#L1214-L1325`).
   - **HNSW** inside each partition: `into_par_iter` (`hnsw/builder.rs#L1773`) on global Rayon, called from a `spawn_cpu` thread. Up to `N` lance-cpu threads block on Rayon jobs that run on all-core Rayon threads, so effective CPU is Rayon's width, not `N`. `HnswBuildParams { max_level, m, ef_construction, prefetch_distance }`. HNSW queue sizes use `N` (`#L251,#L772,#L1612`).
   - **IVF_RQ** (`bq/builder.rs`): Rayon `par_chunks_mut` / `par_iter_mut`, global pool.
   - **IVF_PQ** partition build: PQ encode on `spawn_cpu`, no Rayon.
6. **Write.** Page encoding uses `spawn_cpu` (`lance-encoding-13.0.0/src/encodings/logical/primitive.rs#L7630`). Upload: `LANCE_UPLOAD_CONCURRENCY` (cpu-research.md).

Other 13.0.0 vector env vars: `LANCE_STREAMING_IVF_PREFETCH_DEPTH`, `_TAKE_RANGE_ROWS`, `_PROGRESS_INTERVAL` (`ivf.rs#L3299-L3301`), `LANCE_USE_HNSW_SPEEDUP_INDEXING` (`lance-index vector/utils.rs#L35`), `LANCE_IVF_PQ_MERGE_PARTITION_WINDOW_SIZE`. No `num_threads` on any vector build param or on the create-index builder.

Main: compute scope reaches `optimize_indices` vector builds (test `fresh_partition_build_respects_compute_concurrency`, `vector/builder.rs#L4234`); Rayon still global; adds `LANCE_IVF_TRAINING_SAMPLE_BLOCK_ROWS`; opt-in RSS observation `LANCE_MEMORY_OBSERVE` (`[M]rust/lance-core/src/memory/mod.rs#L1-L30`: observe only; never admits or refuses).

### 2.2 FTS / inverted

13.0.0, `lance-index/src/scalar/inverted/builder.rs`:
- Workers: `resolve_num_workers` (`#L83-L89`) = `params.num_workers.unwrap_or(LANCE_FTS_NUM_SHARDS).clamp(1, N)`. Default `LANCE_FTS_NUM_SHARDS = (N + IO_CORE_RESERVATION) / 2` (`#L78-L81`, `#L52`). Builder option `InvertedIndexParams::num_workers(n)`.
- Memory: `LANCE_FTS_PARTITION_SIZE` MiB **per worker** (default 2048, `#L59`); `InvertedIndexParams::memory_limit_mb(total)` divides by workers (`#L91-L97`). A worker at its limit **flushes a partition to the index store** (the spill); tail merge is bounded by the same limit (`#L111-L165`). Default worst case is `workers * 2 GiB`, with nothing process-wide.
- CPU: workers are `JoinSet::spawn` **tokio tasks on the caller's runtime** (`#L466-L500`). Tokenization and posting accumulation (`process_batch`, `#L1499`) run inline on tokio workers. Only tail merge and some flush steps use `spawn_cpu` (`#L123,#L129,#L393,#L1242,#L1319`). Also `LANCE_FTS_WRITE_QUEUE_SIZE`, `LANCE_FTS_POSTING_BATCH_ROWS` (`#L65,#L71`), `LANCE_FTS_FORMAT_VERSION`, `LANCE_FTS_SYNC_DF`. Bad env values panic (`.expect`).
- Rayon: none in the build (`posting_builder.rs` hits are `into_parts`, not Rayon).
- So FTS CPU is not bounded by `LANCE_CPU_THREADS`: it is `workers` tokio tasks occupying the embedder's workers. Bound it with `num_workers` / `LANCE_FTS_NUM_SHARDS` and the runtime's worker count.

Main: same `resolve_num_workers` (`[M]rust/lance-index/src/scalar/inverted/builder.rs#L104`). Opt-in pipelined path (`LANCE_FTS_PIPELINED_MERGE=1`, default off; `builder/pipeline.rs#L10-L22,#L275-L296`) with a total memory budget, `LANCE_FTS_PIPELINE_MERGE_WORKERS` (default 1, not CPU-derived), `_RUN_MIB`, `_TARGET_MIB`, `_QUEUE_RUNS`, `_FINAL_TARGET_MIB`. Merge workers shrink to fit the budget and the compute scope (`#L389`); its tasks use `capture_compute_concurrency`. It **refuses** with `InvalidInput` when the budget cannot fit one merger (just after `#L389`). `builder.rs#L2768-L2818`: a byte `Semaphore` plus `copy_slots` (weighted, build-local).

### 2.3 Scalar: BTree, Bitmap, NGram

Training scan for all scalar kinds, `rust/lance/src/index/scalar.rs#L140-L183` (13.0.0): a `Scanner` with `order_by(value asc nulls first)` for BTree, run via `try_into_dfstream(LanceExecutionOptions { use_spilling: true, .. })`. Consequences:
- The sort runs in **DataFusion on the caller's tokio runtime**, `target_partitions` = DataFusion default = `available_parallelism()` (cgroup-aware), *not* `LANCE_CPU_THREADS`.
- **Memory is bounded and spills**: `FairSpillPool` of `150 MiB * target_partitions`, or `LANCE_MEM_POOL_SIZE` (bytes); spill temp dir capped by `LANCE_MAX_TEMP_DIRECTORY_SIZE` (default 100 GB); `LANCE_BYPASS_SPILLING` (any value) disables spilling (`lance-datafusion-13.0.0/src/exec.rs#L310-L386`). The pool is per `SessionContext`, i.e. per scan, not process-wide.
- Scan: per-scan `ScanScheduler`, `LANCE_DEFAULT_IO_BUFFER_SIZE` (`scanner.rs#L550-L563`), `LANCE_DEFAULT_FRAGMENT_READAHEAD`; decode on `spawn_cpu`.

Per kind:
- **BTree**: `train_btree_index` (`btree.rs#L2910-L2964`) is one sequential task over the sorted stream. CPU = DataFusion sort + file-writer encoding (`spawn_cpu`). No parallelism knob. `buffered(N)` appears only on query/merge paths (`#L1740,#L1890,#L2411,#L2633`).
- **Bitmap**: `train_bitmap_index` (`bitmap.rs#L1420`), single stream pass; `buffer_unordered(N)` on lookups only (`#L836,#L873`). Memory grows with cardinality (unverified in detail).
- **NGram** (`ngram.rs`): shard workers `tokio::spawn` (`#L1249`), tokenization `tokio::task::spawn` (`#L1261`) widened by `LANCE_NGRAM_TOKENIZE_PARALLELISM` (default 8), shards `LANCE_NGRAM_NUM_PARTITIONS` (default `max(4N, 128)`, `#L726`), spill at `LANCE_NGRAM_TOKENS_PER_SPILL` (default 1e9 tokens, `#L715`; RAM-hungry; spills to temp files when hit). All plain tokio tasks. Main narrows tokenization and shard count via `limit_compute_concurrency` (`ngram.rs#L1433,#L1462,#L1768`).
- Zonemap, bloom filter, label-list: same training scan; details unverified.

### 2.4 `optimize_indices`

13.0.0: `OptimizeOptions { num_indices_to_merge, index_names, retrain, transaction_properties, progress }`: **no thread or memory option** (`lance-index-13.0.0/src/optimize.rs#L12-L50`). It runs the per-kind builders above (vector merge = the non-windowed `.buffered(N)` path; FTS = workers; scalar = scan + sort). `retrain: true` reruns kmeans (inline + Rayon) for v3 vector indices.
Main: adds `num_threads` (`[M]rust/lance-index/src/optimize.rs#L14-L24`) and `enable_partition_rebalancing`. Tasks run serially in a `for` loop inside the optional scope (`lifecycle.rs#L2120-L2144`).

### 2.5 `compact_files`

13.0.0: `CompactionOptions::num_threads` = `buffer_unordered` width over compaction tasks (`lance-13.0.0/src/dataset/optimize.rs#L246,#L1081-L1086`), default `N`. Each task is `rewrite_files`: a `Scanner` read of the group plus a write (decode and encode on `spawn_cpu`, plus I/O). Other knobs: `batch_size`, `io_buffer_size` (per-task scan I/O budget, `#L252-L258`), `max_rows_per_group`, `max_bytes_per_file`, `defer_index_remap`, `target_rows_per_fragment`. Memory per task is about `io_buffer_size` plus batches, scaling with `num_threads`; no spill, no global cap. Tasks are futures polled on the **caller's task** (one `buffer_unordered`), so only `spawn_cpu` and I/O parts leave it. Unless deferred, index remap afterwards re-touches indices.
Main: same width semantics (`lance-table-runtime/src/optimize.rs#L136-L159`), no compute scope.

### 2.6 `cleanup_old_versions`

I/O only: `try_for_each_concurrent(io_parallelism)` and `buffer_unordered(io_parallelism)` over deletes and manifest reads (`lance-13.0.0/src/dataset/cleanup.rs#L548,#L795,#L869,#L1313`). No CPU stage, no Rayon. Bounded by `io_parallelism` (8 local, 64 cloud, `LANCE_IO_THREADS`); AIMD applies on cloud. Main: `ObjectStoreParams::io_parallelism` sets it per store.

## 3. Admission, queueing and rate limiting

### 3.1 In Lance

| Mechanism | Where (13.0.0 unless marked) | What it does | Weighted | Queue or refuse | Scope |
|---|---|---|---|---|---|
| CPU blocking pool | `lance-core-13.0.0/src/utils/tokio.rs#L78-L87,#L180-L220` | `spawn_cpu` onto `N` blocking threads | no | queue (tokio blocking queue, unbounded) | process |
| AIMD token bucket | `lance-core-13.0.0/src/utils/aimd.rs`; `lance-io-13.0.0/src/object_store/throttle.rs#L368-L395` (`acquire_token` sleeps), `#L456-L500` (`throttled`: classify, back off) | per-category (read, write, delete, list) request *rate*, adapted from 429/503; cloud stores only; `LANCE_AIMD_*` or `lance_aimd_*` storage options. Doc table in 13.0.0 shows initial 2000 / max 5000 (`throttle.rs#L195-L199`); main's `aimd.rs` default max is 10000 | no (1 token per request) | queue (sleep); never refuses | shared per `(store, params)` (`shared_throttle_state`, `#L599-L605`) |
| `ScanScheduler` I/O queue | `lance-io-13.0.0/src/scheduler.rs#L98-L132,#L275-L345` | `io_capacity = io_parallelism` requests in flight and `io_buffer_size` undelivered bytes; priority by row offset | bytes, soft | queue | per scan |
| Vector partition-build budget | `lance-13.0.0/src/index/vector/bounded_partition_stream.rs#L98-L170`; constants `builder.rs#L141` | byte and entry weighted admission; oversized job runs alone | **yes, bytes** | queue | per build, constant limits |
| FTS per-worker memory limit | `inverted/builder.rs#L91-L97` | flush at limit | bytes | spill | per worker |
| DataFusion `FairSpillPool` | `lance-datafusion-13.0.0/src/exec.rs#L330-L386` | sort memory with spill | bytes | spill, else `ResourcesExhausted` error | per scan session |
| Commit retry | `lance-13.0.0/src/io/commit.rs#L96` `LANCE_COMMIT_RETRY_TIMEOUT_SECS` | optimistic-concurrency retry | no | retry | per commit |
| Per-session read memory budget | **lance#10802**, "feat: add a per-session read memory budget", OPEN, not draft, updated 2026-12-01 | `Session::with_read_memory_limit(bytes)` / `ReadMemoryBudget`; reads reserve page and decoded bytes per read unit before I/O and wait; shared by all datasets on a `Session`; compaction reads admitted per fragment | bytes | queue (wait) | per `Session`; not in main |
| `MemoryReserver`, `MemoryLease`, `MemoryOwned` | **lance#11159** (author kamronis), OPEN, not draft, updated 2026-12-01 | generic reservation leases that follow CPU and local I/O work through cancellation. Maintainer (Xuanwo, 11-27): land the interface together with its first real consumer; local-I/O lifetime fixes split to #11595 (to land first). Author proposes build stages use immediate failure (refuse) on a shared DataFusion-backed pool, reads keep waiting queues via #10802. DataFusion `SortExec` has no reservation handoff, so the first consumer is `StrictBatchSizeExec`. Lance staff (xuanyu-z, 12-01) say internal design reviews on memory management come first | bytes | design: refuse for builds, queue for reads | not in main (no `MemoryReserver` in `d66ff69`) |
| RSS observation | `[M]rust/lance-core/src/memory/mod.rs`, `LANCE_MEMORY_OBSERVE` | traces and metrics only | n/a | neither | process |

**Conclusion for Lance:** no process-wide weighted admission exists in 13.0.0 or main. The only weighted stages are build-local (vector partitions, FTS workers). Memory-admission work (#10802 reads, #11159 builds) is the active upstream direction and unmerged; do not plan around a release date.

### 3.2 LanceDB OSS

- **No admission, throttle or backpressure for native operations.** A grep for `Semaphore|semaphore|throttle|backpressure|429|rate.?limit|with_compute_concurrency|compute_concurrency|ComputeConfig` over `rust/`, `python/`, `nodejs/` finds only: the remote-client blob semaphore (`[DB]rust/lancedb/src/remote/client.rs#L371,#L703`), client retry on 409/429/500/502/503/504 (`#L539` `DEFAULT_RETRY_STATUSES`; `LANCE_CLIENT_RETRY_STATUSES`, `LANCE_CLIENT_MAX_RETRIES` `#L669`), Python `streaming.py:1740` (a `threading.Semaphore` for a user transform stage), the embedding `RateLimiter` (`python/python/lancedb/embeddings/utils.py:83`), and doc text. **LanceDB never calls `with_compute_concurrency` or `configure`.** `python/README.md#L81-L83` still says to set `LANCE_CPU_THREADS` / `LANCE_IO_THREADS`.
- Native optimize is a pass-through: `execute_optimize` (`[DB]rust/lancedb/src/table/optimize.rs#L507-L556`) -> `compact_files_with_planner` (`#L489-L500`), `cleanup_old_versions`, `optimize_indices`. No lock, no queue; one call may use the whole machine. `CompactionOverrides` (the remote-safe subset) exposes `target_rows_per_fragment`, `max_source_rows`, `io_buffer_size`, `batch_size` (`#L220-L226`); `num_threads` is native-only and rejected for remote (`#L241-L253`).
- Native `create_index` and `optimize` run inline in the caller's future.

### 3.3 LanceDB Cloud / Enterprise (server source is not public)

What the public client shows:
- **Index build is an asynchronous server job.** Remote `create_index` POSTs; the response may carry a `job_id` (`[DB]rust/lancedb/src/remote/table.rs#L918-L952`). `create_index_async` returns a `Job` (`#L3994-L3999`); `create_index` returns `()` after submit. With `wait_timeout` it waits on `index_job(job_id).wait()`, bounded by `MAX_WAIT` = 2 h (`index/waiter.rs#L11`). Older servers without a `job_id` fall back to polling `list_indices` / `index_stats` until `num_unindexed_rows == 0` (`waiter.rs#L13-L60`), whose own comment says it "may never stabilize under constant writes. we should later replace this with a status/job model".
- **A durable job model with a queue state.** `JobState { Created, Queued, InProgress, Succeeded, Failed, Canceled, TimedOut }` (`[DB]rust/lancedb/src/job/state.rs#L10-L19`), job events with `claim_entity`, retry (`job.rs#L139-L158`), cancel, reopen by id. `compact_async` (`table.rs#L2228`) and `cleanup_async` (`#L2250`, SQL VACUUM, "Enterprise") also return jobs and are "only supported on remote tables" (`#L927-L948`). `Queued` plus per-claim events imply a server work queue with claimed units: **queue, not refuse, for maintenance**. Parallel units are per fragment (`Job::events` doc: "a job with one event per fragment").
- **Separation from serving** is inferred, not verified: the client only sees HTTP. Hints are "per-executor concurrency" in `PrewarmDataOptions` (`nodejs/lancedb/table.ts#L296`) and separate job executors. Serving overload reaches clients as 429/503, retried client-side with backoff; write 429s are documented ("precommit conflicts (409) or rate limits (429)", `python/python/lancedb/merge.py#L218`).
- Enterprise rejects `IVF_HNSW_PQ` and points to `IVF_HNSW_SQ` (`remote/table.rs#L890-L894`).
- None of this is a Lance mechanism; it is a service layer with nothing to import. The reusable idea is the **job lifecycle** (submit returns an id; queued/in-progress states; bounded workers elsewhere).

## 4. Consequences for weighted admission in Omnigraph (13.0.0)

1. Process CPU = lance-cpu (`N`) + Rayon (all cores, global) + tokio workers (inline kmeans, PQ training, FTS tokenization, NGram, DataFusion sort) + the embedder's blocking pool (local reads). Only the first is Lance-sized. A budget must also cover Rayon and Omnigraph's own tokio threads.
2. Heavy 13.0.0 operations whose CPU Lance does not bound: IVF/PQ training (all cores via Rayon plus one tokio worker), HNSW build (Rayon), FTS build (`workers` tokio tasks, `workers * 2 GiB`), NGram (at least 128 shards), BTree training (DataFusion sort partitions = cores).
3. Memory figures usable as weights in an embedder semaphore: FTS `memory_limit_mb`, `LANCE_MEM_POOL_SIZE`, IVF/PQ sample size (`sample_rate * k * dim * 4` bytes), compaction `io_buffer_size * num_threads`. Lance offers no process-wide cap.
4. Cheapest 13.0.0 composition: an Omnigraph weighted semaphore (permit = cores), with each heavy op also given FTS `num_workers` / `memory_limit_mb`, compaction `num_threads` / `io_buffer_size` / `batch_size`, scan `target_parallelism`, plus `LANCE_CPU_THREADS` and `RAYON_NUM_THREADS` set before first use. On the next Lance bump add `with_compute_concurrency(weight, ...)` per op and replace env vars with `configure(ComputeConfig)` and `ObjectStoreParams::io_parallelism`.

## 5. Component table

"Today" = Lance 13.0.0 with no Omnigraph wrapper. "Weighted?" = does Lance weight work by size or cost. "Queue or refuse" is Lance's behavior. (?) = unverified.

| Component | What bounds it today | Weighted? | Queue or refuse | Knobs in 13.0.0 | Knobs in main |
|---|---|---|---|---|---|
| lance-cpu pool (`spawn_cpu`) | `N` blocking threads, process-global | no | queue (tokio blocking queue) | `LANCE_CPU_THREADS`, `LANCE_IO_CORE_RESERVATION` (read once; panic on bad value) | `configure(ComputeConfig)`; reservation `min(cpus/4,2)`; `with_compute_concurrency` (width hint, not a pool) |
| Rayon pool | core count only; global | no | queue (work stealing) | `RAYON_NUM_THREADS` | same, no Lance API; adds `train_on_this_thread`, parallel PQ sub-vectors |
| IVF kmeans training | caller's tokio worker + Rayon; sample size | no | none (inline) | `IvfBuildParams`: `num_partitions`, `sample_rate`, `max_iters` | same; no thread knob |
| PQ training | caller's tokio worker + Rayon (sequential sub-vectors) | no | none | `PQBuildParams`: `sample_rate`, `max_iters`, `kmeans_redos` | same; sub-vectors Rayon-parallel |
| Vector partition build (fresh) | `Semaphore(N)` + 512 MiB / `2N` entry admission, per build | **yes, bytes** (constants) | queue | none for the limits; `N` via `LANCE_CPU_THREADS` | same; narrowed by scope in `optimize_indices` |
| HNSW / RQ build | Rayon inside `spawn_cpu`; oversubscribes `N` | no | none | `HnswBuildParams` (`m`, `ef_construction`) | same |
| Vector shuffle | `buffered(N)` + on-disk files | no | spill to disk | `LANCE_SHUFFLE_BATCH_BYTES`, `LANCE_SHUFFLE_MAX_PRELOADED_OFFSETS_BYTES` | same |
| FTS build | `workers` tokio tasks; 2 GiB per worker; partition flush | per-worker bytes | spill (flush) | `InvertedIndexParams::num_workers`, `memory_limit_mb`; `LANCE_FTS_NUM_SHARDS`, `LANCE_FTS_PARTITION_SIZE`, `LANCE_FTS_WRITE_QUEUE_SIZE`, `LANCE_FTS_POSTING_BATCH_ROWS` | + opt-in pipelined path with total budget, `LANCE_FTS_PIPELINE_*`; refuses if budget too small; honors compute scope |
| BTree build | one sequential task; DataFusion sort pool `150 MiB * partitions`, spills | bytes (pool) | spill, else error | `LANCE_MEM_POOL_SIZE`, `LANCE_MAX_TEMP_DIRECTORY_SIZE`, `LANCE_BYPASS_SPILLING`, `LANCE_DEFAULT_IO_BUFFER_SIZE` | same; (?) session read budget if #10802 lands |
| Bitmap build | one stream pass; memory grows with cardinality (?) | no | none | scan knobs as BTree | same |
| NGram build | `max(4N,128)` tokio shards; spill at 1e9 tokens | no | spill | `LANCE_NGRAM_NUM_PARTITIONS`, `_TOKENS_PER_SPILL`, `_TOKENIZE_PARALLELISM` | + compute-scope narrowing |
| `optimize_indices` | whatever the per-kind builder does | no | per kind | none in `OptimizeOptions` | `OptimizeOptions::num_threads` (width hint; not Rayon or I/O) |
| `compact_files` | `num_threads` concurrent tasks (default `N`), each scan + write | no | none (own futures) | `CompactionOptions::num_threads`, `batch_size`, `io_buffer_size`, `max_rows_per_group` | same, in `lance-table-runtime`; no compute scope; (?) read budget via #10802 |
| `cleanup_old_versions` | `io_parallelism` concurrent deletes | no | queue | `LANCE_IO_THREADS` (read per call; panics) | `ObjectStoreParams::io_parallelism` (validated) |
| Cloud object-store requests | AIMD token bucket per category, shared per store + params | no | queue (sleep) | `LANCE_AIMD_*`, `lance_aimd_*` storage options | same (+ burst capacity, backoff vars) |
| Per-scan I/O | `ScanScheduler`: `io_parallelism` in flight, `io_buffer_size` bytes | bytes (soft) | queue | `LANCE_IO_THREADS`, `LANCE_DEFAULT_IO_BUFFER_SIZE`, `Scanner::io_buffer_size` | `ObjectStoreParams::io_parallelism`; (?) #10802 |
| Memory across operations | nothing process-wide | no | n/a | none | RSS observation only; `MemoryReserver` is PR #11159, OPEN, not in main |
| LanceDB OSS | nothing added; native calls pass through | no | none | `LANCE_*` env only | same; remote-only 429 retry and blob semaphore |
| LanceDB Cloud / Enterprise | server job queue (`Queued`, `InProgress`); source private | (?) | queue (async `Job`); serving overload returns 429, client retries | `wait_timeout`, `Job` APIs, compaction overrides subset | (?) server behavior unverified |

## 6. Unverified or not examined

- Bitmap training memory behavior; zonemap, bloom filter, label-list build parallelism.
- Whether a per-call `rayon::ThreadPool::install` around a whole Lance build would bound Rayon work (Lance calls the global pool implicitly, so it should, but it was not tested).
- Exact behavior of the non-windowed vector merge path under `optimize_indices` beyond `buffered(N)`.
- LanceDB Cloud server internals (not public); every statement about server-side separation is inferred from client types.
- Which release tag first contains lance#11714 and the lifecycle `num_threads`; LanceDB main's `v16.0.0-beta.6` may predate `d66ff69`, so check `configure` exists in any target release before relying on it.
- Line numbers cited as approximate ranges (for example pipeline refusal "just after `#L389`", FTS flush ranges) were read from the checkout but not re-verified against the permalink SHA for 13.0.0 beyond the four spot checks.


---

# Appendix B: DataFusion, tokio, tower and Kubernetes notes

# Admission control: notes for Omnigraph weighted admission

Method: shallow clones under /tmp/r/<name>/src (HEAD at clone time, 2026-12-02). Paths below are relative to each clone.
SHAs:
- datafusion e53403f058b8a1dab4cb1570d389b1d4ae69c3b4
- tokio bc38d827d2c0745120683e5e6a4e7fa2c4d32f98
- tower df06d70dbea345facbffb5881fe8647f53bf424d
Permalink form: https://github.com/<org>/<repo>/blob/<SHA>/<path>#L<n>.
Source = read in the clone. Docs = fetched official doc. "UNVERIFIED" = not read in this run.

## 1. DataFusion (source)

- Memory is the only gate. Unit = bytes, via `MemoryReservation` registered with a `MemoryPool`
  (`datafusion/execution/src/memory_pool/{mod,pool}.rs`).
- `GreedyMemoryPool` (pool.rs:64-114): one `AtomicUsize used`; `try_grow` is a CAS loop that refuses when
  `used + additional > pool_size`. First come, first served. No per-consumer share. Failure returns
  `ResourcesExhausted` (pool.rs:93-108). It never waits.
- `FairSpillPool` (pool.rs:155-263): a Mutex holds `num_spill`, `spillable`, `unspillable`. A spillable
  consumer may hold at most `(pool_size - unspillable) / num_spill` (pool.rs:223-241). Unspillable
  consumers take whatever is free, first come (pool.rs:243-257). "Fair" here means fair among operators
  that can spill, not among queries or tenants. The pool has no notion of a query or tenant.
- `TrackConsumersPool` (pool.rs:410+) wraps another pool. It only records the top consumers and adds them to
  the error text (pool.rs:583-600). It does not change admission.
- `MemoryReservation::try_grow` (mod.rs:467) asks the pool, then bumps its own size. The operator that gets
  the error decides: spill or fail. Example: the sort path calls `try_grow` and spills on error
  (`datafusion/physical-plan/src/sorts/sort.rs:634,1234`). So spill is a caller-side reaction to refusal,
  not a pool feature.
- Default pool = Greedy wrapped in TrackConsumers (`runtime_env.rs:413-420`). Disk spill is capped by
  `max_temp_directory_size` (`runtime_env.rs:82`).
- `target_partitions` (`datafusion/common/src/config.rs:892`, default = available parallelism) sets how many
  partitions the planner makes per query. It is plan-time fan-out per query. It is not a global limit, so N
  concurrent queries each use up to `target_partitions` tasks.
- Verified absent: grep for `max_concurrent|admission|semaphore` in `datafusion/execution/src` and
  `datafusion/core/src/execution` returned nothing. There is no query admission, no queue, no per-tenant
  fairness, no background-work separation. The embedder does all of that.
- Lesson: a bytes pool with `try_grow` that refuses (never blocks) is a cheap primitive, and the caller
  chooses spill or fail. Fairness among consumers needs the pool to know the consumer set (`register`).

## 6. Tokio and tower (source)

- `tokio::sync::Semaphore` (`tokio/src/sync/semaphore.rs`): fair. "permits are given out in the order they
  were requested", also for `acquire_many` (:19-20). A waiter needing many permits blocks the later waiters
  (head-of-line blocking) in exchange for no starvation of large requests. `acquire_many(n: u32)` (:661),
  `try_acquire_many` (:744), `*_owned` variants, `close()` (:1161), `forget_permits` (:576),
  `MAX_PERMITS = usize::MAX >> 3` (`batch_semaphore.rs:137`). It is the weighted primitive: weight = permits.
  No timeout inside. Wrap with `tokio::time::timeout`. Dropping the future removes the waiter.
- `tower::limit::ConcurrencyLimit` (`tower/src/limit/concurrency/service.rs:64-78`): `poll_ready` acquires a
  permit from a `PollSemaphore` before `call`, and the permit is held until the response future completes. So
  the limit is flat (1 per request), and the wait is back-pressure through `poll_ready`, which is unbounded in time.
  `GlobalConcurrencyLimitLayer` shares one `Arc<Semaphore>` (layer.rs:33-48).
- `tower::load_shed` (`tower/src/load_shed/mod.rs:43-59`): `poll_ready` always reports ready and records
  whether the inner was ready. If not ready at `call`, it returns an `Overloaded` error at once. It is the
  refuse half. Compose `LoadShed(ConcurrencyLimit(svc))` for refuse-instead-of-queue, plus `Timeout` for
  bounded wait.
- `spawn_blocking`: `max_blocking_threads` default 512 (`tokio/src/runtime/builder.rs:324`). Docs at
  :607-616 say excess work waits in a queue that applies no backpressure and "could potentially grow
  unbounded". A bounded admission must sit before `spawn_blocking`.
- Server pattern (common practice, not a source claim): a separate runtime or thread pool for background
  work, so a maintenance task cannot occupy serving worker threads. Cost: no shared work stealing, and
  two thread sets contend at the OS level, so priority needs nice or cgroups.

## 7. Kubernetes (docs; kernel mapping UNVERIFIED in this run)

- Doc fetched: https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/
  Quotes: "`cpu` limits are enforced by CPU throttling ... a `cpu` limit is a hard limit the kernel
  enforces." "The kubelet also reserves at least the request amount of that system resource specifically for
  that container to use." A container "may use more resource than its request" if the node has room.
- Mapping (my background knowledge, section of the page not retrieved): request -> `cpu.weight`/`cpu.shares`
  (relative share, matters only under contention, gives a proportional guaranteed minimum). Limit -> CFS
  quota/period (`cpu.max`), a cap that throttles even when the machine is idle.
- Lesson for an in-process "reserved share for serving": use the request model (a floor plus work
  conservation: idle share is borrowable, taken back under contention), not the limit model (a fixed cap
  that wastes idle capacity and adds tail latency through throttling). Minimum-slot guarantees with
  fair sharing of the rest, and CPU shares, are in-process versions of the request model.

## Summary table

| system | unit | weighted | queue / refuse (+ bounded wait) | per-tenant fairness | maintenance separation |
|---|---|---|---|---|---|
| DataFusion | bytes (MemoryReservation); partitions per query (plan-time) | bytes only; no query weights | refuse (`try_grow` error, caller spills or fails); no queue, no query admission (verified absent) | none; FairSpill is among spillable operators only | none; embedder's job |
| tokio / tower | permit (any n) / request / blocking task | yes: `acquire_many` (fair FIFO) / flat | semaphore: FIFO wait, no timeout built in; `load_shed`: refuse; `spawn_blocking`: unbounded queue | none | separate runtimes/pools by convention |
| Kubernetes | CPU millicores | requests = weights; limits = quota | limits throttle (no queue/refuse) | per container/namespace | requests give guaranteed floor |
