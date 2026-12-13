#!/usr/bin/env bash
# Run main's own desktop Playwright specs (apps/desktop/e2e/*.spec.ts at 770108ef16) on this host,
# against main's app and main's backend, and print one line per test: spec, title, result, seconds.
#
#   scripts/contracts/desktop/main-e2e/run.sh [spec.spec.ts | core/spec.spec.ts ... | top | core]
#
# No spec: both of main's Electron suites, `e2e/playwright.config.ts`'s (apps/desktop/playwright.config.ts)
# and the core lane's (`e2e/core/playwright.config.ts`); a `core/` spec runs under the core config. The
# `top` or `core` alone runs that whole lane. The `e2e/update/` lane (its own GitHub-edge harness) is not run.
#
# From scratch when the copy is missing: `git archive` of main (all of it but its Python tests, the docs
# app and the website) into $SCRATCH/main-<commit>, `pnpm install --frozen-lockfile` (store under
# _refs/tmp), Electron's binary fetched into ELECTRON_CACHE, then main's own `pnpm run build` (what
# e2e/fixtures.ts needs: dist/electron-main.mjs and dist/index.html) and `pnpm run build:webapp`. The copy is a source checkout of
# main, so the app takes main's own first backend rung (HERMES_DESKTOP_HERMES_ROOT = the copy, as the
# fixtures set it) with the frozen baseline environment's interpreter (HERMES_DESKTOP_PYTHON), and
# RealSessionBuilder's `uv run --active` finds the same environment (VIRTUAL_ENV); the core lane's harness
# strips every HERMES_* and VIRTUAL_ENV and takes the interpreter from HERMES_E2E_PYTHON. Each test gets its
# own sandbox HOME and HERMES_HOME (main's fixtures); the runner gets a scratch HOME and TMPDIR per run.
# Playwright runs under Xvfb with one worker (MAIN_E2E_WORKERS to change).
#
# Writes $SCRATCH/runs/<run>/{results.tsv,results-<lane>.json,playwright-<lane>.log}; prints results.tsv.
set -euo pipefail

MAIN=/home/dev/workspaces/_refs/hermes-baseline
SCRATCH=${MAIN_E2E_SCRATCH:-/home/dev/workspaces/_refs/tmp/desktop-main-e2e}
B=/home/dev/workspaces/_refs/b.sh
VENV=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv
HERE=$(cd "$(dirname "$0")" && pwd)
COMMIT=$(git -C "$MAIN" rev-parse --short=10 HEAD)
COPY=$SCRATCH/main-$COMMIT
WORKERS=${MAIN_E2E_WORKERS:-1}

export XDG_CACHE_HOME=/home/dev/workspaces/_refs/tmp/cache
export ELECTRON_CACHE=/home/dev/workspaces/_refs/tmp/cache/electron
STORE=/home/dev/workspaces/_refs/tmp/pnpm-store
# Main's runtime holds Playwright's full Chromium but not its headless shell, which the core lane's
# harness self-tests launch: a browsers directory of our own (main's Chromium linked, the shell fetched).
BROWSERS=/home/dev/workspaces/_refs/tmp/cache/ms-playwright

# Run in main's environment (its node, pnpm, python) with a given working directory; b.sh exports
# main's environment file, so what must differ from it is set after, through env.
in_main() {
  local cwd=$1
  shift
  BENCH_CWD=$cwd BENCH_HOME=$SCRATCH/home-build "$B" env PLAYWRIGHT_BROWSERS_PATH="$BROWSERS" pnpm_config_store_dir="$STORE" "$@"
}

browsers() {
  mkdir -p "$BROWSERS"
  for b in /home/dev/workspaces/_refs/baseline-runtime/chromium-*; do
    [[ -e $BROWSERS/$(basename "$b") ]] || ln -s "$b" "$BROWSERS/$(basename "$b")"
  done
  in_main "$COPY/apps/desktop" pnpm exec playwright install chromium-headless-shell >&2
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
  git -C "$MAIN" archive HEAD -- . ':(exclude)tests' ':(exclude)apps/docs' ':(exclude)website' | tar -x -C "$COPY"
  in_main "$COPY" pnpm install --frozen-lockfile --prefer-offline --store-dir "$STORE" --filter 'hermes...' --filter @hermes/root-tests >&2
  in_main "$COPY/apps/desktop/node_modules/electron" node install.js >&2
  in_main "$COPY/apps/desktop" pnpm run build >&2
  # The core lane's webapp-* specs drive the browser-hosted renderer (dist-webapp).
  in_main "$COPY/apps/desktop" pnpm run build:webapp >&2
  browsers
  touch "$COPY/.prepared"
}

prepare
if ! compgen -G "$BROWSERS/chromium_headless_shell-*" >/dev/null; then browsers; fi
# A checkout's own interpreter is `.venv/bin/python` (some specs and helpers spawn it by that path):
# the copy's is the frozen baseline environment.
[[ -e $COPY/.venv ]] || ln -s "$VENV" "$COPY/.venv"

RUN=$SCRATCH/runs/$(date -u +%Y%m%dT%H%M%SZ)-$$
mkdir -p "$RUN/home" "$SCRATCH/t"
# Chromium puts its singleton socket under TMPDIR, and a socket path has 107 bytes at most: the run's
# TMPDIR is short (main's run-tmp.ts adds pw-XXXXXX/ under it and removes it when the runner exits).
TMP=$(mktemp -d "$SCRATCH/t/XXXX")
whole=
if [[ $# -eq 0 ]]; then whole=top,core; fi
if [[ $# -eq 1 && ($1 == top || $1 == core) ]]; then whole=$1; shift; fi
top=() core=()
for s in "$@"; do
  case $s in
    core/* | */core/*) core+=("e2e/core/$(basename "$s")") ;;
    *) top+=("e2e/$(basename "$s")") ;;
  esac
done
# A spec main's Playwright cannot load fails the whole lane before any test runs; the whole-suite run
# leaves these out and records each as one `fail` line (spec, why).
declare -A UNLOADABLE=(
  [desktop-plugin-contract-probe.spec.ts]='(file fails to load: ReferenceError: __dirname is not defined in ES module scope)'
)
if [[ $whole == *top* ]]; then
  for f in "$COPY"/apps/desktop/e2e/*.spec.ts; do
    [[ -n ${UNLOADABLE[$(basename "$f")]:-} ]] || top+=("e2e/$(basename "$f")")
  done
fi
lanes=()
if [[ ${#top[@]} -gt 0 ]]; then lanes+=(top); fi
if [[ $whole == *core* || ${#core[@]} -gt 0 ]]; then lanes+=(core); fi

# One Playwright run per lane: its config, its JSON report, its log.
status=0
reports=()
for lane in "${lanes[@]}"; do
  if [[ $lane == top ]]; then
    config=playwright.config.ts specs=("${top[@]}") prefix=
  else
    config=e2e/core/playwright.config.ts specs=("${core[@]}") prefix=core/
  fi
  set +e
  HOME=$RUN/home TMPDIR=$TMP HERMES_DESKTOP_PYTHON=$VENV/bin/python HERMES_E2E_PYTHON=$VENV/bin/python VIRTUAL_ENV=$VENV \
    PLAYWRIGHT_JSON_OUTPUT_NAME=$RUN/results-$lane.json \
    in_main "$COPY/apps/desktop" xvfb-run -a -s '-screen 0 1440x1000x24' \
    pnpm exec playwright test --config="$config" --workers="$WORKERS" --reporter=list,json \
    --output="$RUN/test-results-$lane" "${specs[@]}" >"$RUN/playwright-$lane.log" 2>&1
  lane_status=$?
  set -e
  if [[ $lane_status -ne 0 ]]; then status=$lane_status; fi
  reports+=("$RUN/results-$lane.json=$prefix")
done
rmdir "$TMP" 2>/dev/null || true

python3 -I "$HERE/results.py" "$COMMIT" "${reports[@]}" >"$RUN/results.tsv"
if [[ $whole == *top* ]]; then
  for spec in "${!UNLOADABLE[@]}"; do
    printf '%s\t%s\tfail\t0.0\t%s\n' "$spec" "${UNLOADABLE[$spec]}" "$COMMIT" >>"$RUN/results.tsv"
  done
fi
cat "$RUN/results.tsv"
echo "run.sh: playwright exit $status; $RUN" >&2
