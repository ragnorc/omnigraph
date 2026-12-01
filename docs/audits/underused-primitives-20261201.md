# Underused Lance, DataFusion and Arrow primitives: maintenance and object storage

Audit run `run-wf-audit-modernrelay-omnigraph-underused-primitives-20261201T1100Z-da1b8c`, 2026-12-01.

- Focus: maintenance and object-store access. This covers `optimize` (compaction and index folds), `index build`, the `cleanup` collector, graph-root removal, and the object-store adapters, clients and sessions. No focus was named. Every area had one audit already, so this run took the area with the most code change since its last audit. Since 2026-11-13, `optimize.rs` changed by about 1,050 lines and `omnigraph-storage` by about 3,000 (native Google Cloud Storage, one S3 construction, the read-through rewrite, every Lance commit on the graph's session).
- Audited commit: ModernRelay/omnigraph `629e7552963d57f5d8a3276ee56998b6533f0a8d` (main, 2026-12-01).
- Pinned libraries: lance 13.0.0 (whole package family), datafusion 54.0.0, arrow 58.4.1, object_store 0.14.2 (Lance side) and 0.13.2 (DataFusion side, built with no cloud features).
- Upstream since the pin: Lance 15.0.0 is the latest stable release (2026-11-30). Lance 16.0.0-beta.6 is the latest beta. object_store 0.14.2 is still the latest. This audit did not assess a bump.
- File references are at the audited commit. `E/` means `crates/omnigraph/src/`.

## Summary

Six candidates were checked on both sides. Four are recorded in the findings queue. None is severe enough to promote to GitHub (priority 0 or 1).

| Rank | Finding ID | What changes | Evidence | Size | Queue slug |
|---|---|---|---|---|---|
| 1 | O-s3-one-configuration | An unbound `s3://` root reads its environment twice, through two readers that disagree. Control objects and Lance table data can go to different endpoints, or sign as different identities. | Reproduced (scratch test) | M | `og-audit-O-s3-one-configuration` |
| 2 | L-cleanup-table-inventory-reads | `cleanup` opens each table at its latest version three times and builds its native-fork inventory twice, serially | Measured (LIST counts) | M, decide first | `og-audit-L-cleanup-table-inventory-reads` |
| 3 | O-delete-prefix-stream | Removing a graph root from a cluster deletes one object per request | Inspected | S | `og-audit-O-delete-prefix-stream` |
| 4 | L-index-dir-listed-delete | `cleanup` lists each swept index directory again and deletes it in its own batch, and leaves its bytes out of `bytes_removed` | Inspected | S | `og-audit-L-index-dir-listed-delete` |

Not recorded: L-vector-trainable-exists (inspection only, one-time cost) and L-scoped-paginated-lister (latent, no caller). See [What could not be verified](#what-could-not-be-verified).

Rechecks of open queue findings from 2026-11-19, at this commit:

- `og-audit-L-pinned-commit-archive-scan`: fixed for graphs at stamp v18 and later by PR #1504 (branch rows in main's catalog). Closed.
- `og-audit-L-branch-control-rereads`: fixed for graphs at stamp v18 and later by PR #1504. Closed.
- `og-audit-L-row-identity-dv-delta`: still holds. The code did not change.
- `og-audit-L-linear-table-commit-residue`: still holds.

Issue #1386 (five small storage items, 2026-11-13): items 2 and 4 are fixed (9575c176 / #1418 and f9562fc1 / #1533). Items 1, 3 and 5 still hold. One evidence comment was added there.

## Method

Two read-only passes read the Omnigraph sources at the audited commit and the upstream crates at the pinned versions:

- Maintenance: compaction, index maintenance and the collector.
- Object-store access: `omnigraph-storage`, the Lance access layer in `omnigraph-core`, and the runtime cache.

Each candidate was then read again on both sides, checked against `docs/dev/lance-fences.md`, the prior reports, the findings queue, and GitHub issues and pull requests. Two candidates were tested on the warm build:

- A scratch integration test in `omnigraph-core` ran both S3 environment readers on one process environment.
- An environment-gated scratch change skipped the collector's second per-table pass. The existing cost test `maintenance::cleanup_sweep_deletes_files_in_one_stream_per_group_issue_1252` then counted the LIST requests with and without that pass.

Both scratch changes were removed after the measurement. Neither is on this branch.

## Library tables

### Lance 13.0.0

| Primitive | Omnigraph status | Where |
|---|---|---|
| `plan_compaction` | Used, with extra tasks for dropped columns. Source budgets are refused (fence "Dropped-column erasure"). | `E/table_store.rs:5188-5235` |
| `CompactionTask::execute` | Used. Tasks now run side by side under `MaintenanceBudget` (#1384, fixed by 3c74e274). Blob tables run one task at a time (fence "Compaction of Blob tables"). | `E/table_store.rs:5299-5390` |
| `compact_files`, `commit_compaction` | Worked around with a detached `Rewrite` (RFC 0067). Deliberate. | `E/table_store.rs:5370-5390` |
| `CompactionOptions::num_threads`, `max_source_*` | Replaced by Omnigraph's table ceilings and `MaintenanceBudget`. Deliberate. | `E/db/omnigraph/optimize.rs:1707-1840` |
| `defer_index_remap`, `IndexRemapper`, fragment-reuse index | Not used. Stable row ids need no remap. | `E/table_store.rs:5345` |
| `create_index_builder().execute_uncommitted` | Used, side by side under the budget (#1385, fixed by fd4d61f6) | `E/table_store.rs:6232-6330` |
| `optimize_indices`, delta segments | Worked around with a whole rebuild. Deliberate (fence "Index segments"). | `E/table_store.rs:3558-3700` |
| `merge_existing_index_segments` | Not used. The subject of RFC PR #1156 (open). | — |
| `unindexed_fragments` | Used for full text. Elsewhere Omnigraph's own `SegmentCoverage` (#1298, open). | `E/db/omnigraph/table_ops.rs:790` |
| `count_rows(None)` | Used; reads metadata only | `E/db/omnigraph/optimize.rs:1767` |
| `count_rows(Some(filter))` | Used as an existence test for vector trainability (not recorded; see below) | `E/db/omnigraph/table_ops.rs:849-859` |
| `cleanup_old_versions`, `CleanupPolicy`, `delete_unverified` | Worked around with Omnigraph's collector. Deliberate (fence "Cleanup"; deny-listed in `forbidden_apis.rs`). | `E/db/omnigraph/collector.rs` |
| `Dataset::version_refs` | Used by every keep policy, as Lance's `retain_n_versions` does | fence "Cleanup" |
| `ObjectStore::remove_dir_all` | Used for swept index directories. On an object store it lists the directory again (finding 4). | `E/db/omnigraph/collector.rs:385-390` |
| `ObjectStore::remove_stream` | Not used, correctly: it deletes one key at a time | — |
| `ObjectStoreRegistry`, provider wrapping | Used: process-wide, plus one registry per scoped, bound or clone handle | `crates/omnigraph-core/src/lance_access.rs:12-17`, `lance_access/scoped.rs`, `bound.rs` |
| `WrappingObjectStore::wrap_paginated` | Used by the clone mount and the counters. Not by the scoped provider (not recorded; see below). | `crates/omnigraph-core/src/lance_access/scoped.rs:109-113` |
| `CommitBuilder` with a session | Used on every engine commit (ff0446ed) | `crates/omnigraph-core/src/lance_commit.rs:57-70` |
| `ObjectStoreParams::aws_credentials`, `build_aws_credential` | Not used. Lance builds its own S3 credentials from the environment (finding 1). | — |
| Auto-cleanup hook | Stale `lance.auto_cleanup.*` keys cleared; every commit skips the hook. Deliberate (fence "Detached commits"). | `E/db/omnigraph/optimize.rs:2129-2220` |
| `prewarm_index`, `calculate_data_stats` | Not used; no case found that needs them | — |

### object_store 0.14.2

| Primitive | Omnigraph status | Where |
|---|---|---|
| `AmazonS3Builder::from_env` | Used for the unbound S3 control client. It reads `AWS_*` names only (finding 1). | `crates/omnigraph-storage/src/lib.rs:3253-3271` |
| `AmazonS3Builder::with_credentials` (one shared `AwsCredentialProvider`) | Not used (finding 1) | — |
| `GoogleCloudStorageBuilder` | Used with the captured `GOOGLE_*` options both clients get. Unprefixed aliases are refused. | `crates/omnigraph-storage/src/gcs.rs:178-197` |
| `RetryConfig` | Used. One construction for every S3 adapter (f9562fc1 / #1533). | `crates/omnigraph-storage/src/lib.rs:3036-3051`, `binding.rs:468-489` |
| `PutMode::Create/Update`, `UpdateVersion` | Used; the re-issue is deliberate (fence "Manifest request resolution") | `crates/omnigraph-storage/src/lib.rs:2097-2160` |
| `delete_stream` (S3 `DeleteObjects`, 1,000 keys; Azure batches of 256) | Used by the collector (be6f89f8 / #1502). Not used by `delete_prefix` (finding 3). | `E/db/omnigraph/collector.rs:422`; `crates/omnigraph-storage/src/lib.rs:2911-2924` |
| `InMemory`, `PrefixStore`, `LocalFileSystem` | Used (the simulated bucket wraps `InMemory`) | `crates/omnigraph-storage/src/simulated_bucket.rs:79-84` |
| `ThrottledStore`, `LimitStore` | Not used; Lance's AIMD throttle and the DST seams cover this | — |

### DataFusion 54.0.0 and Arrow 58.4.1

Maintenance and object-store access use neither directly. The object_store 0.13.2 that DataFusion pulls in has no cloud features, and nothing registers stores with DataFusion, so there is no second client stack.

## Findings

### 1. O-s3-one-configuration: control objects and Lance table data read the S3 environment differently (M)

**Now.** An `s3://` root with no captured binding is the server's path. `omnigraph-server --cluster s3://…` opens the root with `ClusterStore::for_storage_root` (`crates/omnigraph-cluster/src/serve.rs:161, 197`), and each graph through `storage_for_uri_scoped` (`crates/omnigraph-cluster/src/store.rs:316-332`). Two clients then serve one root:

- The control-object client starts from `AmazonS3Builder::from_env()` (`crates/omnigraph-storage/src/lib.rs:3256`). That reads only names that start with `AWS_`. It then adds `AWS_ENDPOINT_URL_S3` or `AWS_ENDPOINT_URL` and `AWS_S3_FORCE_PATH_STYLE`. It signs with object_store's own credential chain: static keys, web identity, container credentials and IMDS. That chain does not read profiles.
- Lance's table client gets no S3 options (`crates/omnigraph-core/src/storage.rs:441-452`: "Local and S3 retain Lance's existing provider defaults"). Lance's S3 provider calls `StorageOptions::with_env_s3` (`lance-io-13.0.0/src/object_store/providers/aws.rs:196-198, 619-629`). That accepts every name object_store's key parser accepts, which includes the unprefixed `ENDPOINT`, `REGION`, `TOKEN`, `BUCKET` and `SKIP_SIGNATURE` (`object_store-0.14.2/src/aws/builder.rs:514-542`). When two spellings of one key are set, the first one the environment walk meets wins. With `AWS_PROFILE` set, it also loads the profile's configuration (`aws.rs:207-211`). It signs with aws-config's `DefaultCredentialsChain` (`aws.rs:459`), which reads profiles, SSO and `credential_process`.

**Reproduced.** A scratch test (below) set `ENDPOINT=http://127.0.0.1:1` and `AWS_REGION=us-east-1`, with no `AWS_ENDPOINT*`. The control reader had no endpoint override, so it addresses AWS. Lance's reader had the endpoint `http://127.0.0.1:1`.

```text
control endpoint=None region=Some("us-east-1"); lance endpoint=Some("http://127.0.0.1:1") region=Some("us-east-1")
```

**Consequences.**

- A stray unprefixed `ENDPOINT` sends table data to one store and the catalog and control objects to another.
- A stray `REGION` can win over `AWS_REGION` for Lance only, depending on the order of the environment.
- On a host with both a profile and an instance role, tables sign with the profile and control objects with the role. Writes succeed until the two identities differ in permissions.
- A profile-only host fails on control objects while table reads work.

**Why this is inconsistent.** The other paths already refuse this. The unbound Azure path refuses unprefixed aliases (`crates/omnigraph-storage/src/lib.rs:4094`). GCS captures one option set for both clients and refuses unprefixed aliases (`gcs.rs:1-21`). The CLI's inline S3 capture refuses unprefixed aliases and requires an explicit endpoint with `AWS_PROFILE` (`crates/omnigraph-cli/src/targets.rs:182, 201-205`; `docs/user/operations/s3-cluster-roots.md:32-38`). The unbound S3 path is the one remaining exception. No fence covers it.

**Upstream primitive.** Build one option set and one credential provider per root, and give them to both clients:

- `AmazonS3Builder::with_credentials` (`object_store-0.14.2/src/aws/builder.rs:932`) for the control client.
- `ObjectStoreParams::aws_credentials` plus `storage_options_accessor` for Lance. Lance uses an explicit provider before its own chain (`lance-io-13.0.0/src/object_store/providers/aws.rs:386-389`). `build_aws_credential` is public (`aws.rs:364`).
- The capture-and-refuse rule `gcs.rs` and the CLI already apply, on the server's path too.

**Gain.** One endpoint, region and identity per root, by construction. Fewer credential chains are built.

**Cost and risk.**

- The shared provider must be one stable `Arc`, because the registry key compares it by pointer (`lance-io-13.0.0/src/object_store.rs:451-453`).
- Choosing one chain changes behavior for operators who rely on a profile for table access. `docs/user/deployment.md:232` says "the standard AWS credential chain", and today there are two.
- Refusing unprefixed aliases at server start is a visible change and needs a release note.

**Evidence.** Reproduced with the scratch test on the warm build. The credential-chain split is code inspection only.

**Size.** M. Kind `bug`, priority 2: wrong placement of data under a stray environment variable, with a workaround (set only `AWS_*` names, or use a captured binding).

Scratch test (`crates/omnigraph-core/tests/scratch_s3_env_split.rs`, removed after the run):

```rust
use object_store::aws::{AmazonS3Builder, AmazonS3ConfigKey};

#[test]
fn control_and_lance_s3_readers_disagree_on_unprefixed_aliases() {
    unsafe {
        for key in ["AWS_ENDPOINT", "AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3", "AWS_REGION", "AWS_DEFAULT_REGION"] {
            std::env::remove_var(key);
        }
        std::env::set_var("AWS_REGION", "us-east-1");
        std::env::set_var("ENDPOINT", "http://127.0.0.1:1");
        std::env::set_var("REGION", "eu-west-1");
    }
    // What s3_bucket_builder starts from; it then adds only AWS_ENDPOINT_URL_S3 / AWS_ENDPOINT_URL.
    let control = AmazonS3Builder::from_env().with_bucket_name("bucket");
    let control_endpoint = control.get_config_value(&AmazonS3ConfigKey::Endpoint);
    // Exactly the call Lance's S3 provider makes before it builds.
    let mut lance_options = lance_io::object_store::StorageOptions(Default::default());
    lance_options.with_env_s3();
    let lance_endpoint = lance_options.as_s3_options().get(&AmazonS3ConfigKey::Endpoint).cloned();
    assert_eq!(control_endpoint, None);
    assert_eq!(lance_endpoint.as_deref(), Some("http://127.0.0.1:1"));
}
```

### 2. L-cleanup-table-inventory-reads: cleanup resolves each table's latest version three times and its fork inventory twice (M, decide first)

**Now.** For every registered table, one `cleanup` run does the following, serially across tables:

1. `prepare_native_fork_reconciliation` opens the table at its latest version (`E/db/omnigraph/optimize.rs:3084`) and builds `native_fork_inventory` (`optimize.rs:2875-2960`). That lists the refs, the retirement archives and the tags, and reads `tree/`.
2. `trace_table` opens the table at its latest version again (`E/db/omnigraph/collector.rs:1479-1483`), captures its tags (`collector.rs:1485-1489`) and lists `_versions/` (`list_manifests`).
3. `auxiliary_native_origins` opens the table at its latest version a third time (`collector.rs:1957`) and builds the whole inventory again through `auxiliary_native_tree_roots` (`optimize.rs:3192-3203`).

Each handle serves only version-independent facts: the store, `branch_location` and the naming scheme. On a graph at stamp v18 or later with no pre-v11 forks, every inventory comes back empty.

**Upstream.** Opening at latest is a LIST of `_versions/` on an ordered store (`lance-table-13.0.0/src/io/commit.rs:574-620`). One handle per table location, held for the run, serves every version-independent fact. Opening at a known version (`DatasetBuilder::with_version`, or the collector's own open at the recorded `omnigraph.last_linear_version`) needs no LIST.

**Measured.** The existing cost test `maintenance::cleanup_sweep_deletes_files_in_one_stream_per_group_issue_1252` counts the LIST requests of the table and `__manifest` stores during `cleanup --keep 1` on the four-table `init_and_load` fixture. An environment-gated scratch change returned early from `auxiliary_native_origins`:

| Run | LIST requests (4 commits) | LIST requests (16 commits) |
|---|---|---|
| Audited commit | 54 | 54 |
| Without step 3 | 38 | 38 |

Step 3 alone is 16 of 54 LISTs, 4 per table, flat in commits. By the code, step 1 costs about the same. The count grows with the number of tables, not with history. `CollectorCost.listings` counts none of these inventory listings, so the collector's own cost report does not show them.

**Why it may be partly deliberate.** The fence "Cleanup" says native tree candidates are frozen before graph capture and must validate before deletion. The second inventory may be meant as that recheck. A safe first step:

- Hold one handle per table location for the run, and drop the extra latest-version opens.
- Keep the second inventory until the fence owners decide whether it is redundant.

**Gain.** About 2 LISTs per table from the opens alone, and about 4 more per table if the second inventory goes. At about 40 ms per LIST in-region on S3, a 50-table graph saves several seconds per `cleanup`, serially.

**Cost and risk.** Low for the handle reuse. Removing the second inventory needs a decision about the recheck, and the DST collector oracle must stay green. The DST storage-cost golden row `Cleanup l.list` moves.

**Evidence.** Measured (LIST counts, local store). The S3 latency is an estimate from the 2026-11-13 report.

**Size.** M. Kind `feature`, priority 3.

### 3. O-delete-prefix-stream: removing a graph root deletes one object per request (S)

**Now.** `ObjectStorageAdapter::delete_prefix` (`crates/omnigraph-storage/src/lib.rs:2911-2924`) lists the root and awaits `store.delete` once for each key. Cluster graph removal calls it for the graph's whole managed root (`crates/omnigraph-cluster/src/store.rs:552-559`, from `deployment/execution.rs`), and lease-directory removal calls it too. A graph root holds every retained version's data, index, transaction and manifest files.

**Upstream.** Feed the listing into `delete_stream`, as the collector now does (`E/db/omnigraph/collector.rs:422`). Unscoped on S3 that becomes `DeleteObjects` with up to 1,000 keys per request (`object_store-0.14.2/src/aws/mod.rs:336-361`). On Azure it is batches of 256. Under a scope, `ScopedObjectStore::delete_stream` (`crates/omnigraph-storage/src/scoped.rs:876-904`) keeps per-key settlement and runs deletes side by side. The stream stays paginated, so memory stays bounded as the comment at `lib.rs:2912` requires.

**Gain.** On unscoped S3, up to 1,000 times fewer DELETE requests. On the scoped path, side-by-side deletes in place of one at a time.

**Cost and risk.** Low. Keep the `graph_root_exists` recheck after the purge and the prefix-marker delete. The local `remove_dir_all` branch does not change.

**Evidence.** Code inspection. No DST golden row covers graph removal; adding one would show the change.

**Size.** S. Kind `feature`, priority 4.

### 4. L-index-dir-listed-delete: swept index directories are listed again, and their bytes are not counted (S)

**Now.** `delete_paths` (`E/db/omnigraph/collector.rs:370-403`) sends every `_indices/<uuid>` entry to `remove_dir_all` and skips its size. On an object store, Lance's `remove_dir_all` does a fresh LIST and its own `delete_stream` for each directory (`lance-io-13.0.0/src/object_store.rs:1520-1552`).

**Why it is redundant.** `plan_orphans` already lists every file of the table with its size (`collector.rs:1585-1626`). For index directories it keeps only the directory key and the summed size. It already maps Blob sidecars to their parent key (`collector.rs:1596-1602`). The same mapping for `_indices/` keys would put the index files into the one `delete_files` stream. Whole-index rebuilds (fence "Index segments") create a new directory for every lagging index on every `optimize`, so index directories are a large share of what `cleanup` removes.

**Second effect.** `bytes_removed` leaves out every removed index directory, swept or orphaned. The orphan directory size is recorded (`collector.rs:1622`) but never added.

**Gain.** One LIST and one delete batch saved per removed index directory. An accurate `bytes_removed`.

**Cost and risk.** On the local filesystem, deleting the files leaves empty directories. Keep `remove_dir_all` for local stores, or remove the empty directory afterwards. A rerun stays idempotent, because the next listing plans what remains.

**Evidence.** Code inspection. A local-store measurement cannot show it, because Lance's local `remove_dir_all` deletes the directory directly and bypasses the counted store. The S3 twin of the issue 1252 cost test, or a DST row, would show it. The maintainers' closing comment on #1252 asked for this as its own issue once measured.

**Size.** S. Kind `feature`, priority 4.

## Deliberate workarounds kept

- No stock `cleanup_old_versions`. Lance 13 does not trace detached manifests (fence "Cleanup").
- Detached `Rewrite` and `CreateIndex` commits in place of `commit_compaction` and `optimize_indices` (RFC 0067, fence "Detached commits").
- Whole index rebuilds in place of delta segments (fence "Index segments"). `merge_existing_index_segments` is the subject of RFC PR #1156.
- Per-task Blob batch sizes and no source budgets in compaction (fences "Compaction of Blob tables" and "Dropped-column erasure").
- Manifest deletes stay one at a time, oldest first (PR #1502).
- The conditional-put re-issue around Lance's commit handler (fence "Manifest request resolution").
- `create_branch` parameters below format 18 (fence "Bound branch create").
- The new GCS adapter mirrors Lance's `gs://` provider. Lance's workload-identity provider is private, so `external_account` files cannot be shared (documented in `docs/user/concepts/storage.md`).

## What could not be verified

- **L-vector-trainable-exists (not recorded).** `vector_column_trainable` (`E/db/omnigraph/table_ops.rs:849-859`) answers "is there one non-null vector" with a filtered `count_rows`, which reads the whole vector column. It runs while a declared vector index is missing: twice in `optimize` (planning, then `stage_build_link`) and once in `index build`. An existence test that stops at the first row would answer the same question. The cost is one-time per vector index (or recurring only while the column holds no vector), and no bytes were measured, so it is not recorded.
- **L-scoped-paginated-lister (not recorded).** `ScopedProvider::new_store` replaces `store.inner` but keeps Lance's `paginated_lister` (`crates/omnigraph-core/src/lance_access/scoped.rs:109-113`). `ObjectStore::read_dir_page` goes to that lister and would bypass the scope (`lance-io-13.0.0/src/object_store/read_dir.rs:103-108`). Nothing Omnigraph calls in Lance 13 reaches `read_dir_page`, so it cannot be reproduced. The clone mount already drops the lister correctly (`lance_access/read_through.rs:74, 106-112`).
- The S3 latency figure in finding 2 and the request savings in findings 3 and 4 are not measured on S3.
- Finding 1's credential-chain split is inspected only. The endpoint split is reproduced.

## Queue and GitHub

| Finding | Queue slug | GitHub |
|---|---|---|
| O-s3-one-configuration | `og-audit-O-s3-one-configuration` | Not promoted (priority 2). No existing issue. |
| L-cleanup-table-inventory-reads | `og-audit-L-cleanup-table-inventory-reads` | Not promoted (priority 3). Related, not covering: #1095, #1380, PR #1404. |
| O-delete-prefix-stream | `og-audit-O-delete-prefix-stream` | Not promoted (priority 4). Related: #1252 (collector only, closed). |
| L-index-dir-listed-delete | `og-audit-L-index-dir-listed-delete` | Not promoted (priority 4). Asked for in the #1252 closing comment. |
| #1386 recheck | — | [Evidence comment on #1386](https://github.com/ModernRelay/omnigraph/issues/1386#issuecomment-7309953013): items 2 and 4 fixed, items 1, 3 and 5 hold |
