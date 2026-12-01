# Evidence for the Lean harness pull request

Captured terminal output for `gq3/lean-harness`, embedded in its pull request.
Delete this branch after review.

- `lean-harness/proofs.png`, `proofs.txt`: the Lean package built from a cold
  start with warnings as failures, the audit, the wire-schema pin and the
  oracle's linkage.
- `lean-harness/law.png`, `law.txt`: the engine-versus-reference laws with the
  Lean oracle as a third answer, the witnesses, and the pins.
- `lean-harness/binding.png`, `binding.txt`: the binding table's proofs, the
  binding law with the Lean oracle at the gate and nightly breadths and
  without an oracle, the open disagreements by kind, and the three `hunt:`
  tests failing as their notes say.
- `lean-harness/binding-before-shared-binder.png`, `.txt`, `known-before.tsv`:
  the binding law and its 95 known lines (2,522 cells) before the rebase, and
  the first run on the shared binder, which cleared 2,520 cells and showed the
  reference now refusing the two undeclared-argument cells the engine did.
- `lean-harness/binding-after-shared-binder.png`, `.txt`, `known-after.tsv`:
  after the binder fix (`0a5cffa3`): the bless run dropping every line, the
  Lean build, and every law with the oracle at both breadths.
