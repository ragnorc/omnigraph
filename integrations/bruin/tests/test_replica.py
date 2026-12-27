"""Integration tests on fresh, isolated graphs. Use the CLI built from this checkout."""

import os
import signal
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from graph import Client, Graph, Refused, apply, encode, image
from replica import Replica, journal, restore

ROOT = Path(__file__).resolve().parents[1]


def person(name, number=1, note=None):
    return {
        "type": "Person",
        "id": name,
        "data": {
            "slug": name,
            "number": number,
            "population": 2**64 - 1,
            "note": note,
            "time": "2026-01-01T00:00:00.123",
            "value": 0.125,
        },
    }


def sample():
    return [
        person("é", -(2**63)),
        person("e\u0301", 2**63 - 1, "x\u2028y"),
        {
            "edge": "Knows",
            "id": "é",
            "from": "é",
            "to": "e\u0301",
            "data": {"role": "friend"},
        },
        {"edge": "Knows", "id": "two", "from": "é", "to": "e\u0301", "data": {}},
    ]


class Delivery(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        env = {k: v for k, v in os.environ.items() if not k.startswith("OMNIGRAPH_")}
        env["OMNIGRAPH_HOME"] = str(self.work / "home")
        isolated = patch.dict(os.environ, env, clear=True)
        isolated.start()
        self.addCleanup(isolated.stop)
        self.source, self.target = (
            Graph(str(self.work / name)) for name in ("source", "destination")
        )
        self.path = self.work / "state.sqlite"
        self.client = Client(page_size=1)
        for graph in (self.source, self.target):
            subprocess.run(
                ["omnigraph", "init", graph.target, "--schema", str(ROOT / "graph.pg")],
                capture_output=True,
                check=True,
                timeout=60,
            )
        self.schema = (ROOT / "graph.pg").read_text()
        self.clear = (ROOT / "clear.gq").read_text()
        self.replica = Replica(
            self.source, self.target, self.path, self.schema, self.clear, self.client
        )

    def write(self, graph, *records):
        path = self.work / "rows.jsonl"
        path.write_bytes(b"".join(encode(r).encode() + b"\n" for r in records))
        self.client.call(
            graph,
            "load",
            "--branch",
            graph.branch,
            "--data",
            str(path),
            "--mode",
            "append",
        )

    def state(self):
        with journal(self.path) as db:
            return restore(db)

    def verify(self, replica=None):
        replica = replica or self.replica
        state, rows = self.state()
        self.assertEqual(state["source"], state["delivered"])
        self.assertIsNone(state["stage"])
        self.assertIsNone(state["proposal"])
        for side, graph in [
            ("source", replica.source),
            ("target", replica.destination),
        ]:
            self.assertEqual(
                (state[side], rows), self.client.baseline(graph, self.work)
            )
        return rows

    def test_delivery(self):
        self.write(self.source, *sample())
        self.assertEqual(self.replica.run(), 0)
        self.assertEqual(self.verify(), image(sample()))
        first = self.state()
        self.assertEqual(self.replica.run(), 0)
        self.assertEqual(self.state(), first)
        self.client.call(self.source, "branch", "create", "edit")
        self.client.call(
            self.source,
            "mutate",
            "--branch",
            "edit",
            "-e",
            'query edit() { update Person set { note: "updated" } where slug = "é" }',
        )
        self.client.call(
            self.source,
            "mutate",
            "--branch",
            "edit",
            "-e",
            "query remove() { delete Knows where @id = @id }",
        )
        self.client.call(self.source, "branch", "merge", "edit", "--into", "main")
        self.assertEqual(self.replica.run(), 1)
        self.assertEqual(
            self.verify(), image([person("é", -(2**63), "updated"), sample()[1]])
        )
        self.client.call(self.source, "mutate", "-e", self.clear)
        self.assertEqual(self.replica.run(), 1)
        self.assertEqual(self.verify(), {})
        self.assertEqual(
            self.client.call(self.target, "branch", "list")["branches"], ["main"]
        )

    def test_resume_when_source_is_unavailable(self):
        self.replica.run()
        call = Client.call
        for published in (False, True):
            self.write(self.source, person(str(published)))

            def lose_reply(client, graph, *args, published=published):
                if args[:2] == ("commit", "publish"):
                    if published:
                        call(client, graph, *args)
                    raise Refused("outcome unknown")
                return call(client, graph, *args)

            with (
                patch.object(Client, "call", lose_reply),
                self.assertRaisesRegex(Refused, "outcome unknown"),
            ):
                self.replica.run()
            pending, rows = self.state()
            self.assertNotEqual(pending["source"], pending["delivered"])

            def offline(client, graph, *args):
                if graph == self.source:
                    raise Refused("source unavailable")
                return call(client, graph, *args)

            with (
                patch.object(Client, "call", offline),
                self.assertRaisesRegex(Refused, "source unavailable"),
            ):
                self.replica.run()
            recovered, actual = self.state()
            self.assertEqual(recovered["delivered"], pending["source"])
            self.assertEqual(recovered["target"]["head"], pending["proposal"]["head"])
            self.assertIsNone(recovered["stage"])
            self.assertEqual(actual, rows)
            self.assertEqual(self.replica.run(), 0)
            self.verify()

    def test_prefix(self):
        self.assertEqual(self.replica.run(), 0)
        self.write(self.source, person("first"))
        self.write(self.source, person("second"))
        with self.assertRaisesRegex(Refused, "budget exhausted"):
            self.replica.run(1)
        state, rows = self.state()
        self.assertEqual(state["delivered"], state["source"])
        self.assertEqual(rows, image([person("first")]))
        self.assertEqual(
            (state["target"], rows), self.client.baseline(self.target, self.work)
        )
        self.assertEqual(self.replica.run(1), 1)
        self.assertEqual(len(self.verify()), 2)

    def test_recreate(self):
        for graph in (self.source, self.target):
            self.client.call(graph, "branch", "create", "replicated")
        src, dst = (replace(g, branch="replicated") for g in (self.source, self.target))
        other = Replica(src, dst, self.path, self.schema, self.clear, self.client)
        other.run()
        self.verify(other)
        for side, graph in (("source", src), ("target", dst)):
            original = self.state()
            self.client.call(graph, "branch", "delete", "replicated", "--yes")
            self.client.call(graph, "branch", "create", "replicated")
            new, _ = self.client.baseline(graph, self.work)
            self.assertEqual(new["head"], original[0][side]["head"])
            self.assertNotEqual(new["cursor"], original[0][side]["cursor"])
            with self.assertRaisesRegex(Refused, "changes poll"):
                other.run()
            self.assertEqual(original, self.state())
            if side == "source":
                other.run(rebaseline=True)
                self.verify(other)
            else:
                with self.assertRaisesRegex(Refused, "changes poll"):
                    other.run(rebaseline=True)
                self.assertEqual(original, self.state())

    def _replace_destination(self, operation):
        self.client.call(self.target, "branch", "create", "replicated")
        dst = replace(self.target, branch="replicated")
        replica = Replica(
            self.source, dst, self.path, self.schema, self.clear, self.client
        )
        replica.run()
        before = self.state()[0]
        self.write(self.source, person("changed"))
        call = Client.call
        switched = False

        def replace_branch(client, graph, *args):
            nonlocal switched
            if args[:2] == operation:
                call(client, graph, "branch", "delete", dst.branch, "--yes")
                call(client, graph, "branch", "create", dst.branch)
                new, _ = client.baseline(dst, self.work)
                self.assertEqual(new["head"], before["target"]["head"])
                self.assertNotEqual(new["cursor"], before["target"]["cursor"])
                switched = True
            return call(client, graph, *args)

        with patch.object(Client, "call", replace_branch), self.assertRaises(Refused):
            replica.run()
        self.assertTrue(switched)
        self.assertEqual(self.state()[0]["delivered"], before["delivered"])
        self.assertEqual(self.client.baseline(dst, self.work)[1], {})
        with self.assertRaises(Refused):
            replica.run()
        self.assertEqual(self.client.baseline(dst, self.work)[1], {})

    def test_recreate_before_proposal(self):
        self._replace_destination(("branch", "merge"))

    def test_recreate_before_publication(self):
        self._replace_destination(("commit", "publish"))

    def test_retention_gap(self):
        self.write(self.source, person("first"))
        self.replica.run()
        before = self.state()
        for i in range(3):
            self.write(self.source, person(f"next-{i}"))
        subprocess.run(
            [
                "omnigraph",
                "cleanup",
                "--keep",
                "1",
                "--confirm",
                "--target",
                self.source.target,
            ],
            capture_output=True,
            check=True,
            timeout=60,
        )
        with self.assertRaisesRegex(Refused, "changes poll"):
            self.replica.run()
        self.assertEqual(before, self.state())
        self.assertEqual(self.client.baseline(self.target, self.work)[1], before[1])
        self.replica.run(rebaseline=True)
        self.assertEqual(len(self.verify()), 4)

    def test_exclusion(self):
        self.write(self.source, person("one"))
        self.replica.run()
        original = self.state()
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        other = Replica(
            self.target, self.source, self.path, self.schema, self.clear, self.client
        )
        with self.assertRaisesRegex(Refused, "different replication"):
            other.run()
        with journal(self.path), self.assertRaisesRegex(Refused, "another dispatcher"):
            self.replica.run()
        self.write(self.target, person("foreign"))
        with self.assertRaisesRegex(Refused, "diverged"):
            self.replica.run(rebaseline=True)
        self.assertEqual(original, self.state())
        self.assertEqual(len(self.client.baseline(self.target, self.work)[1]), 2)

    def test_bootstrap_refuses_existing_target_and_different_schema(self):
        self.write(self.target, person("foreign"))
        wrong = Replica(
            self.source,
            self.target,
            self.path,
            self.schema + " ",
            self.clear,
            self.client,
        )
        with self.assertRaisesRegex(Refused, "schema differs"):
            wrong.run()
        with self.assertRaisesRegex(Refused, "must be empty"):
            self.replica.run()
        self.assertEqual(self.state(), (None, {}))
        self.assertEqual(
            self.client.baseline(self.target, self.work)[1], image([person("foreign")])
        )

    def test_interrupted_delivery(self):
        self.replica.run()
        for i, operation in enumerate(
            [
                "branch create",
                "branch merge",
                "publish pending",
                "commit publish",
                "branch delete",
            ]
        ):
            with self.subTest(operation=operation):
                self.write(self.source, person(str(i)))
                before, _ = self.state()
                p = subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        "crash",
                        str(self.work),
                        operation,
                    ],
                    timeout=120,
                    check=False,
                )
                self.assertEqual(p.returncode, -signal.SIGKILL)
                pending, _ = self.state()
                if operation != "branch delete":
                    with self.assertRaisesRegex(Refused, "pending delivery"):
                        self.replica.run(rebaseline=True)
                    self.assertEqual(pending["delivered"], before["delivered"])
                    self.assertNotEqual(pending["delivered"], pending["source"])
                self.replica.run()
                self.verify()
                block, point, caught = self.client.poll(self.target, before["target"])
                self.assertTrue(caught)
                self.assertEqual(len(block["changes"]), 1)
                if pending["proposal"]:
                    self.assertEqual(point["head"], pending["proposal"]["head"])
                self.assertEqual(
                    self.client.call(self.target, "branch", "list")["branches"],
                    ["main"],
                )


def interrupt(work, operation):
    before_call = Client.call

    def fail(self, graph, *args):
        if args[:2] == ("commit", "publish") and operation == "publish pending":
            os.kill(os.getpid(), signal.SIGKILL)
        result = before_call(self, graph, *args)
        if " ".join(args[:2]) == operation:
            os.kill(os.getpid(), signal.SIGKILL)
        return result

    with patch.object(Client, "call", fail):
        Replica(
            Graph(str(work / "source")),
            Graph(str(work / "destination")),
            work / "state.sqlite",
            (ROOT / "graph.pg").read_text(),
            (ROOT / "clear.gq").read_text(),
            Client(page_size=1),
        ).run()
    raise AssertionError("crash point not reached")


class Validation(unittest.TestCase):
    def test_reject_incomplete_pages_and_broken_chains(self):
        point = {"head": "parent", "cursor": "saved"}
        block = {
            "cause": {"graph_commit_id": "next", "parent_commit_id": "parent"},
            "changes": [],
        }
        page = {"caught_up": True, "blocks": [block], "cursor": "new"}
        for bad in [
            {"next_page_token": "more"},
            {"blocks": [block, block]},
            {"blocks": []},
            {"blocks": [{**block, "cause": {"graph_commit_id": "wrong"}}]},
            {"cursor": "saved"},
        ]:
            with (
                self.subTest(bad=bad),
                patch.object(Client, "call", return_value={**page, **bad}),
                self.assertRaises(Refused),
            ):
                Client().poll(Graph("source"), point)
        with patch.object(Client, "call", return_value=page):
            self.assertEqual(
                Client().poll(Graph("source"), point),
                (block, {"head": "next", "cursor": "new"}, True),
            )

    def test_before_images_and_identity(self):
        rows = image([person("one")])
        change = {
            "kind": "node",
            "op": "delete",
            "id": "one",
            "type": {"name": "Person"},
            "before": {"properties": person("one")["data"]},
        }
        self.assertEqual(apply(rows, [change]), {})
        for changes in [
            [change, change],
            [dict(change, id="two")],
            [dict(change, before={"properties": {}})],
            [dict(change, op="update")],
        ]:
            with self.assertRaises(Refused):
                apply(rows, changes)
        self.assertEqual(rows, image([person("one")]))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "crash":
        interrupt(Path(sys.argv[2]), sys.argv[3])
    else:
        unittest.main()
