#!/usr/bin/env bash
# Prepare `main` (the original Hermes, commit 770108ef16) for the comparison tests, on any machine.
#
#   scripts/audit/main-setup.sh DIR
#
# DIR (created) receives:
#   DIR/hermes-baseline/   main's tree at 770108ef16, cloned from this checkout (main is in this branch's history)
#   DIR/baseline-home/     the HERMES_HOME main's own setup provisions into (its Python, tools and environments)
#   DIR/baseline.env       main's composed environment (PATH, PYTHONPATH, its tool store), one KEY=value per line
#   DIR/b.sh               runs a command in that environment: HERMES_HOME=$BENCH_HOME, cwd $BENCH_CWD or main
# and prints the variables the comparison tests read. Provisioning runs main's `setup-hermes.sh --runtime-only
# --test-environment` (network: it downloads main's pinned Python, Node, pnpm, ripgrep, FFmpeg and its Python
# dependencies; several GB). Running it again reuses what is there.
#
# With DIR prepared, `scripts/test/shards.py --main DIR/hermes-baseline` sets HERMES_MAIN and HERMES_BASELINE itself.
set -euo pipefail
MAIN_COMMIT=770108ef16
root=$(cd "$(dirname "$0")/../.." && pwd)
dir=${1:?usage: main-setup.sh DIR}
mkdir -p "$dir"
dir=$(cd "$dir" && pwd)
main=$dir/hermes-baseline

if [ ! -d "$main/.git" ]; then
  git clone -q --no-checkout "$root" "$main"
fi
git -C "$main" -c advice.detachedHead=false checkout -q --detach "$MAIN_COMMIT"

export HERMES_HOME=$dir/baseline-home
mkdir -p "$HERMES_HOME"
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV __HERMES_ACTIVATED __HERMES_TEST_PYTHON HERMES_RUNTIME_DIR
# main's own entry point: provisions on first use (setup-hermes.sh), then runs the command in the composed environment.
"$main/scripts/run-in-hermes-env" env -0 > "$dir/.composed"

{
  echo "# main's composed environment ($MAIN_COMMIT), written by scripts/audit/main-setup.sh"
  while IFS= read -r -d '' pair; do
    key=${pair%%=*}
    case $key in
      PATH|PYTHONPATH|HERMES_*|__HERMES_*|UV_*|PLAYWRIGHT_*|NODE_*|npm_config_*) printf '%s=%q\n' "$key" "${pair#*=}" ;;
    esac
  done < "$dir/.composed"
  # The tool store main provisioned, named the way this host's baseline.env names it: the CLI comparisons give
  # each side a private copy of it (tests/differential/main_tree.py).
  if ! grep -qz '^HERMES_RUNTIME_DIR=' "$dir/.composed" && [ -d "$HERMES_HOME/tools" ]; then
    printf 'HERMES_RUNTIME_DIR=%q\n' "$HERMES_HOME/tools"
  fi
} > "$dir/baseline.env"
rm -f "$dir/.composed"

cat > "$dir/b.sh" <<WRAP
#!/usr/bin/env bash
# Run a command inside main's environment (written by scripts/audit/main-setup.sh).
set -a; . "$dir/baseline.env"; set +a
export HERMES_HOME=\${BENCH_HOME:-$dir/baseline-home}
cd "\${BENCH_CWD:-$main}"
exec "\$@"
WRAP
chmod +x "$dir/b.sh"

site=$(sed -n 's/^PYTHONPATH=//p' "$dir/baseline.env" | tr ':' '\n' | grep 'site-packages$' | head -1)
[ -n "$site" ] || { echo "main-setup.sh: no site-packages on main's PYTHONPATH (see $dir/baseline.env)" >&2; exit 1; }
venv=$(cd "$site/../../.." && pwd)
"$dir/b.sh" "$venv/bin/python" -c 'import hermes_cli' ||
  { echo "main-setup.sh: main's python cannot import hermes_cli" >&2; exit 1; }

cat <<EOF
main is ready in $dir. For a single pytest run, export:
  export HERMES_MAIN=$main
  export HERMES_BASELINE='$dir/b.sh $venv/bin/python'
  export HERMES_MAIN_BSH=$dir/b.sh
  export HERMES_MAIN_BIN=$venv/bin/hermes
For the full suite: python3 scripts/test/shards.py --wrapper scripts/audit/env.sh --main $main --homes <fresh dir>
EOF
