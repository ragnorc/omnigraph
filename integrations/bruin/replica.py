"""Recoverable one-way delivery from a branch to a dedicated Omnigraph replica."""

import fcntl
import json
import os
import sqlite3
import tempfile
import tomllib
import uuid
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path

from graph import Client, Graph, Refused, apply, encode, require, row, text


@contextmanager
def journal(path):
    """Serialize dispatchers across CLI calls. A SQLite transaction protects each transition."""
    require(path.is_absolute(), "use an absolute journal path on durable local storage")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with lock_path.open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused("another dispatcher holds the journal") from None
        # SQLite's default creation mode inherits the job's umask. A journal
        # contains full row images and both cursors, even on a first run.
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            require(
                os.fstat(descriptor).st_mode & 0o077 == 0, "journal must be private"
            )
        finally:
            os.close(descriptor)
        with closing(sqlite3.connect(path, timeout=5)) as db:
            db.execute("PRAGMA synchronous = FULL")
            db.execute(
                "CREATE TABLE IF NOT EXISTS replication (id INTEGER PRIMARY KEY CHECK (id=1), state TEXT NOT NULL)"
            )
            db.execute("""CREATE TABLE IF NOT EXISTS entities (
                kind TEXT NOT NULL, type_name TEXT NOT NULL, entity_id TEXT NOT NULL,
                payload TEXT NOT NULL, PRIMARY KEY(kind, type_name, entity_id))""")
            yield db


def save(db, state, rows=None):
    with db:
        db.execute("INSERT OR REPLACE INTO replication VALUES(1, ?)", (encode(state),))
        if rows is not None:
            db.execute("DELETE FROM entities")
            db.executemany(
                "INSERT INTO entities VALUES(?,?,?,?)",
                ((*key, value) for key, value in rows.items()),
            )


def restore(db):
    saved = db.execute("SELECT state FROM replication WHERE id=1").fetchone()
    rows = {}
    for kind, name, ident, payload in db.execute("SELECT * FROM entities"):
        key = kind, name, ident
        require(row(json.loads(payload)) == (key, payload), "corrupt staged row")
        rows[key] = payload
    require(saved or not rows, "journal missing for existing rows")
    return (json.loads(saved[0]) if saved else None), rows


class Replica:
    def __init__(self, source, destination, path, schema, clear, client=None):
        require(source != destination, "source and destination must differ")
        self.source = source
        self.destination = destination
        self.path = path
        self.schema = text(schema)
        self.clear = text(clear)
        self.client = Client() if client is None else client
        self.binding = {
            "version": 1,
            "source": source.binding(),
            "destination": destination.binding(),
            "schema": schema,
            "clear": clear,
        }

    def _check_schema(self, graph):
        actual = self.client.call(graph, "schema", "show")["schema_source"]
        require(actual == self.schema, "schema differs from the configured mapping")

    def _retire(self, db, state):
        # The staging namespace belongs exclusively to this journal. Only a
        # recorded branch can be retired, and never while its proposal is pending.
        stage = state["stage"]
        if not stage:
            return
        require(state["proposal"] is None, "a proposal still needs its stage")
        if stage in self.client.call(self.destination, "branch", "list")["branches"]:
            self.client.call(self.destination, "branch", "delete", stage, "--yes")
        state["stage"] = None
        save(db, state)

    def _prepare(self, db, state, current, rows, work):
        target, client = self.destination, self.client
        parent = state["target"]["head"]
        self._retire(db, state)
        stage = "replica-" + uuid.uuid4().hex
        state["stage"] = stage
        save(db, state)
        created = client.call(
            target, "branch", "create", stage, "--from-commit", parent
        )
        require(
            created["name"] == stage and created["from_commit_id"] == parent,
            "wrong fork point",
        )
        if current:
            client.call(target, "mutate", "--branch", stage, "-e", self.clear)
        if rows:
            path = work / "rows.jsonl"
            with path.open("wb") as out:
                for key in sorted(rows, key=lambda k: (k[0] == "edge", k)):
                    out.write(rows[key].encode() + b"\n")
                    require(out.tell() <= client.max_bytes, "replica image too large")
            client.call(
                target,
                "load",
                "--branch",
                stage,
                "--mode",
                "overwrite",
                "--data",
                str(path),
                "--yes",
            )
        staged, actual = client.baseline(replace(target, branch=stage), work)
        require(actual == rows, "stage does not match the complete source image")
        result = client.call(
            target, "branch", "merge", stage, "--into", target.branch, "--as-commit"
        )
        proposal = result["commit"]
        require(
            result["target"] == target.branch
            and result["source"] == stage
            and proposal["published"] is False
            and proposal["parent_commit_id"] == parent
            and proposal["merged_parent_commit_id"] == staged["head"],
            "unexpected proposal parents",
        )
        ident = text(proposal["graph_commit_id"])
        delta = client.call(target, "commit", "changes", ident)
        cause = delta["cause"]
        require(
            "next_page_token" not in delta
            and cause["graph_commit_id"] == ident
            and cause["parent_commit_id"] == parent
            and cause["merged_parent_commit_id"] == staged["head"]
            and apply(current, delta["changes"]) == rows,
            "proposal has a different effect",
        )
        state["proposal"] = {"head": ident, "merged": staged["head"]}
        save(db, state)

    def _deliver(self, db, state, rows, work):
        target, client = self.destination, self.client
        block, terminal, caught = client.poll(target, state["target"])
        require(caught, "unexpected destination history")
        if block is None:
            if not state["proposal"]:
                point, current = client.baseline(target, work)
                require(point == state["target"], "destination moved before staging")
                if current != rows:
                    self._prepare(db, state, current, rows, work)
                    # A same-head replacement before the merge would give the
                    # proposal a valid witness for the wrong branch lifetime.
                    # Check the old cursor after capture. Publication fences
                    # replacements that happen after this check.
                    changed, _, _ = client.poll(target, state["target"])
                    require(changed is None, "destination changed during staging")
            if state["proposal"]:
                proposal = state["proposal"]
                receipt = client.call(target, "commit", "publish", proposal["head"])
                require(
                    receipt["published"] is True
                    and receipt["graph_commit_id"] == proposal["head"]
                    and receipt["parent_commit_id"] == state["target"]["head"]
                    and receipt["merged_parent_commit_id"] == proposal["merged"],
                    "unexpected publication receipt",
                )
                block, terminal, caught = client.poll(target, state["target"])
                require(caught and block is not None, "unconfirmed publication")
        # A previous worker may have published and lost the response.
        if block is not None:
            proposal = state["proposal"]
            require(
                proposal
                and block["cause"]["graph_commit_id"] == proposal["head"]
                and block["cause"]["merged_parent_commit_id"] == proposal["merged"],
                "another writer changed the destination",
            )
        observed, actual = client.baseline(target, work)
        require(
            observed == terminal and actual == rows,
            "destination did not install the expected image",
        )
        state.update(target=observed, delivered=state["source"], proposal=None)
        save(db, state)
        self._retire(db, state)

    def run(self, polls=32, *, rebaseline=False):
        require(type(polls) is int and polls > 0, "poll count must be positive")
        with (
            journal(self.path) as db,
            tempfile.TemporaryDirectory(dir=self.path.parent) as tmp,
        ):
            work = Path(tmp)
            state, rows = restore(db)
            if state:
                require(
                    state["binding"] == self.binding,
                    "journal belongs to a different replication",
                )
            self._check_schema(self.destination)
            if state and state["delivered"] != state["source"]:
                require(
                    not rebaseline,
                    "resume the pending delivery before replacing its source",
                )
                self._deliver(db, state, rows, work)
            if state:
                self._retire(db, state)
                block, _, _ = self.client.poll(self.destination, state["target"])
                require(block is None, "destination has diverged")
            # Pending delivery depends only on the saved image and destination.
            # A source outage must not strand an accepted target publication.
            self._check_schema(self.source)
            if not state or rebaseline:
                point, rows = self.client.baseline(self.source, work)
                target, existing = self.client.baseline(self.destination, work)
                if state:
                    require(
                        state["target"] == target, "destination changed during baseline"
                    )
                else:
                    require(not existing, "initial destination must be empty")
                require(
                    point["cursor"] != target["cursor"],
                    "source resolves to destination",
                )
                state = {
                    "binding": self.binding,
                    "source": point,
                    "target": target,
                    "delivered": None,
                    "stage": None,
                    "proposal": None,
                }
                save(db, state, rows)
                self._deliver(db, state, rows, work)
            for n in range(polls):
                block, point, caught = self.client.poll(self.source, state["source"])
                if block is None:
                    return n
                rows = apply(rows, block["changes"])
                state["source"] = point
                save(db, state, rows)
                self._deliver(db, state, rows, work)
                if caught:
                    return n + 1
            raise Refused(
                "poll budget exhausted with a durable prefix. Resume the same journal."
            )


def run_config(path, *, rebaseline=False):
    with path.open("rb") as file:
        cfg = tomllib.load(file)
    replica = Replica(
        Graph(**cfg.pop("source")),
        Graph(**cfg.pop("destination")),
        Path(cfg.pop("journal")),
        (path.parent / cfg.pop("schema")).read_text(),
        (path.parent / cfg.pop("clear")).read_text(),
        Client(**cfg.pop("limits", {})),
    )
    polls = cfg.pop("polls", 32)
    require(not cfg, "unexpected replication configuration")
    return replica.run(polls, rebaseline=rebaseline)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument(
        "--rebaseline", action="store_true", help="accept a fresh source baseline"
    )
    args = parser.parse_args()
    print("new source commits", run_config(args.config, rebaseline=args.rebaseline))
