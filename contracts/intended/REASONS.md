# Intended differences from main

`contracts/` holds what the original code on `main` does, captured by running it, and
it is never edited. When the rewrite differs from `main` on purpose, the file the
rewrite should produce goes here under the same relative path, and this page says why.
The contract check compares against the file here when one exists, and counts how many
files it did that for.

| File | Difference | Why |
|---|---|---|
| `db/state.db.sql` | Schema version 36: two lineage columns on `sessions`, two indexes, ten triggers that keep them current. | Listing sessions ran a recursive query over every session (3.94 ms for 20 of 2,000). With the lineage kept on write it is one indexed read (0.89 ms). A version 35 database is migrated on open. |
| `home/layout.txt` | No gateway daemon files after a one-shot `hermes -z`. | `main` starts a background gateway for a one-shot and spends about 7 of its 9 seconds doing it. Nothing the user sees from a one-shot depends on that gateway. |
