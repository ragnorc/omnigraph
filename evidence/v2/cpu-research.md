# How Lance and LanceDB budget CPU and I/O, and what they give an embedder

Evidence for the second version of PR #1613 (issue #1608). Source was read, not
docs. Lance 13.0.0 is the version Omnigraph pins (crates.io, `~/.cargo/registry`);
"main" is lancedb/lance at `34f8f2f` (`16.0.0-beta.5`); LanceDB is lancedb/lancedb
at `9cd5b95`. Paths are `crate/path:line`.

## 1. Lance 13.0.0 (the pin)

| Primitive | What it is | Source |
|---|---|---|
| CPU runtime | One process-global tokio runtime (`thread_name("lance-cpu")`, **1 async worker**, `max_blocking_threads(n)`). `spawn_cpu` runs a closure on its blocking pool, so the pool size is a process-wide cap on Lance decode/index CPU work; excess work **queues**. | `lance-core/src/utils/tokio.rs:90-115, 180-220` |
| `n` | `get_num_compute_intensive_cpus()`: `LANCE_CPU_THREADS` (panics if not an integer >= 1), else `num_cpus::get() - IO_CORE_RESERVATION` (reservation `LANCE_IO_CORE_RESERVATION`, default 2, panics on a bad value). Cached in a `LazyLock`: **read once, no setter**. | `tokio.rs:19-28, 65-75` |
| Core count | `num_cpus::get()`. num_cpus 1.17 reads `sched_getaffinity` and **cgroup v1 `cpu.cfs_quota_us` and v2 `cpu.max`**, so Lance's default already respects a container quota. DataFusion's `get_available_parallelism` is `std::thread::available_parallelism`, also cgroup-aware. | `num_cpus-1.17.0/src/linux.rs:33-41, 219, 227`; `datafusion-common-54.0.0/src/utils/mod.rs:1018` |
| I/O width | `ObjectStore::io_parallelism()`: `LANCE_IO_THREADS` **read on every call**, parsed with `unwrap()` (panics), else the store default (8 local, 64 cloud). It is **not a thread count**: it is the capacity of one `ScanScheduler`'s I/O queue. | `lance-io/src/object_store.rs:70-83, 810-818`; `scheduler.rs:889-905` |
| I/O scope | A `ScanScheduler` is built per scan (also per `take`, per index read), each with its own queue and a byte buffer of `32 MiB x io_parallelism`. I/O concurrency is therefore *scans x width*, not a process cap. | `lance/src/io/exec/scan.rs:295`, `take.rs:714`, `scheduler.rs:863-872` |
| Local reads | Each local range read is `tokio::task::spawn_blocking` on the **caller's runtime** (default cap 512 threads). | `lance-io/src/local.rs:271,332,364`, `object_reader.rs:424` |
| Uploads | `LANCE_UPLOAD_CONCURRENCY` (default 10), silent fallback on a bad value. | `object_writer.rs:29-38` |
| Scan fan-out | `Scanner::target_parallelism(n)` (public), default `get_num_compute_intensive_cpus()`; `batch_readahead`, `fragment_readahead` public. | `lance/src/dataset/scanner.rs:1232, 1882-1902, 1445` |
| Compaction | `CompactionOptions::num_threads` (public, default the CPU pool size). | `lance/src/dataset/optimize.rs:1085` |
| Rayon | Global pool, `RAYON_NUM_THREADS`; used by vector index build (kmeans, HNSW, PQ) and linalg. Not configured by Lance. | `lance-index/src/vector/{kmeans,hnsw/builder}.rs` |
| DataFusion | Lance sets `target_partitions` from the CPU pool (`scanner.rs:3410, 3477`); a plain `SessionConfig::new()` takes `available_parallelism`. | as cited |

There is no programmatic API in 13.0.0 for the CPU pool or the I/O width. Every
knob that matters is a process environment variable read once, at first use.

## 2. Lance main (16.0.0-beta.5)

- **Per-operation compute limit, programmatic**: `with_compute_concurrency(limit, fut)`,
  `limit_compute_concurrency`, `capture_compute_concurrency` (task-local, inherited by
  `spawn`/`spawn_cpu`, nests by `min`). Used by index optimize (`OptimizeOptions::num_threads`,
  `lance/src/index/lifecycle.rs:2144`), FTS/ngram builders. It limits stages that consult
  `get_num_compute_intensive_cpus`; it does **not** resize the shared runtime or limit
  Rayon or I/O (`lance-core/src/utils/tokio.rs:44-110`). Not in 13.0.0.
- The default reservation now scales down: `min(cpus/4, 2)` (lance#11425, merged).
- Env values are validated with a diagnosable error (lance#7856, merged); 13.0.0 still has the panics
  for `LANCE_IO_THREADS`.
- `LANCE_PROCESS_IO_THREADS_LIMIT` is gone. Cloud stores get an AIMD request-rate controller
  (lance#6293, merged; `docs/src/guide/performance.md:399-406`), a rate adaptation and not a width.
- Still no programmatic setter for the global CPU pool or I/O width.
- Open: lance#11159 "retain resource ownership through CPU and local I/O work" adds
  `MemoryReserver`/leases and resource-aware CPU/I/O dispatch (the same shape as our #724);
  lance#1712 "Move IO to separate scheduler" (maintainers favour one scheduler per process);
  lance#1111 runtime epic with unchecked "separate CPU and IO pools" and "disable multi-threading".

## 3. LanceDB

- **No programmatic thread, runtime or I/O option.** `QueryExecutionOptions` has `max_batch_length`,
  `timeout` only (`rust/lancedb/src/query.rs:656-692`). `Session` sets cache bytes only
  (`python/src/session.rs`). `CompactionOptions::num_threads` is re-exported (`table/optimize.rs:31`).
- **Python** builds a process-global tokio runtime with the default worker count
  (`python/src/runtime.rs:148-154`); `request_thread_pool` is "deprecated and unused".
- **Node** sets nothing. **Rust core** builds no runtime.
- The only guidance is a README section for CPU-limited containers (`python/README.md:74-90`): set
  `LANCE_CPU_THREADS` and `LANCE_IO_THREADS` and "keep the defaults unless measurements show".
- **No admission or backpressure for local queries, writes or index builds.** The only semaphores are
  remote-client blob requests (default 8, `remote/client.rs:29,371`), delete batching `.buffered(10)`,
  and a read-parallelism clamp. LanceDB never writes `LANCE_*` variables itself; embedders set them
  in the environment before import (lance#6219 does exactly that).
- Issues: thread-count requests were all closed as "use the env vars" (lance#832, #1357,
  lancedb#2326). A 1-CPU pod deadlocked a pool of 1 (lancedb#3568, lance#7423). lancedb#4031 reports
  ~12 threads lingering after one use, 3 of them Lance's unreclaimable global runtime.

## 4. Omnigraph, measured (this PR's own instrument)

`scripts/measure-cpu-budget.py`, a real `omnigraph-server` on one local graph (1.5M rows,
unindexed `contains` scan), 12 concurrent clients, 32-core host, debug build.

| Configuration | avg cores | peak threads |
|---|---|---|
| no budget | 21.8 | 143 |
| first version, `cpu_threads=4` | 7.2 | 47-107 |
| first version, `cpu_threads=8` | 14.3 | 56 |

Per-thread-name accounting for `cpu_threads=4`: 7.1 of the 7.2 cores were on `tokio-rt-worker` threads
with a peak of 103 threads, i.e. 4 workers plus ~100 **blocking-pool threads**, which is Lance's
local-read `spawn_blocking` (table above). `lance-cpu` was below 0.05 cores. The first version sized
the workers and left the runtime's blocking pool at tokio's default of 512, so it bounded the
smallest part of the CPU.

## Conclusions

**Reuse, do not invent**

1. Lance's CPU runtime is already a process-wide, queueing permit pool for decode and index CPU work.
   Size it (`LANCE_CPU_THREADS`); do not build a second pool in front of it.
2. `Scanner::target_parallelism`, `batch_readahead`, `fragment_readahead` and `CompactionOptions::num_threads`
   are the supported per-operation levers in 13.0.0; Lance main's `with_compute_concurrency` is the
   per-operation lever to adopt at the next bump (it needs no process state).
3. `LANCE_IO_THREADS` stays Lance's own knob. It is concurrency against storage per scan, so it must
   not be derived from a core count.
4. num_cpus and `available_parallelism` are cgroup-aware, so Omnigraph's default can and should
   come from the same source, instead of the host's core count.

**What they lack**

- No programmatic API for the CPU pool, I/O width or Rayon in either project; embedders use the
  environment (lance#6219) or accept the defaults. No process-wide admission in LanceDB OSS.
- Nothing bounds the embedder's own tokio blocking pool, which is where Lance's local reads run.
  That is ours to bound.

**Upstream request.** No issue or PR asks for a programmatic (non-env) configuration of the CPU
runtime or I/O parallelism. Drafted below; **not filed**.

> **Title:** lance-core: programmatic configuration of the global compute pool and I/O parallelism
>
> `get_num_compute_intensive_cpus` (`LANCE_CPU_THREADS`, `LANCE_IO_CORE_RESERVATION`) and
> `ObjectStore::io_parallelism` (`LANCE_IO_THREADS`) are configurable only through the process
> environment, read once at first use (CPU) or on every call (I/O). An embedder that sizes its own
> runtime from a configuration file cannot apply a value after startup, must call `set_var` before
> any thread exists (unsafe in edition 2024), and a bad value panics (`LANCE_IO_THREADS` still
> `unwrap`s in 13.0.0). `with_compute_concurrency` solves the per-operation case; there is no
> equivalent for the global defaults.
>
> Request: a one-shot `lance_core::utils::tokio::configure(ComputeConfig { cpu_threads, io_core_reservation })`
> and a `Session`/`ObjectStore` option for I/O parallelism, returning an error when the value was
> already fixed by first use, validated like #7856.

**Per-item verdict for Phase 2** is in the PR comment.
