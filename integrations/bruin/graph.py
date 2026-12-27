"""Small fixed-schema graphs, transferred through the public Omnigraph CLI."""

import json
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path


class Refused(RuntimeError):
    """Progress is unsafe or could not be verified."""


def require(condition, message):
    if not condition:
        raise Refused(message)


def text(value):
    require(isinstance(value, str) and value.strip(), "expected nonempty text")
    return value


def encode(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def row(record):
    """Map baseline and image fields to one JSONL row. Missing properties are null."""
    require(
        isinstance(record, dict) and ("type" in record) != ("edge" in record),
        "invalid entity kind",
    )
    tag = "edge" if "edge" in record else "type"
    name, identifier = text(record[tag]), text(record["id"])
    allowed = {tag, "id", "data"}
    if tag == "edge":
        allowed.update(("from", "to"))
        text(record["from"])
        text(record["to"])
    require(set(record) <= allowed, "unknown snapshot fields")
    data = record.get("data", {})
    require(isinstance(data, dict), "invalid properties")
    clean = {**record, "data": {k: v for k, v in data.items() if v is not None}}
    return ("edge" if tag == "edge" else "node", name, identifier), encode(clean)


def image(lines):
    result = {}
    for record in lines:
        key, payload = row(record)
        require(key not in result, "duplicate baseline identity")
        result[key] = payload
    return result


def _payload(key, value):
    kind, name, identifier = key
    fields = {"id": identifier, "data": value["properties"]}
    if kind == "edge":
        require(set(value["endpoints"]) == {"from", "to"}, "invalid edge endpoints")
        fields.update(value["endpoints"], edge=name)
    else:
        require("endpoints" not in value, "unexpected node endpoints")
        fields["type"] = name
    return row(fields)[1]


def apply(before, changes):
    """Apply a whole commit. Do not collapse parallel edges or split delete cascades."""
    result = before.copy()
    seen = set()
    sides = {"insert": {"after"}, "delete": {"before"}, "update": {"before", "after"}}
    for change in changes:
        op, kind = change["op"], change["kind"]
        require(kind in {"node", "edge"} and op in sides, "unsupported change")
        require(change.keys() & {"before", "after"} == sides[op], "incomplete change")
        key = kind, text(change["type"]["name"]), text(change["id"])
        require(key not in seen, "duplicate change identity")
        seen.add(key)

        if op != "insert":
            require(
                result.pop(key, None) == _payload(key, change["before"]),
                "before-image mismatch",
            )
        if op != "delete":
            require(key not in result, "insert collides with existing entity")
            result[key] = _payload(key, change["after"])
    return result


@dataclass(frozen=True)
class Graph:
    target: str
    branch: str = "main"
    graph: str | None = None
    operator_config: str | None = None

    def __post_init__(self):
        require(
            "://" not in text(self.target)
            and (Path(self.target).is_absolute() or "/" not in self.target),
            "use an absolute path or named target",
        )
        if self.operator_config is not None:
            require(
                Path(text(self.operator_config)).is_absolute(),
                "use an absolute operator config path",
            )
        text(self.branch)
        if self.graph is not None:
            text(self.graph)

    def binding(self):
        return asdict(self)


@dataclass(frozen=True)
class Client:
    """A process invocation owns no progress. Reject partial output on every error."""

    max_bytes: int = 16 * 1024 * 1024
    timeout: int = 120
    page_size: int = 8192

    def __post_init__(self):
        require(
            all(
                type(n) is int and n > 0
                for n in (self.max_bytes, self.timeout, self.page_size)
            )
            and self.page_size <= 8192,
            "invalid client limits",
        )

    def call(self, graph, *args):
        command = ["omnigraph", *args, "--json", "--target", graph.target]
        if graph.operator_config is not None:
            command.extend(("--operator-config", graph.operator_config))
        if graph.graph is not None:
            command.extend(("--graph", graph.graph))
        operation = (
            " ".join(args[:2])
            if args[0] in {"changes", "branch", "commit", "schema"}
            else args[0]
        )
        # Keep credentials, cursors, file names and graph data out of Bruin's log.
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            try:
                process = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=errors,
                    timeout=self.timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                raise Refused(
                    f"{operation} exceeded the timeout. Resume the same journal."
                ) from None
            if process.returncode:
                errors.seek(0)
                output.seek(0)
                detail = errors.read(32768) + output.read(32768)
                reason = next(
                    (
                        s
                        for s in (
                            "change_feed_gap",
                            "schema_boundary",
                            "precondition_failed",
                            "branch_not_found",
                            "change_cursor_rejected",
                        )
                        if s.encode() in detail
                    ),
                    "CLI refusal",
                )
                raise Refused(
                    f"{operation} failed ({process.returncode}, {reason}). Resume the same journal."
                )
            require(output.tell() <= self.max_bytes, f"{operation} reply too large")
            output.seek(0)
            reply = json.load(output)
            require(isinstance(reply, dict), "expected an object reply")
            return reply

    def baseline(self, graph, work):
        path = Path(work) / "baseline.jsonl"
        reply = self.call(
            graph, "changes", "baseline", "--branch", graph.branch, "--out", str(path)
        )
        point = {
            "head": text(reply["snapshot_commit_id"]),
            "cursor": text(reply["resume_cursor"]),
        }
        require(path.stat().st_size <= self.max_bytes, "baseline too large")
        with path.open("rb") as data:
            return point, image(json.loads(line) for line in data)

    def poll(self, graph, point):
        page = self.call(
            graph,
            "changes",
            "poll",
            "--cursor",
            text(point["cursor"]),
            "--branch",
            graph.branch,
            "--max-commits",
            "1",
            "--limit",
            str(self.page_size),
        )
        require(
            "next_page_token" not in page and type(page.get("caught_up")) is bool,
            "poll ended inside a commit",
        )
        cursor, blocks = text(page["cursor"]), page["blocks"]
        require(
            isinstance(blocks, list) and len(blocks) <= 1,
            "server did not respect max_commits",
        )
        if not blocks:
            require(
                page["caught_up"] and cursor == point["cursor"],
                "progress without a commit",
            )
            return None, point, True
        block = blocks[0]
        cause = block["cause"]
        head = text(cause["graph_commit_id"])
        require(
            cause.get("parent_commit_id") == point["head"]
            and head != point["head"]
            and cursor != point["cursor"],
            "noncontiguous first-parent history",
        )
        require(isinstance(block["changes"], list), "missing change list")
        return block, {"head": head, "cursor": cursor}, page["caught_up"]
