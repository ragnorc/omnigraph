# How other systems schedule work and bound capacity, and what Omnigraph should do

Follow-up to #1613 (`cpu_threads` sizes pools; `compute_inflight_max` admits compute operations
with one guard type carrying a weight). Source was read, not docs, except Elasticsearch and
Kubernetes (docs, marked). Per-system detail with `file:line` permalinks is in the three
appendices below (Restate `faf55ab`, Lance `d66ff69` / 13.0.0, LanceDB `0abc7d4`, and the others'
SHAs in appendix C). This part is the synthesis.

## 1. What the systems do (unit, weight, queue or refuse, fairness, maintenance)

| System | Unit of admission | Weighted? | Queue or refuse | Per-tenant fairness | Maintenance vs serving |
|---|---|---|---|---|---|
| Restate | a vqueue entry takes a compound permit: lock, scope/limit-key concurrency, one node-wide slot, optional start-rate token | entry weight 1 or 2 (resume vs new) in a deficit round robin; slots themselves flat | **queue** (RocksDB-backed, no depth cap found); ingress alone **refuses** (`try_acquire`, 429, no wait) | limit-key rules (`scope/*/L2 = 10`), concurrency only | cleaner flow charged 10x in a second DRR; RocksDB flush/compaction slots carved per DB; one thread per partition |
| Lance 13.0.0 | `spawn_cpu` thread of one process pool; bytes inside one vector build | build-local only (512 MiB partition budget, oversized job runs alone) | queue (unbounded blocking queue); AIMD sleeps | none | none; Rayon is global and unbounded by it |
| Lance main | same; `with_compute_concurrency` is a task-local width hint | no | no | no | `configure(ComputeConfig)` merged 2026-12-02 (lance#11714); memory admission (#10802, #11159) open |
| LanceDB OSS | nothing | no | nothing | no | pass-through |
| LanceDB Cloud | durable job (`Queued`, `InProgress`) per index build, compaction, cleanup | per fragment event (inferred) | **queue** for maintenance; **429 + client retry** for serving | not visible | separate executors (inferred; server not public) |
| DataFusion | bytes (`MemoryReservation::try_grow`) | bytes | refuse; caller spills | among spillable operators only | embedder's job |
| DuckDB | task quantum; bytes | no (rotate queries every 16 tasks) | no query admission (grep-verified); spill then OOM error | no | REGULAR vs I/O pools |
| ClickHouse | query; CPU slot; bytes | yes (workload weight/priority, max-min fair slots) | **queue with bounded wait** (`queue_max_wait_ms`, default 0 = refuse; `workload_admission_timeout_ms`); `max_waiting_queries` | yes (`max_concurrent_queries_for_user`, workloads) | merges and mutations are workloads on the same scheduler; pool sizes |
| Postgres | connection; worker; vacuum cost points | cost points | connections refuse; parallel workers **best-effort, fewer or zero, never wait**; vacuum sleeps | none in engine | autovacuum shares one cost budget; `maintenance_work_mem` |
| FoundationDB | transaction start | priority classes with separate rates | queue per priority; **batch is rejected first** (`batch_transaction_throttled`); client bounds its own wait | tag throttling | batch priority is throttled before default |
| TigerBeetle | client request | no | fixed ring, evict beyond | one request per client | compaction inline |
| tokio / tower | permit | `acquire_many` (fair FIFO) | wait with no timeout; `load_shed` refuses; `spawn_blocking` queue unbounded | no | separate runtimes by convention |
| Kubernetes (docs) | CPU millicores | requests are weights | limits throttle | per container | requests are a floor that idle capacity can borrow |
| Scylla | CPU shares per scheduling group | yes, backlog-derived | `max_concurrent_requests_per_shard` sheds | unverified | compaction/streaming groups with a backlog controller |
| Elasticsearch (docs) | task per thread pool | no | bounded queue, 429 | no | separate pools (merge, flush, force_merge) |

## 2. Findings that bear on the design

1. **Weight = how much of the resource the work can take, and a permit that can never fit must
   still run.** Weighted forms are tokio `acquire_many`, ClickHouse reservations, FDB
   `transactionCount`, Lance's partition budget. The oversize rule is the same in Lance (an
   oversized job is charged at the cap and runs alone) and Postgres (fewer workers, down to zero).
   So the weight is clamped to the class capacity and the operation is then held to what it was
   granted.
2. **Serving refuses, background waits, both bounded.** ClickHouse, FDB, Elasticsearch and Restate's
   ingress refuse interactive work immediately or after a short bound. Background work queues
   (Restate vqueues, LanceDB Cloud jobs, FDB batch, Scylla groups). Unbounded waiting is the failure
   mode (tower `ConcurrencyLimit`, `spawn_blocking`). Postgres is the counter-case: a build that
   cannot get workers runs smaller rather than waiting.
3. **Maintenance is separated by a class with its own cap, not by a separate runtime**, in every
   system that has a CPU-sharing problem (ClickHouse workloads, FDB priorities, Scylla shares,
   Restate's cleaner multiplier). The cap on the background class is what reserves serving a
   floor, and idle capacity stays borrowable (Kubernetes requests, not limits).
4. **Per-tenant fairness is a per-key cap or a per-key queue** (ClickHouse per user, Restate
   limit-key, FDB tags). It is always keyed by an identity the server already has. None of the
   embedded engines (DataFusion, DuckDB, Lance, LanceDB OSS, Postgres) has it, because tenants are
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

# Appendix A: restate notes

# Restate scheduling / admission — source notes

Repo: https://github.com/restatedev/restate, commit `faf55ab140dc34fe479a8a3d6ebc5449c4f7eb0c` (workspace version 1.8.2-dev, `Cargo.toml:35`).
Clone: /tmp/r/restate-src. Permalink base (B): `https://github.com/restatedev/restate/blob/faf55ab140dc34fe479a8a3d6ebc5449c4f7eb0c/`
Paths below are relative to B; every `path:line` becomes `B + path + #L<line>`.
Read from source only. "UNVERIFIED" marks things I did not trace end to end.

Big picture: since v1.8.0 vqueues are the default admission/scheduling path (`worker/src/partition/leadership/mod.rs:575-582`; the FSM asserts `is_vqueues_enabled()` when leadership starts, `:833`). The invoker no longer decides admission: it only receives a `VQInvoke` command carrying already-acquired permits (`crates/invoker-impl/src/lib.rs:430`, `handle_vqueue_invoke` `:567`). The in-memory legacy `Invoke` path is gone from the invoker (only `VQInvoke` in `InputCommand`, `crates/invoker-impl/src/input_command.rs`).

## 1. Unit of admission: the vqueue entry (invocation or state-mutation), keyed by a queue id derived from (partition key, scope, limit-key, exclusive?, service, key)

- `generate_vqueue_id` hashes `partition_key || scope || limit_key || exclusive/shared || service || key` with SHA-256 (`crates/vqueues/src/util.rs:20-97`).
- `infer_vqueue_id_from_invocation` (`util.rs:102-141`): plain service, workflow and *shared* object handlers share one queue per (scope, limit-key, service) — the source comment says the key is omitted "to reduce cardinality" at the cost of less fairness across objects (`util.rs:129-131`). *Exclusive* object handlers get one queue per object key (`util.rs:116-123`). So the fairness unit is "a queue", and a queue is per-VO-key for exclusive handlers and per-service otherwise.
- Exclusive handlers also take a named lock (`LockName`): `poll_acquire_permit` checks `meta.lock_name()`; if locked, the queue parks on that lock's waiter list and returns `BlockedOn(ResourceKind::Lock)` (`crates/vqueues/src/scheduler/resource_manager.rs:216-250`, locks in `resource_manager/locks.rs`).
- Entry kinds: Invocation needs an invoker permit + throttling token; StateMutation needs no system permit (`resource_manager.rs:291-322`, `EntryKind::StateMutation => {}`).

## 2. Scheduler: deficit round robin (DRR) over vqueues; weighted, but only 1 vs 2

- `DRRScheduler` (`crates/vqueues/src/scheduler/drr.rs:44-`) keeps an `EligibilityTracker` ring of ready queues. `poll_schedule_next` loops: pick next eligible queue, `try_pop`, and per result: `NeedsCredit` -> rotate; `Run`/`Yield` -> push to `Decisions`; `Blocked(resource)` -> park the queue on that resource (`drr.rs:124-190`).
- Per-queue `deficit: i32`, `QUANTUM = 1` (`vqueue_state.rs:41`, `:246`). In `try_pop`: `item_weight = head.weight()`; if `deficit < weight` the queue gets +QUANTUM and goes to the back (`vqueue_state.rs:282-289`).
- Weight is data on the entry: 2 for `New|Scheduled` entries, 1 otherwise (resumed ones). Source comment: resuming invocations get more priority than starting new ones; "provisional" (`crates/storage-api/src/vqueue_table/entry.rs:190-203`). Effect: a queue starting new work is charged double, so queues resuming existing work are admitted at twice the rate. Weights are NOT per tenant/service; no configurable weights.
- Batch bounds per poll: at most 25 queues and 1000 items per decision (`crates/vqueues/src/scheduler.rs:163-165`), plus tokio coop budget (`drr.rs:132-137`). Decisions are proposed as a `SchedulerDecisionsCommand` to the partition log (`worker/src/partition/leadership/leader_state.rs:873`, scheduler flow `:509`), so admission is a replicated, deterministic log record, not just local state. `Yield` actions send items from the running stage back to inbox (e.g. leader change).
- Head-of-line: only the queue *head* is considered; if it blocks on a resource the whole queue parks (`BlockedOn`, `vqueue_state.rs:340-355`). A queue blocked on resource R sits in R's FIFO waiter list (`Waiters = VecDeque<VQueueHandle>`, `resource_manager.rs:53`) and is woken by `poll_resources` one at a time (`resource_manager.rs:327-380`).
- Per-partition single writer: each partition processor runs on its own dedicated OS thread with a `current_thread` tokio runtime (`crates/core/src/task_center.rs:855`, started via `start_runtime` from `worker/src/partition_processor_manager/spawn_processor_task.rs:132`). The invoker for the partition is spawned local onto that runtime (`worker/src/partition/leadership/mod.rs:775-777`).
- Scheduler can be disabled per node: `worker.disable_scheduler` (`types/src/config/worker.rs:113`; `leadership/mod.rs:787`).

## 3. Resources a queue head must acquire (ordered), all queue-not-refuse

In `poll_acquire_permit` (`resource_manager.rs:216-322`), check-then-acquire is atomic because the scheduler is sole consumer (`ProvisionalPermit::secure`, `permit.rs`):
1. Lock (exclusive handler). 
2. User limit: hierarchical concurrency counter by (scope, L1, L2) limit key; check all levels, report the narrowest blocked level; else stage and increment (`resource_manager.rs:252-285`, `limiter/src/lib.rs` header comment; limit-key from `x-restate-limit-key` header or query param, requires scope: `ingress-http/src/handler/service_handler.rs:54,286-290,451-476`; limit-key components max 36 bytes `[a-zA-Z0-9_.-]`). Rules are wildcarded patterns (`SCOPE/*/L2 = 10`) from a replicated RuleBook (`limiter/src/lib.rs:1-50`, polled every 30 s `worker.rule_book_poll_interval`). The only limit kind today is `concurrency: Option<NonZeroU32>` (`limiter/src/user_limits.rs:39-47`). Unscoped entries cannot take user limits (`resource_manager.rs:252`).
3. Node-wide invoker concurrency permit: a single `Concurrency` semaphore shared by every partition on the node (`worker/src/partition_processor_manager.rs:274-281` builds `InvokerCapacity`, handed to each leader's `ResourceManager::create` `leadership/mod.rs:800-806`). `InvokerConcurrencyLimiter` keeps FIFO `waiters`, and at most one `notified` queue holds a reserved permit at a time (`resource_manager/invoker.rs`).
4. Optional node-wide token bucket for invocation start rate (`InvokerThrottlingLimiter`, `resource_manager/invoker_throttle.rs`; waiter gets an `estimated_retry_at`). Default: none (`worker.rs` Default `invocation_throttling: None`).
5. Memory: `InvokerMemoryLimiter` exists but `poll_reserve` is `todo!()` and the file is `#![allow(dead_code)]` (`resource_manager/invoker_memory.rs:1,43`); `poll_acquire_permit` never calls it. So at this commit scheduler-time memory admission is NOT implemented (the lease is `take_memory_budget()` from `SystemPermit.memory_lease`, `worker-api/src/resources.rs:107`, which will be empty). `ResourceKind::DeploymentConcurrency => todo!()` also unimplemented (`resource_manager.rs:~151`).

Eager suspension (preemption-ish): when a queue head starts blocking on a node-concurrency slot or a limit-key rule, the scheduler asks the invoker to suspend the longest-idle waiting invocation that holds such a slot (`vqueue_state.rs:340-348` -> `resource_manager.rs:112` -> `invoker-impl/src/lib.rs:895-899`). Opt-out `worker.invoker.disable_eager_suspension` (`worker.rs:541`); requires service protocol V7+.

## 4. Invoker (crates/invoker-impl)

- Not an admission point anymore (above); it owns running tasks, retry timers, and the journal/message flow.
- Retry/backoff: per-invocation `RetryIter` from the schema's retry policy. Defaults: initial 500 ms, factor 2.0, max interval 60 s, max attempts 70 then Pause (`types/src/config/invocation.rs:201-241`). If next retry delay >= `invocation_yield_threshold` (default 2 s, `invocation.rs:17`) the invocation yields back to the scheduler with `resume_at` instead of holding its slot on a local timer (`invoker-impl/src/invocation_state_machine.rs:620-640`, `lib.rs:1422-1500`); shorter retries keep the slot and use an in-invoker timer. Consequence: long-backoff retries release concurrency and limit-key permits.
- Timeouts: `inactivity_timeout` default 60 s -> asks the SDK to suspend; `abort_timeout` default 600 s -> aborts (`types/src/config/worker.rs:448-450`, `:471-482`; enforced in `invocation_task/service_protocol_runner_v4.rs:715,759`). Zero inactivity forces request/response protocol (`:165-166`).
- Backpressure invoker task -> partition: `fair_channel` is a *soft-bounded, weighted, round-robin* mpsc. Each invocation task gets its own `SenderQueue` with capacity = `per_invocation_initial_memory` (default 32 KiB); `send` always enqueues even when over capacity; the producer is told to wait via `capacity().await` and stops reading from the deployment's HTTP stream while `!has_capacity` (`invoker-impl/src/fair_channel.rs:32-34,72,130-140,150-160`; `service_protocol_runner_v4.rs:691,711`). Receiver round-robins across senders so one chatty invocation cannot starve others (`fair_channel.rs:86-125`). Weight of a message = inline size + serialized payload length (`invocation_task/mod.rs:192-215`).
- Per-invocation memory budget: `LocalMemoryPool` with initial lease and upper bound `per_invocation_memory_limit` (default = largest journal entry, i.e. `message_size_limit`+framing, `message-size-limit` default 32 MiB `types/src/config/networking.rs:23`) (`invoker-impl/src/lib.rs:1602-1616`; `worker.rs:587-617`). Global `memory_limit` default 1.5 GiB (`worker.rs:148-150`) is the "invoker" `MemoryPool` (`partition_processor_manager.rs:269-273`). Pool semantics: `try_reserve` (None if short), `reserve` (async wait), `force_reserve` (overdraft allowed, never waits) (`crates/memory/src/pool.rs:129,160,215`); capacity is hot-reloadable via `MemoryController::notify_config_update` (`memory/src/controller.rs:35-78`).
- Entries bigger than the per-invocation limit cannot be sent; invocation is paused/killed per retry policy (`worker.rs:587-600`).

## 5. Ingress

- HTTP ingress: `LoadShedLayer` = tokio `Semaphore::try_acquire_owned`; if no permit, immediate HTTP 429 (`TooManyRequests`), no queueing, no wait (`ingress-http/src/layers/load_shed.rs:78-95,143-146`; `handler/error.rs:206`; layer installed `server.rs:266`). The permit is held until the response *body* is dropped (`PermittedBody`, `load_shed.rs:138-141`). Limit = `ingress.concurrent_api_requests_limit`, default unset (-> effectively unlimited, `Semaphore::MAX_PERMITS-1`) (`types/src/config/ingress.rs:103,224-228,267`). Snapshotted at startup (`server.rs:~150`).
- The same layer guards the gRPC ingestion API with `max_concurrent_streams` default 1000 (`ingress.rs:57,83`; `server.rs:189`).
- Dispatcher/RPC failures map to 503 (`error.rs:209-212`); `NotReady` is the non-standard 470.
- Ingress -> partition leader RPC: the "partition-leader-rpc" `MemoryPool` (default `data_service_memory_limit` 256 MiB, `worker.rs:215,360`) with `BackPressureMode::PushBack` (waits asynchronously for memory) (`partition_processor_manager.rs:260-267`; mode enum `core/src/network/message_router.rs:366-375`). The PPM control service uses `Lossy` (immediate `CapacityExceeded`) (`:256`). So overload past the ingress semaphore is "wait for memory" (bounded only by client timeouts, UNVERIFIED whether the caller has a deadline), not refuse.
- Accepted invocations are not refused for queue length: I found no max inbox/queue-depth limit (grep for `max_inbox|queue_depth|inbox_limit` found nothing). Queues are RocksDB-backed; admission control is on *running* concurrency, not *waiting* depth. (Negative finding by grep; UNVERIFIED that no cap exists elsewhere.)
- Leader self-proposal queue memory: 64 MiB per partition (`worker.rs:252,365`), `ready!(self_proposer_capacity.poll_available(cx))` gates every flow including the scheduler (`leader_state.rs:441`). Scheduler decisions therefore also backpressure on log append capacity.
- Query admission queue per partition: bounded mpsc of 32 (`spawn_processor_task.rs:33,127`).

## 6. Fairness between internal flows (maintenance vs serving inside a partition)

- `SelfProposerScheduler` is a second DRR: flows = Invoker, Timer, Shuffle, Cleaner, UpsertSchema, UpsertRuleBook, NetworkService, PartitionMaintenance, Scheduler. `QUANTUM = 1` record; deficit can go negative because proposals are charged after the fact; `cost_multiplier`: Cleaner = 10, all others 1 ("cleaner's records are expensive to process") (`worker/src/partition/leadership/self_proposer_scheduler.rs:119-133,67-72`). So background purge of completed invocations is deprioritised 10:1 against serving flows in the same partition's log-append budget. Optional congestion control (default disabled) `self_proposer_congestion_control` (`worker.rs:257-267`; `leadership/congestion_control.rs` UNVERIFIED contents).

## 7. Process-level separation of background work

- Tokio: default "worker" multi-thread runtime, size = CPU count (`core/src/task_center/builder.rs:89-95`; `common.rs:693,1514-1516`). Each partition processor has its own dedicated thread + current-thread runtime (`task_center.rs:855`). So no partition's serving loop is polled on a shared pool; blocking storage I/O goes through RocksDB's own executor.
- RocksDB tasks go through an `IoExecutor` with `Priority::{High, Low}` (`crates/rocksdb/src/background.rs:36-40`; thread counts `storage_high_priority_bg_threads` / `storage_low_priority_bg_threads`, default CPU count each, `common.rs:753,760,1509-1523`). Doc: high = latency-sensitive tasks that miss in-memory caches; low = latency-insensitive. A third `storage_lifecycle_bg_threads` exists (`common.rs:1615`).
- RocksDB env: one shared block cache + `WriteBufferManager` charged to the cache (`rocksdb/src/db_env.rs:106-110`), total `rocksdb_total_memory_size` default 2 GiB (min 256 MiB), memtables 85% (`common.rs:817,1620-1621`); shared write `RateLimiter` for flush/compaction (`KWritesOnly`, default auto-tuned, `rocksdb_max_write_rate_per_second` default 7 GiB/s) (`db_env.rs:114-119`, `common.rs:801,1617`).
- Flush/compaction slots are carved per database: flush share reserved for log-server (2) and metadata-server (1), the rest to partition-store; compaction split ~65% partition-store / ~35% log-server (`types/src/config/mod.rs:101-170`, esp. `:158`). Rationale comment: latency-critical flushes must never queue behind partition-store flush bursts.
- Snapshots/export: one snapshot export per partition at a time (comment `spawn_processor_task.rs:121`, commit-fence channel of 1). Which runtime/thread pool they run on: UNVERIFIED.

## Defaults table (verified in source)

| Knob | Default | Source |
|---|---|---|
| worker.invoker.concurrent_invocations_limit (per node, all partitions) | 24000 (was 1000 per partition pre-1.8) | worker.rs:142 (Default impl), doc :500-507 |
| worker.invoker.memory_limit | 1.5 GiB | worker.rs:148-150 |
| worker.invoker.per_invocation_initial_memory | 32 KiB | worker.rs:452-453 |
| worker.invoker.per_invocation_memory_limit | = largest accepted entry (message-size-limit 32 MiB + framing) | worker.rs:587-603 |
| worker.invoker.inactivity_timeout / abort_timeout | 60 s / 600 s | worker.rs:448-450 |
| worker.invoker.invocation_throttling / action_throttling | none | worker.rs Default |
| invocation_yield_threshold | 2 s | invocation.rs:17 |
| default retry | 500 ms x2.0, cap 60 s, 70 attempts, then pause | invocation.rs:201-241 |
| worker.data_service_memory_limit | 256 MiB | worker.rs:360 |
| worker.self_proposal_queue_memory_limit | 64 MiB per partition | worker.rs:365 |
| ingress.concurrent_api_requests_limit | unlimited | ingress.rs:267 |
| ingestion_api.max_concurrent_streams | 1000 | ingress.rs:83 |
| rocksdb_total_memory_size / memtable ratio | 2 GiB / 0.85 | common.rs:1620-1621 |
| scheduler batch caps | 25 queues, 1000 items per decision (constants) | scheduler.rs:163-165 |
| DRR QUANTUM / entry weights | 1 / new=2, resumed=1 (constants) | vqueue_state.rs:41; entry.rs:190 |

## Summary table

| Aspect | Restate (this commit) |
|---|---|
| Unit of admission | One vqueue entry (invocation) acquiring a compound permit: [exclusive-object lock] + [scope/limit-key concurrency counters] + [node-wide concurrency slot] + [optional start-rate token]. Queue identity = (partition key, scope, limit-key, exclusive?, service, object key for exclusive). HTTP ingress separately counts in-flight requests (semaphore). |
| Weighted? | Mildly. DRR with per-entry weight 2 (new) vs 1 (resumed), constants, not configurable. Concurrency permits are flat 1 per invocation (no cost by size). Memory-by-bytes budget exists for in-flight journal data, but scheduler-time memory admission is `todo!()`. Internal log-append DRR weights cleaner records 10x. |
| Queue or refuse | Invocations: queue (durable, RocksDB-backed inbox; no depth cap found). Ingress HTTP: refuse (429) over `concurrent_api_requests_limit`, default unlimited. Ingress->leader RPC: wait for memory (PushBack). PPM control: refuse (Lossy). Failed attempts with long backoff: yield back to queue (frees permits). |
| Bounded wait | No scheduler-side wait deadline found; waiters are FIFO per resource. Wait is bounded only by invocation timeouts/caller deadlines (UNVERIFIED). Throttling waiters get an estimated retry time (observability, `ThrottlingAcquire::Blocked{estimated_retry_at}`). |
| Per-tenant fairness | Yes: scope + 2-level limit-key give hierarchical concurrency caps via wildcard rules; each (scope, limit-key, service) is a separate DRR queue so tenants do not starve each other under node cap. Caveat: shared handlers of all VOs in a service share one queue. No per-tenant weights or rate limits (only concurrency). |
| Maintenance separation | Per-partition dedicated thread/runtime; storage I/O on RocksDB executor with High/Low priority pools; flush/compaction slots partitioned per DB (log-server/metadata reserved); shared RocksDB memory budget + write rate limiter; cleaner flow cost x10 in the self-proposer DRR. Snapshot thread/pool: UNVERIFIED. |

## Things I could not verify / caveats
- Whether any queue-depth cap or inbox size limit exists outside grep hits (none found).
- Exact run-time location of snapshot export and partition cleaner execution (only the cleaner's proposal-flow cost was read).
- `congestion_control.rs` behaviour (default disabled).
- Bifrost/log-server internals (not in scope).
- Memory admission in scheduler is stubbed; docs describing it as active would be ahead of the code at this commit.


---

# Appendix B: lance notes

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

# Appendix C: others notes

# Admission control in other systems: notes for Omnigraph weighted admission

Method: shallow clones under /tmp/r/<name>/src (HEAD at clone time, 2026-12-02). Paths below are relative to each clone.
SHAs:
- datafusion e53403f058b8a1dab4cb1570d389b1d4ae69c3b4
- duckdb d1621457be7ef9bc09f6ee518d0b1cb3220be921
- ClickHouse 9cb866e0e9a4943f3f20b19c93011a7b6dfca3a7
- postgres dc168a83874fbf5cee4afb76a623e1349a539724
- foundationdb fb585669c4dafb8085d038445ab296f240e08d9c
- tigerbeetle 95e8ea13890517c59d61bac3d621cc304bc8582d
- tokio bc38d827d2c0745120683e5e6a4e7fa2c4d32f98
- tower df06d70dbea345facbffb5881fe8647f53bf424d
- scylladb 2deed9f7a6ded90a546b644ce985cd36f94e1814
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

## 2. DuckDB (source)

- Threads: `threads` setting = "total background threads" (`src/include/duckdb/main/settings.hpp:2865`), global
  only. `TaskScheduler::SetThreads` (`src/parallel/task_scheduler.cpp:423-437`). There are two pools,
  `TaskSchedulerType {REGULAR, ASYNC}` (`src/include/duckdb/common/enums/task_scheduler_type.hpp:14`). The
  `async_threads` setting is "tasks like I/O" (`settings.hpp:531-535`). Pool separation = CPU tasks vs I/O tasks,
  not serving vs maintenance.
- One scheduler per database instance. Each query/pipeline has a `ProducerToken` (`CreateProducer`,
  task_scheduler.cpp:65). Tasks go into a moodycamel `ConcurrentQueue`. Workers dequeue with a
  `ConsumerToken`. Consumers rotate to the next producer after 16 tasks
  (`EXPLICIT_CONSUMER_CONSUMPTION_QUOTA_BEFORE_ROTATE = 16`, `src/parallel/task_scheduler_queue.cpp:20-23`).
  So fairness between concurrent queries is approximate round-robin over producers. It is unweighted and not
  per tenant.
- A task returns `TASK_NOT_FINISHED` and is re-enqueued, so a long task yields between quanta
  (task_scheduler.cpp:171-179, `SchedulerProcessPartialSetting`, :155-158). That is cooperative time slicing.
- Admission: none for queries. Grep for `max_concurrent|concurrent_queries|max_queries` in `src/` returned
  nothing (verified absent). Queries start immediately. The only concurrency limit is the worker count.
- Memory: `max_memory`/`memory_limit` (`settings.hpp:2303`) defaults from system RAM, cgroup-aware
  (`src/main/config.cpp:812-823`). `BufferPool::EvictBlocks` (`src/storage/buffer/buffer_pool.cpp:419-472`)
  unloads (spills) evictable blocks until under the limit. If it cannot, `OutOfMemoryException`
  (buffer_pool.cpp:587,598). So: refuse, after eviction/spill, never wait.
- Lesson: no admission. Tasks are the unit of CPU. Fairness comes from per-query queues plus
  rotation. Memory is a spill-then-fail pool.

## 3. ClickHouse (source, richest design)

Query count (unit = query):
- `ProcessList::insert` (`src/Interpreters/ProcessList.cpp:195-330`). Server `max_concurrent_queries`
  (`src/Core/ServerSettings.cpp:575`), plus `max_concurrent_insert_queries` (:590) and
  `max_concurrent_select_queries` (:600). Flat count, not weighted.
- Queue vs refuse: when the server limit is reached, wait on a condvar for `queue_max_wait_ms`
  (`Settings.cpp:570`, default 0), then throw `TOO_MANY_SIMULTANEOUS_QUERIES` (ProcessList.cpp:250-259).
  Default 0 = refuse at once. The wait is bounded. The per-user and all-users checks always refuse and never
  queue (:295-330).
- `max_concurrent_queries_for_user` / `_for_all_users` (`Settings.cpp:2958`, ProcessList.cpp:295-330): per-user
  count caps with immediate reject. This is the per-tenant control. It is a cap, not a share.
- Exempt queries (`is_unlimited_query`, :195) so operators can still get in. Comment at :277-293 describes
  keeping headroom for DBAs.

CPU threads (unit = thread slot, weighted by per-query demand):
- `max_threads` = per-query thread request (`Settings.cpp:431`). Server-wide `ConcurrencyControl`
  (`src/Common/ConcurrencyControl.{h,cpp}`) hands out CPU slots, capped by
  `concurrent_threads_soft_limit_num` or `_ratio_to_cores` (`Context.cpp:3178-3190`). Slot lifecycle
  free -> granted -> acquired (`ConcurrencyControl.h:21-24`).
- `allocate(min, max)` grants exactly `min` slots unconditionally, then fills toward `max` from free capacity
  (.h:26-31). Every query therefore keeps at least its min (one thread), which prevents starvation.
  Because `min` is unconditional, the "round_robin" scheduler can oversubscribe (.h:49-51).
- Three schedulers (.h:46-59): `round_robin`; `fair_round_robin` (min slots are non-competing, so no
  oversubscription); `max_min_fair` (a released slot goes to the allocation with the fewest slots).
  Default `concurrent_threads_scheduler = max_min_fair` (`ServerSettings.cpp:1084`). So this is max-min fairness
  across queries, with the ceiling as a mutable demand signal (`setMax`).
- Non-blocking: nothing waits. A query that gets fewer slots runs with fewer threads
  ("delayed" counters, ConcurrencyControl.cpp:44-57).

Workload scheduling (`CREATE WORKLOAD` / `CREATE RESOURCE`; `src/Common/Scheduler/`):
- Per-workload settings (`WorkloadSettings.h:20-75`): `weight`, `priority`, `precedence` among siblings;
  `max_bytes_per_second`, `max_cpus`, `max_queries_per_second`; `max_io_requests`, `max_bytes_inflight`,
  `max_concurrent_threads`, `max_concurrent_queries`, `max_waiting_queries`, `max_memory`,
  `max_memory_before_spill` (soft spill threshold) and `scheduler = fifo|fair|las|priority`.
- Time-shared nodes: `FairPolicy`, `PriorityPolicy`, `SemaphoreConstraint`, `ThrottlerConstraint`
  (`Nodes/TimeShared/`). Space-shared nodes (memory): `FairAllocation`, `PrecedenceAllocation`,
  `AllocationLimit`, `AllocationQueue` (`Nodes/SpaceShared/`).
- Admission: `ProcessList` takes a `QuerySlot` and a `MemoryReservation` through the workload classifier
  (ProcessList.cpp:200-245), both under one deadline `workload_admission_timeout_ms`
  (`Settings.cpp:9436`; 0 = unbounded; `max_waiting_queries` rejects at once when the wait queue is full).
  Memory admission uses `reserve_memory` and `min_bytes_to_spill`. A memory admission can evict (kill)
  other queries (ProcessList.cpp:201-203). The code comments say a combined slot-plus-memory admission is
  planned, because the two sequential waits can reserve memory for a query that is then rejected.
- Per-query `workload` and `weight` settings (`Settings.cpp:9409-9415`). Weight applies only under the `fair`
  scheduler. Default scheduler is `fifo`.
- CPU preemption: `CPULeaseAllocation.h:28-31` shows quantum 10 ms and a 1 s preemption timeout after which a
  preempted thread must exit. CPU is leased in quanta and can be taken back.

Background vs serving:
- Separate pools. `background_pool_size = 16` (`ServerSettings.cpp:1093`) and
  `background_merges_mutations_concurrency_ratio = 2` (:1118; "possible because background operations could be
  suspended and postponed ... to give small merges more execution priority"). Also `background_move_pool_size`
  (:1140), `background_schedule_pool_size` (:1144).
- `MergeTreeBackgroundExecutor` (`src/Storages/MergeTree/MergeTreeBackgroundExecutor.h:296`) picks round-robin
  or priority queue (.h:106-162, 284-287). Tasks are stepwise and can be suspended.
- `merge_workload` and `mutation_workload` (`ServerSettings.cpp:1341,1347`) put merges and mutations into a
  workload, so they are weighted against queries by the same scheduler.
- Memory: `max_server_memory_usage` (:449) is a global tracker (a hard stop, throw
  `MEMORY_LIMIT_EXCEEDED`). With workloads, a `MEMORY RESERVATION` resource can make it an admission
  budget (:1385).
- Lesson: three layers. (1) flat count, queue with bounded wait or reject. (2) a CPU slot allocator with
  guaranteed min and max-min fairness. (3) optional hierarchical weighted workloads, with one deadline for the
  combined wait. Background work gets its own pool and its own workload name.

## 4. PostgreSQL (source)

- `max_connections` is a hard slot count. A new backend past it gets "sorry, too many clients already"
  (`src/backend/storage/lmgr/proc.c:459`, `src/backend/tcop/backend_startup.c:357`). Refuse, no queue
  (poolers like PgBouncer queue outside the server). Unit = connection.
- Vacuum cost budget (unit = abstract cost points): `vacuum_cost_page_hit/miss/dirty`,
  `vacuum_cost_limit`, `vacuum_cost_delay` (`guc_parameters.dat:3356-3389`). `vacuum_delay_point`
  (`src/backend/commands/vacuum.c:2504-2580`) accumulates `VacuumCostBalance`. At `>= vacuum_cost_limit` it
  sleeps `vacuum_cost_delay * balance/limit`, capped at 4x delay (:2567-2576). The delay is not applied while
  locks are held (:2513). So maintenance throttles itself, in-process, by cost.
- Autovacuum shares one budget: `AutoVacuumUpdateCostLimit`
  (`src/backend/postmaster/autovacuum.c:1746-1781`) sets each worker's limit to
  `cost_limit / nworkers_for_balance`. More workers do not mean more total I/O. Workers with per-table
  cost storage params are excluded from balancing (:1767). `autovacuum_max_workers` bounds the count
  (`guc_parameters.dat:173`). Autovacuum has its own, separate cost parameters (`:207,217`).
- Parallel workers (unit = worker process, best effort): `RegisterDynamicBackgroundWorker`
  (`bgworker.c:1085-1110`) counts `parallel_register_count - parallel_terminate_count` and returns false
  when `>= max_parallel_workers`. It never waits. `LaunchParallelWorkers`
  (`src/backend/access/transam/parallel.c:579-648`) counts the successes into `nworkers_launched`. After the
  first failure it skips the rest. The leader proceeds with fewer. For index builds
  (`nbtsort.c:1586-1587`), zero launched means a serial build. So the request is a maximum, the grant is a
  minimum-viable best effort, and zero is legal.
- Planner side: `plan_create_index_workers` (`src/backend/optimizer/plan/planner.c:7274-7392`) caps by
  `max_parallel_maintenance_workers` (:7363) and trims workers until each participant has at least 32 MB of
  `maintenance_work_mem` (:7381-7392).
- Memory is per operation, not pooled. `work_mem` is per sort/hash node. `maintenance_work_mem` (default
  64 MB, `guc_parameters.dat:1978`) is for VACUUM and CREATE INDEX. A query's use is the sum over its nodes. So
  there is no admission against total memory (a well-known weakness). `autovacuum_work_mem` overrides for
  autovacuum (:286).
- Lesson: maintenance gets its own knobs (memory, cost budget, worker count) separate from serving, and
  a shared total cost budget is divided among active workers. Parallel grants are best-effort.

## 5. FoundationDB and TigerBeetle

FoundationDB (source)
- Unit = transaction start (GRV request, weighted by `transactionCount`). Three priorities: system
  (IMMEDIATE), default, batch. Three queues in the GRV proxy (`fdbserver/grvproxy/GrvProxyServer.cpp:1001-1003`).
- Release order: system queue, then default, then batch (:1086-1091). System ignores the rate limits. Batch is
  gated by `batchRateInfo.canStart`, default and batch by `normalRateInfo.canStart` (:1099-1104).
- Ratekeeper computes two TPS limits, `normalLimits` and `batchLimits`
  (`fdbserver/ratekeeper/Ratekeeper.cpp:549-560`, replies :380-381). The batch limit uses lower targets:
  `TARGET_BYTES_PER_STORAGE_SERVER_BATCH = 750e6` vs `1000e6` for default (`fdbserver/core/ServerKnobs.cpp:1085,1089`).
  So batch is throttled first as storage queues grow, by design.
- Refusal (never silent queueing forever): batch requests are rejected at enqueue with
  `batch_transaction_throttled` when the batch rate is `<= 1/#proxies` (GrvProxyServer.cpp:673-677). Queue cap
  `START_TRANSACTION_MAX_QUEUE_SIZE = 1e6` (ServerKnobs.cpp:860): over it, a new batch request is dropped. A new
  default request drops a queued batch request. A new system request drops batch first, then default
  (:600-633). Dropped requests get `grv_proxy_memory_limit_exceeded` (:511). Clients can set
  `maxGrvQueueDelayMS` and get `transaction_grv_queue_rejected` when the estimated queue delay exceeds it
  (:545-577). That is a client-chosen bounded wait.
- Per-tenant fairness: transaction tags. `TagThrottler` (`ratekeeper/TagThrottler.{h,cpp}`) keeps manual
  and auto throttles per tag and priority (`RkTagThrottleCollection`). Rates go to clients. Error
  `tag_throttled` (`flow/include/flow/error_definitions.h:132`). Auto-throttling picks the busiest tags on
  overloaded storage servers (TagThrottler.cpp:149-150). Enforcement detail (client-side delay) UNVERIFIED in depth.
- Separation: the control signal is storage and log queue depth, so background work (data movement,
  backup/batch jobs) is expected to use batch priority.

TigerBeetle (source, brief)
- Static capacity in comptime config. `clients_max` (`src/config.zig:154,228`: 64 default),
  `pipeline_prepare_queue_max = 8` (:155). `pipeline_request_queue_max = (clients_max + 1) - prepare_queue_max`
  (`src/constants.zig:260`). Each client has one request in flight, so the queue cannot exceed client count
  (`src/vsr/replica.zig:12156-12172`; the comment says the request queue "guards against clients starving one
  another").
- Back-pressure: a fixed ring buffer. Beyond the limit, requests are not accepted. Clients are evicted
  with an eviction message (`replica.zig:6049-6081`). Unit = a batch of operations in one message. No weights,
  no per-tenant share. Maintenance (LSM compaction) is interleaved on a fixed per-op schedule and not a
  competing pool.
- Lesson: capacity is a compile-time constant, so there is no overload path to design.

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
  that wastes idle capacity and adds tail latency through throttling). ClickHouse's `min` slots plus
  `max_min_fair` and Scylla's shares are in-process versions of the request model.

## 8. Scylla and Elasticsearch

ScyllaDB (source)
- Seastar scheduling groups with shares, created in `main.cc:1042-1048,1314-1326`: `statement` 1000 (in a user
  supergroup), `compaction` 1000, `memtable` 1000, `commitlog` 1000, `gossip` 1000, `maintenance` 200 and
  `streaming` 200 (under a maintenance supergroup), `maintenance_compaction` 200, `memtable_to_cache` 200,
  `background_reclaim` 50. The unit is CPU time share per shard. It is work-conserving, as in the k8s request model.
- Backlog controller (`backlog_controller.hh`): "Goal is to consume the backlog as fast as we can, but not so
  fast that we steal all the CPU from incoming requests" and keep the backlog's first derivative near 0. It
  is a piecewise-linear map from backlog to shares. `compaction_controller` points:
  `{0 -> 50, 1.5 -> 100, 30 -> max shares}` (:128-146). `flush_controller` maps dirty-memory fraction to
  shares `{0->0, soft->10, mid->200, hard->1000}` (:116-126). The controller runs on a timer (`adjust`).
  So background share is derived from a measured debt, not set statically. A static override exists (`_static_shares`).
- Load shedding: `max_concurrent_requests_per_shard` (`db/config.cc:1649`, default unlimited). Past it,
  requests are shed. Alternator returns `request_limit_exceeded` (`alternator/server.cc:795-800`). Flat count,
  refuse.
- UNVERIFIED: per-service-level shares (workload prioritization) and `reader_concurrency_semaphore`
  (memory and count admission with timeouts). The files were not found in this partial tree.

Elasticsearch (docs: https://www.elastic.co/docs/reference/elasticsearch/configuration-reference/thread-pool-settings)
- Fixed pools with bounded queues reject when full ("If a bounded queue is full then it will reject further
  work", i.e. `es_rejected_execution_exception`, HTTP 429). Unit = task (a shard-level request).
  `search`: size `int(procs*3/2)+1`, queue `1000*size`. `write`: size = procs, queue `max(10000, procs*750)`.
  `get` queue 1000. `analyze`: 1 thread, queue 16. `search_throttled`: 1 thread, queue 100.
- Scaling pools have unbounded queues (merge, flush, refresh, snapshot). `merge` max threads = procs.
  `force_merge`: fixed, size `max(1, procs/8)`, queue unbounded.
- Flat, not weighted. No per-tenant fairness in the pool (index-level or tenant-level limits are elsewhere,
  UNVERIFIED). Maintenance is separate pools (merge, flush, force_merge, snapshot), so it cannot take
  search threads, but it shares CPU and I/O at the OS level.

## Cross-cutting observations for Omnigraph

1. Weighted unit choice: permits proportional to cost (bytes or a cost estimate) gives a weighted
   semaphore (tokio `acquire_many`; ClickHouse `reserve_memory`; FDB `transactionCount`). Flat counts are the
   common default, but memory-style weighted admission is where the systems that care about overload end up.
2. Refuse vs wait: the mature designs bound the wait (ClickHouse `queue_max_wait_ms`,
   `workload_admission_timeout_ms`, `max_waiting_queries`; FDB `maxGrvQueueDelayMS`) and refuse on queue
   cap with priority-aware dropping (FDB drops batch before default before system). Pure unbounded wait is
   the failure mode in `tower::ConcurrencyLimit` and `spawn_blocking`.
3. Guaranteed minimum: ClickHouse always grants `min` slots (starvation-free) and offers a no-oversubscription
   variant. Postgres parallel grants can be zero and the work still proceeds serially. Both avoid deadlock
   by making the extra capacity optional.
4. Background work: separate pool or group with a derived or divided budget (Postgres cost budget split among
   workers; Scylla backlog controller; ClickHouse merge pools plus `merge_workload`; FDB batch priority).
   Static caps alone (ES pools, `background_pool_size`) are the weakest form.
5. Per-tenant fairness appears only in ClickHouse (per-user caps, workloads), FDB (tag throttling), and
   Scylla (UNVERIFIED service levels). DataFusion, DuckDB, Postgres, tokio and ES have none inside the engine.

## Summary table

| system | unit | weighted | queue / refuse (+ bounded wait) | per-tenant fairness | maintenance separation |
|---|---|---|---|---|---|
| DataFusion | bytes (MemoryReservation); partitions per query (plan-time) | bytes only; no query weights | refuse (`try_grow` error, caller spills or fails); no queue, no query admission (verified absent) | none; FairSpill is among spillable operators only | none; embedder's job |
| DuckDB | task (CPU quantum); bytes for memory | no (round-robin over per-query producers, rotate every 16 tasks) | no admission (verified absent); memory: spill then OOM error | none (per query only) | REGULAR vs ASYNC (I/O) pools; no maintenance class |
| ClickHouse | query; CPU thread slot; bytes (reservation) | yes: workload weight/priority, fair scheduler, `weight` per query, memory reservation | queue with bounded wait (`queue_max_wait_ms`, `workload_admission_timeout_ms`), else `TOO_MANY_SIMULTANEOUS_QUERIES`; `max_waiting_queries` | yes: `max_concurrent_queries_for_user`, workloads, max-min fair slots | yes: `background_pool_size`, merge ratio, `merge_workload`/`mutation_workload` |
| Postgres | connection; worker process; cost points (vacuum); memory per node | cost points for vacuum, divided by active workers | connections: refuse; parallel workers: best-effort fewer or zero, never wait; vacuum: sleeps | none in engine (pooler/roles outside) | yes: autovacuum workers + shared cost budget, `maintenance_work_mem`, `max_parallel_maintenance_workers` |
| FoundationDB | transaction start (by `transactionCount`) | priority classes + rate per class; tag rates | queue per priority, reject: `batch_transaction_throttled`, `grv_proxy_memory_limit_exceeded`, `transaction_grv_queue_rejected` (client `maxGrvQueueDelayMS`) | yes: tag throttling (manual and auto), `tag_throttled` (enforcement detail UNVERIFIED) | via batch priority, throttled first (lower storage/log targets) |
| TigerBeetle | client request batch | no | fixed ring buffer at comptime capacity; evict beyond | per-client single in-flight request | compaction scheduled inline, not a competing pool |
| tokio / tower | permit (any n) / request / blocking task | yes: `acquire_many` (fair FIFO) / flat | semaphore: FIFO wait, no timeout built in; `load_shed`: refuse; `spawn_blocking`: unbounded queue | none | separate runtimes/pools by convention |
| Kubernetes | CPU millicores | requests = weights; limits = quota | limits throttle (no queue/refuse) | per container/namespace | requests give guaranteed floor |
| Scylla | CPU shares per scheduling group; request count | yes: shares, backlog-derived | `max_concurrent_requests_per_shard` sheds (refuse) | service-level shares UNVERIFIED | yes: compaction/streaming/maintenance groups + backlog controller |
| Elasticsearch | task per thread pool | no | bounded queues, 429 rejection; scaling pools unbounded | none in pool (UNVERIFIED elsewhere) | separate pools: merge, flush, force_merge, snapshot |
