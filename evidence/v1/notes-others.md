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
