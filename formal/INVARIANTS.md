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
| `EveryCallAnsweredOnce`: each tool call gets exactly one result, its own, never a stub in place of a real result | `turn_tool_pairing` | AC1, AC8, AC10 | reproduced on real code end to end (Stop during a concurrent tool batch writes "skipped" for a tool that ran and finished); AC10 shape F (mid-round compress drops a real result) reproduced at function level only, no loop caller found | holds | AC1/AC8 Hypothesis state machine over `Transcript` + turn `Phase` with injected stop, error, truncation, invalid tool, save failure: one result per call id in its call's run, "not run" only for calls that never started |
| `ValidPrefixAtExit`: at every turn exit the stored transcript plus a new user row is a valid request | `turn_tool_pairing` | AC8, AC2 | reproduced on real code end to end (failed save of the tool-call row exits with calls unanswered; only the send-time repair hides it) | holds | same machine: after every exit, `valid_successor(stored, user_row)` with no send-time repair pass |
