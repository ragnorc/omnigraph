# Lance 15 endpoint column experiment

This is an isolated dataset probe for [RFC #884](https://github.com/ModernRelay/omnigraph/pull/884). It uses the pinned Lance crates and a synthetic local fixture. No prototype is compiled into Omnigraph.

With Rust, Cargo and protoc installed, run in this directory.

```sh
cargo run --locked -- "$(mktemp -d)/fixture.lance"
```

[Captured output](output.txt) · [Probe](probe.rs)

Each variant adds one new column to four existing fragments with one deleted row. The original source column has a BTREE. The fixture uses unique string addresses to exercise keyed merge-insert and a separate detached append to expose the ambiguity of an address shared by two types. The numeric value 79 stands for an accepted type and 9999 for a type outside the hypothetical schema. Lance has no knowledge of this domain.

- Both variants preserve the original files, fragment IDs, row IDs and deletion metadata. The test reopens the detached version and compares the indexed query with an index-disabled scan.
- A nullable tag admits a missing value on append and on insertion through merge-insert. A required tag rejects both. Update-only operations on an unrelated column keep the tag in both variants. The index flag requests or disables use of an index for merge-insert. It does not assert which join the optimizer picked.
- Both variants accept a well-typed number outside the logical domain. Omnigraph must verify membership and endpoint existence. The raw append control is for this disposable fixture only.

The experiment never attempts a graph publication. It does not measure large-scale migration cost, file cleanup on failed commits, recovery, authorization or mixed-version behavior.
