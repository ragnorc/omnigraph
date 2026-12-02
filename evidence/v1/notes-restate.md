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
