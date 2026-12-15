#!/usr/bin/env bash
# Run every formal model with TLC and check each config against its expected verdict.
#
#   formal/run.sh            # every model
#   formal/run.sh cron ...   # only the named model directories
#
# Each formal/<model>/expect.tsv lists one TLC run per line:
#   <Spec.tla>  <Spec.cfg>  pass | fail:<InvariantName> | fail:deadlock | fail:property
# An OLD config is expected to fail with the named invariant; a NEW config to pass.
# Prints one line per model and exits non-zero when any run disagrees with its line.
set -u -o pipefail

here=$(cd "$(dirname "$0")" && pwd)
# Java 11 or later on PATH, and tla2tools.jar in the checkout's .tools/ (AUDIT.md, "Formal models", says where from).
JAVA=${JAVA:-$(command -v java || echo java)}
TLA2TOOLS=${TLA2TOOLS:-$here/../.tools/tla2tools.jar}
WORKERS=${WORKERS:-auto}

[ -x "$JAVA" ] || { echo "run.sh: no java at $JAVA (set JAVA)" >&2; exit 2; }
[ -f "$TLA2TOOLS" ] || { echo "run.sh: no tla2tools.jar at $TLA2TOOLS (set TLA2TOOLS)" >&2; exit 2; }

scratch=$(mktemp -d "${TMPDIR:-/tmp}/formal-run.XXXXXX")
keep_scratch=0
trap '[ "$keep_scratch" = 1 ] || rm -rf "$scratch"' EXIT

# verdict LOG -> pass | fail:<Invariant> | fail:deadlock | fail:property | error
verdict() {
  local log=$1 inv
  if grep -q 'Model checking completed. No error has been found' "$log"; then
    echo pass
  elif inv=$(grep -oE '(Invariant|Action property) [A-Za-z0-9_]+ is violated' "$log" | head -1) && [ -n "$inv" ]; then
    inv=${inv#Invariant }; inv=${inv#Action property }; echo "fail:${inv% is violated}"
  elif grep -q 'Deadlock reached' "$log"; then
    echo fail:deadlock
  elif grep -qE 'Temporal properties were violated|Temporal property [A-Za-z0-9_]+ was violated' "$log"; then
    echo fail:property
  else
    echo error
  fi
}

if [ $# -gt 0 ]; then
  models=("$@")
else
  models=()
  for f in "$here"/*/expect.tsv; do [ -f "$f" ] && models+=("$(basename "$(dirname "$f")")"); done
fi
[ ${#models[@]} -gt 0 ] || { echo "run.sh: no models found under $here" >&2; exit 2; }

bad=0
total_start=$SECONDS
for model in "${models[@]}"; do
  dir="$here/$model"
  if [ ! -f "$dir/expect.tsv" ]; then
    printf 'FAIL  %-24s no expect.tsv\n' "$model"; bad=1; continue
  fi
  start=$SECONDS
  status=ok
  details=()
  n=0
  while read -r spec cfg want _; do
    case "$spec" in ''|'#'*) continue ;; esac
    n=$((n + 1))
    log="$scratch/$model.$n.log"
    (cd "$dir" && "$JAVA" -XX:+UseParallelGC -cp "$TLA2TOOLS" tlc2.TLC \
        -workers "$WORKERS" -noGenerateSpecTE -metadir "$scratch/$model.$n.states" \
        -config "$cfg" "$spec") >"$log" 2>&1
    got=$(verdict "$log")
    states=$(grep -oE '[0-9,]+ distinct states found' "$log" | tail -1 | cut -d' ' -f1)
    if [ "$got" = "$want" ]; then
      details+=("${cfg%.cfg}=${got} (${states:-?} states)")
    else
      status=FAIL; bad=1; keep_scratch=1
      details+=("${cfg%.cfg}=${got}, expected ${want} (log: $log)")
    fi
  done <"$dir/expect.tsv"
  [ "$n" -gt 0 ] || { status=FAIL; bad=1; details+=("expect.tsv lists no runs"); }
  joined=$(printf '%s; ' "${details[@]}")
  printf '%-4s  %-24s %s %ss\n' "$status" "$model" "${joined%; }" "$((SECONDS - start))"
done

if [ "$bad" = 0 ]; then
  echo "all ${#models[@]} models as expected in $((SECONDS - total_start))s"
else
  echo "some models disagree with expect.tsv; logs kept in $scratch" >&2
fi
exit "$bad"
