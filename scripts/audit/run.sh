#!/usr/bin/env bash
# The checks an auditor runs from a fresh clone (`just audit`; AUDIT.md says how to prepare one).
#
#   scripts/audit/run.sh            # every check below, one line each
#   scripts/audit/run.sh --no-formal
#
# Runs, in order: ty, ruff (the gating selection, then the project's full selection as a count), the import
# boundaries, the agent patterns, the slop and type-count ratchets, the generated wire contract and config views,
# the contract check against main's captured outputs (reported only), the TypeScript type check, lint and format
# check, the TypeScript type counts (reported only), and every formal model (formal/run.sh). Prints every count
# that rose, untruncated. Exits non-zero when any gated check fails or could not run. Logs stay in $AUDIT_LOGS
# (default: a new temporary directory) for reading. Uses only the checkout's own .venv and node_modules: run
# `uv sync --frozen --all-extras --group dev --python 3.14.9` and `just install` first.
set -u
root=$(cd "$(dirname "$0")/../.." && pwd)
cd "$root" || exit 2
formal=1
for arg in "$@"; do
  case $arg in
    --no-formal) formal=0 ;;
    *) echo "usage: scripts/audit/run.sh [--no-formal]" >&2; exit 2 ;;
  esac
done
V=$root/.venv/bin
logs=${AUDIT_LOGS:-$(mktemp -d "${TMPDIR:-/tmp}/hermes-audit.XXXXXX")}
mkdir -p "$logs"
failed=()

# check NAME SUMMARY CMD...: run CMD with its output in $logs/NAME.log, print one line (SUMMARY is shell code that
# summarises the log "$f") and remember a failure.
check() {
  local name=$1 filter=$2; shift 2
  "$@" > "$logs/$name.log" 2>&1
  local code=$?
  local summary
  summary=$(f="$logs/$name.log"; eval "$filter" | tr -s '\n' ' ' | cut -c1-150)
  if [ "$code" -eq 0 ]; then
    printf 'ok    %-14s %s\n' "$name" "${summary:-clean}"
  else
    printf 'FAIL  %-14s exit %s: %s (log: %s)\n' "$name" "$code" "$summary" "$logs/$name.log"
    failed+=("$name")
  fi
}
not_run() {
  printf 'SKIP  %-14s NOT RUN: %s\n' "$1" "$2"
  failed+=("$1")
}

echo "revision: $(git rev-parse --short HEAD 2>/dev/null || echo unknown)   logs: $logs"
if [ ! -x "$V/python" ] || [ ! -x "$V/ty" ] || [ ! -x "$V/ruff" ]; then
  not_run python "no .venv with the dev tools: run uv sync --frozen --all-extras --group dev --python 3.14.9"
else
  check ty 'tail -1 "$f"' "$V/ty" check src --python "$V/python" --extra-search-path sdk/python/src
  check ruff 'tail -1 "$f"' "$V/ruff" check src --select F,I001,TID251
  # The full selection in pyproject.toml is not clean at this revision; slop.py's `ruff` kind is its ratchet.
  printf 'info  %-14s %s under pyproject.toml'"'"'s full selection, whole tree (reported; slop ratchets it)\n' \
    ruff-all "$("$V/ruff" check --statistics --exit-zero 2>/dev/null | awk '{n+=$1} END{print n+0}') findings"
  check boundaries 'head -3 "$f"' "$V/python" scripts/lint/boundaries.py
  check patterns 'tail -3 "$f"' "$V/python" scripts/lint/patterns.py
  check slop 'grep " > baseline " "$f" || tail -1 "$f"' "$V/python" scripts/lint/slop.py --check
  check py-types 'grep " > baseline " "$f" || tail -1 "$f"' \
    env PYTHONPATH=src:sdk/python/src "$V/python" scripts/lint/py_types.py --check
  check wire-contract 'tail -2 "$f"' "$V/python" -m hermes.rpc.typescript --check
  check config-views 'tail -2 "$f"' "$V/python" scripts/core/config_views.py --check
  # The black-box contract check against main's captured outputs (contracts/): reported, not gated, because
  # files still differ at this revision; the log lists each difference.
  "$V/python" scripts/contracts/capture.py check --hermes "$V/hermes" > "$logs/contracts.log" 2>&1
  printf 'info  %-14s %s (not gated; differences: %s)\n' contracts \
    "$(grep -E '^(MATCH|FAIL):' "$logs/contracts.log" | paste -sd ';' - | sed 's/;/; /g')" "$logs/contracts.log"
  for name in slop py-types; do   # every count that rose, never truncated
    grep " > baseline " "$logs/$name.log" 2>/dev/null | sed 's/^/      /'
  done
fi

if [ ! -d node_modules ] || [ ! -x node_modules/.bin/tsrs ]; then
  not_run typescript "no node_modules: run just install"
elif ! command -v just > /dev/null; then
  not_run typescript "just is not on PATH"
else
  for recipe in typecheck lint fmt-check; do
    check "$recipe" 'grep -v "^/" "$f" | tail -2' just "$recipe"
  done
  # The TypeScript type-count ratchet (`just types`, part of `just check`): reported, not gated, because it is
  # above its baseline at this revision; every row over the baseline is listed.
  if command -v bun > /dev/null; then
    bun --no-install scripts/lint/ts_types.ts > "$logs/ts-types.log" 2>&1
    over=$(sed -n '/^above the baseline/,$p' "$logs/ts-types.log" | grep -c '^  ')
    printf 'info  %-14s %s rows above baseline (not gated)\n' ts-types "$over"
    sed -n '/^above the baseline/,$p' "$logs/ts-types.log" | grep '^  ' | sed 's/^/    /'
  else
    printf 'info  %-14s not run: bun is not on PATH\n' ts-types
  fi
fi

if [ "$formal" = 1 ]; then
  export JAVA=${JAVA:-$(command -v java || true)}
  export TLA2TOOLS=${TLA2TOOLS:-$root/.tools/tla2tools.jar}
  if [ -z "$JAVA" ] || [ ! -x "$JAVA" ]; then
    not_run formal "no java on PATH (Java 11 or later; or set JAVA)"
  elif [ ! -f "$TLA2TOOLS" ]; then
    not_run formal "no $TLA2TOOLS: see AUDIT.md (Formal models) or set TLA2TOOLS"
  else
    check formal 'tail -1 "$f"' bash formal/run.sh
  fi
fi

cat <<'EOF'

Not run here (long; see AUDIT.md for setup):
  full Python suite:  python3 scripts/test/shards.py --jobs 6 --wrapper scripts/audit/env.sh \
                         --homes <fresh dir> [--main <main checkout from scripts/audit/main-setup.sh>]
  parity ledger:      .venv/bin/python scripts/parity/ledger.py --results <that dir> --plans docs/rewrite/notes/plans
  TypeScript tests:   just desktop test; just tui test; bun --no-install test apps/tern/tests
EOF
if [ ${#failed[@]} -gt 0 ]; then
  echo "audit: ${#failed[@]} check(s) failed or did not run: ${failed[*]}"
  exit 1
fi
echo "audit: every check passed"
