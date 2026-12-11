#!/usr/bin/env bash
# Run main's own desktop Playwright specs (apps/desktop/e2e/*.spec.ts at 770108ef16) on this host,
# against main's app and main's backend, and print one line per test: spec, title, result, seconds.
#
#   scripts/contracts/desktop/main-e2e/run.sh [spec.spec.ts ...]     (no spec: the whole suite)
#
# From scratch when the copy is missing: `git archive` of main's desktop, shared code, tests-js,
# scripts and manifests into $SCRATCH/copy-<commit>, `pnpm install --frozen-lockfile --offline`
# (store under _refs/tmp), Electron's binary fetched into ELECTRON_CACHE, then main's own
# `pnpm run build` (what e2e/fixtures.ts needs: dist/electron-main.mjs and dist/index.html).
# The backend is main's installed CLI from the frozen baseline environment, reached through main's
# own HERMES_DESKTOP_HERMES rung (the copy holds no hermes_cli/, so the source rungs pass). Each
# test gets its own sandbox HOME and HERMES_HOME (main's fixtures); the runner gets a scratch HOME
# and TMPDIR per run. Playwright runs under Xvfb with one worker (MAIN_E2E_WORKERS to change).
#
# Writes $SCRATCH/runs/<run>/{results.tsv,results.json,playwright.log}; prints results.tsv.
set -euo pipefail

MAIN=/home/dev/workspaces/_refs/hermes-baseline
SCRATCH=${MAIN_E2E_SCRATCH:-/home/dev/workspaces/_refs/tmp/desktop-main-e2e}
B=/home/dev/workspaces/_refs/b.sh
VENV=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv
HERE=$(cd "$(dirname "$0")" && pwd)
COMMIT=$(git -C "$MAIN" rev-parse --short=10 HEAD)
COPY=$SCRATCH/copy-$COMMIT
WORKERS=${MAIN_E2E_WORKERS:-1}

export XDG_CACHE_HOME=/home/dev/workspaces/_refs/tmp/cache
export ELECTRON_CACHE=/home/dev/workspaces/_refs/tmp/cache/electron
STORE=/home/dev/workspaces/_refs/tmp/pnpm-store

# Run in main's environment (its node, pnpm, python) with a given working directory.
in_main() {
  local cwd=$1
  shift
  BENCH_CWD=$cwd BENCH_HOME=$SCRATCH/home-build "$B" "$@"
}

prepare() {
  if [[ -f $COPY/.prepared ]]; then
    return
  fi
  if [[ -e $COPY ]]; then
    echo "run.sh: $COPY exists without .prepared (an interrupted prepare); remove it and rerun" >&2
    exit 1
  fi
  mkdir -p "$COPY" "$SCRATCH/home-build"
  echo "run.sh: preparing $COPY from main $COMMIT" >&2
  git -C "$MAIN" archive HEAD apps/desktop apps/shared tests-js scripts pm package.json pnpm-lock.yaml \
    pnpm-workspace.yaml | tar -x -C "$COPY"
  in_main "$COPY" pnpm install --frozen-lockfile --prefer-offline --store-dir "$STORE" --filter 'hermes...' --filter @hermes/root-tests >&2
  in_main "$COPY/apps/desktop/node_modules/electron" node install.js >&2
  in_main "$COPY/apps/desktop" pnpm run build >&2
  touch "$COPY/.prepared"
}

prepare

RUN=$SCRATCH/runs/$(date -u +%Y%m%dT%H%M%SZ)-$$
mkdir -p "$RUN/home" "$SCRATCH/t"
# Chromium puts its singleton socket under TMPDIR, and a socket path has 107 bytes at most: the run's
# TMPDIR is short (main's run-tmp.ts adds pw-XXXXXX/ under it and removes it when the runner exits).
TMP=$(mktemp -d "$SCRATCH/t/XXXX")
specs=()
for s in "$@"; do
  specs+=("e2e/$(basename "$s")")
done

set +e
HOME=$RUN/home TMPDIR=$TMP HERMES_DESKTOP_HERMES=$VENV/bin/hermes \
  PLAYWRIGHT_JSON_OUTPUT_NAME=$RUN/results.json \
  in_main "$COPY/apps/desktop" xvfb-run -a -s '-screen 0 1440x1000x24' \
  pnpm exec playwright test --workers="$WORKERS" --reporter=list,json --output="$RUN/test-results" \
  "${specs[@]}" >"$RUN/playwright.log" 2>&1
status=$?
set -e
rmdir "$TMP" 2>/dev/null || true

python3 -I "$HERE/results.py" "$RUN/results.json" "$COMMIT" >"$RUN/results.tsv"
cat "$RUN/results.tsv"
echo "run.sh: playwright exit $status; $RUN" >&2
