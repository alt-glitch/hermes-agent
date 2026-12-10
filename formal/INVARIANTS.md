# Invariants checked by the formal models

Every row is one invariant: the model that checks it (`formal/<model>/`), the bug-class ids it
encodes (reports in the rewrite notes, `bugclasses/*.md`), the verdict on the OLD design (TLC
counterexample reproduced on the real baseline code at 770108ef16, model-only, or holds), the
verdict on the NEW design, and the generative property test that should guard the rewrite's code.
Run all models with `formal/run.sh`.

| Invariant | Model | Bug class | Old design | New design | Property test |
|---|---|---|---|---|---|
| `NoResurrection`: after a delete, only a create brings `profiles/p` back | `profile_lifecycle` | PP-03 | reproduced on real code (a stale raw writer re-makes the home inside create's window; create then fails for good) | holds | PP-03 Hypothesis state machine over `ProfileStore` (create, delete, rename, bind, write, raw mkdir): `exists(profiles/n)` implies `n`'s latest event is a create |
| `NoStaleWrite`: a profile home holds only its current life's data | `profile_lifecycle` | PP-03, PP-06 | reproduced on real code (a life-1 `MemoryStore.add` lands in life 2's `MEMORY.md`) | holds | same machine: every file under `profiles/n` carries the generation of `n`'s current life |
