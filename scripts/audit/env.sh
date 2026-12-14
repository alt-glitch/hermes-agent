#!/usr/bin/env bash
# Run a command in this checkout's test environment: the `--wrapper` that scripts/test/shards.py takes.
#
#   BENCH_HOME=<fresh dir> scripts/audit/env.sh .venv/bin/python -m pytest tests/property
#
# HERMES_HOME is BENCH_HOME (shards.py gives each shard its own), so a run never reads or writes the user's own
# home. BENCH_CWD, when set, is the working directory; otherwise the checkout's root.
#
# When HERMES_MAIN names a main prepared by scripts/audit/main-setup.sh (shards.py --main sets it), the command
# also gets main's tool store: its python3, node, ripgrep and FFmpeg first on PATH and HERMES_RUNTIME_DIR pointing
# at the store. Both sides of a comparison then see the same tools; the prompt names the Python toolchain it finds,
# so a different python3 on PATH alone makes the two system prompts differ.
set -eu
root=$(cd "$(dirname "$0")/../.." && pwd)
export HERMES_HOME=${BENCH_HOME:?set BENCH_HOME to a fresh directory: it becomes HERMES_HOME}
unset PYTHONPATH VIRTUAL_ENV
if [ -n "${HERMES_MAIN:-}" ] && [ -f "$(dirname "$HERMES_MAIN")/baseline.env" ]; then
  prepared=$(dirname "$HERMES_MAIN")
  tools=$(sed -n 's/^PATH=//p' "$prepared/baseline.env" | tr ':' '\n' | grep -F "$prepared/" | paste -sd: - || true)
  if [ -n "$tools" ]; then
    export PATH=$tools:$PATH
    store=$(printf '%s\n' "$tools" | tr ':' '\n' | sed -n 's#/python-[^/]*/bin$##p' | head -1)
    [ -n "$store" ] && export HERMES_RUNTIME_DIR=$store
  fi
fi
cd "${BENCH_CWD:-$root}"
exec "$@"
