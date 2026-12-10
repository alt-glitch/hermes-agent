# Invariants checked by the formal models

Every row is one invariant: the model that checks it (`formal/<model>/`), the bug-class ids it
encodes (reports in the rewrite notes, `bugclasses/*.md`), the verdict on the OLD design (TLC
counterexample reproduced on the real baseline code at 770108ef16, model-only, or holds), the
verdict on the NEW design, and the generative property test that should guard the rewrite's code.
Run all models with `formal/run.sh`.

| Invariant | Model | Bug class | Old design | New design | Property test |
|---|---|---|---|---|---|
