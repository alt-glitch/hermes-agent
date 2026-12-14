#!/usr/bin/env bash
# Run a command in this checkout's test environment: the `--wrapper` that scripts/test/shards.py takes.
#
#   BENCH_HOME=<fresh dir> scripts/audit/env.sh .venv/bin/python -m pytest tests/property
#
# HERMES_HOME is BENCH_HOME (shards.py gives each shard its own), so a run never reads or writes the user's own
# home. BENCH_CWD, when set, is the working directory; otherwise the checkout's root.
set -eu
root=$(cd "$(dirname "$0")/../.." && pwd)
export HERMES_HOME=${BENCH_HOME:?set BENCH_HOME to a fresh directory: it becomes HERMES_HOME}
unset PYTHONPATH VIRTUAL_ENV
cd "${BENCH_CWD:-$root}"
exec "$@"
