"""Layer 1: SQLite stores on the existing on-disk schema. `db` (one writer connection per
file), `records` (typed rows), `sessions` (sessions and messages), `catalog` (conversations as
clients list, read, search, rename, delete and branch them), `admissions` (the request ledger:
each user input admitted once by its request id)."""
