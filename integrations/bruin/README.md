# Replicate a small graph with Bruin

The [Python asset](pipeline/assets/replicate.py) copies a full, fixed-schema
Omnigraph branch to a **dedicated, initially empty** Omnigraph branch.
It uses the public CLI for both local graphs and configured HTTP targets.
Run it as a scheduled Bruin job. Each invocation polls a bounded number of
new source commits and exits. No server-side wait or separate broker is required.

This is a reference integration for state replication. A consumer needing
every source commit, its original id or its actor on the destination needs
a different delivery contract. Equal images can advance the checkpoint
without publishing a destination commit.

## Try it locally

From this directory, use a POSIX worker with Python 3.11 or later, Bruin,
and the `omnigraph` CLI from this revision on `PATH`. For served graphs use
a server that also supports [the feed commit limit](../../docs/user/branching/changes.md).
The asset uses only the Python standard library.

```bash
set -eu
work="$(mktemp -d)"
omnigraph init "$work/source" --schema graph.pg
omnigraph init "$work/destination" --schema graph.pg

export OMNIGRAPH_REPLICA_CONFIG="$work/replica.toml"
cat > "$OMNIGRAPH_REPLICA_CONFIG" <<EOF
journal = "$work/replica.sqlite"
schema = "$PWD/graph.pg"
clear = "$PWD/clear.gq"
[source]
target = "$work/source"
[destination]
target = "$work/destination"
EOF

bruin run --config-file "$PWD/bruin.example.yml" ./pipeline
cat > "$work/person.jsonl" <<'EOF'
{"type":"Person","id":"ada","data":{"slug":"ada","number":1,"population":2,"time":"2026-01-01T00:00:00.123","value":0.125}}
EOF
omnigraph load --target "$work/source" --mode append --data "$work/person.jsonl"
bruin run --config-file "$PWD/bruin.example.yml" ./pipeline
omnigraph changes baseline --target "$work/destination" --out "$work/result.jsonl" --json
cat "$work/result.jsonl"
```

The second run should report one new source commit. The exported snapshot
should contain Ada. Run the job again with the same journal to check that
there is nothing more to deliver.

## Configure a job

* Copy [replica.example.toml](replica.example.toml) outside the checkout.
  Use absolute local target paths or named targets and graph ids. Each
  endpoint can also set `operator_config` to an absolute path. Provision
  CLI authentication on the worker. Keep credentials out of the TOML file.
  Resolve `schema` and `clear` relative to the config file or use absolute paths.
* Set `OMNIGRAPH_REPLICA_CONFIG` to the absolute path. Assign one durable
  **local** journal and a private directory to this replication. Use one
  worker with one stable routing configuration. The file lock excludes
  dispatchers sharing that file on this host. It cannot fence other
  machines or independently writable clones of a graph.
* Grant the worker read access to the source and access to inspect the
  destination, create and delete private staging branches, change their
  data, prepare merges and publish proposals. Reserve the destination branch
  and its `replica-<uuid>` staging names for this worker. Drain workers and
  outstanding CLI requests before changing the writer or the routing.
* Both graphs must already have the same [schema](graph.pg). A different
  schema needs a matching [clear query](clear.gq) that empties all managed
  types and tests for its data types. This example covers ordinary JSON
  properties, directed edges and parallel edge ids. It does not transfer
  blobs, apply schema changes, filter operations or resolve concurrent edits.
* Each changed image is cleared and reloaded on a private branch. Only
  types present in a load are overwritten, so the clear also handles an
  entire type disappearing. Each image and commit must fit in memory,
  local scratch space and a single supported load. `max_bytes` checks each
  materialized CLI reply, baseline and load file. The CLI may write a
  larger temporary file before that check. Engine limits still apply.
  A smaller `page_size` changes feed transport only.

## Recovery

1. Store the [baseline](../../docs/user/branching/changes.md) and its resume
   cursor together in SQLite. For each subsequent commit check its parent
   and every before-image, then advance the stored image and source cursor
   in one transaction. A cursor alone keeps no history alive.
2. Verify the staged image and the unpublished merge's parents and full
   effect. Record the proposal id before publishing. Recheck the saved
   destination cursor after preparing the proposal. A replacement branch
   can inherit exactly the same head.
3. Verify the target's resulting commit, cursor and complete image before
   advancing `delivered` in the journal. On restart, reconcile pending work
   before contacting the source. A lost reply is resolved by observing
   the recorded id or retrying that same proposal. If the source is down,
   pending delivery can still finish. The job reports the source error when
   it tries to fetch new work.

Retry a failed job with its original journal. A poll budget failure leaves
a durable prefix. The reported count covers newly consumed feed commits,
excluding baseline and recovery. If source history expired or the source
branch was replaced, inspect the source first. To explicitly accept its
current state, run `python3 replica.py "$OMNIGRAPH_REPLICA_CONFIG" --rebaseline`.
This can skip intervening history. It refuses pending work and destination
drift. On an expired proposal, target mismatch or changed schema, stop and
reconcile the original journal and target before continuing. Never delete
a journal to clear an error. A killed process can leave private scratch
files, an unpublished proposal or a staging branch for inspection.

## Verify

```bash
python3 -m unittest discover -s tests -v
bruin validate --config-file "$PWD/bruin.example.yml" ./pipeline
python3 tests/pipeline.py -v
```

The tests use temporary local graphs. They exercise process loss, branch
recreation, a retention gap, interrupted pagination, deletes and restarts.
