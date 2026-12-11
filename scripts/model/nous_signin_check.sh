#!/usr/bin/env bash
# Sign in to a Nous Portal account with this build, then make one small request with it.
#
#   scripts/model/nous_signin_check.sh [MODEL]        (default model: deepseek/deepseek-v4.1-flash)
#
# What it opens: nothing by itself. It prints a Portal address (https://portal.nousresearch.com/...) and a
# short code; open the address in any browser, sign in to the test account and approve the code.
# What it stores, all under one new scratch folder (printed first; never ~/.hermes, never your home):
#   <home>/auth.json              the login (`providers.nous`: access and refresh token, their times, the TLS
#                                 block) and its pool row (`credential_pool.nous`, source device_code), mode 0600
#   <home>/shared/nous_auth.json  the copy other profiles of that home may import, mode 0600
#   <home>/config.yaml            model.provider nous and the model below
# Then `hermes auth status nous` and one one-shot turn (`-z`) asking for a one-word reply.
# Delete the scratch folder afterwards to drop the tokens.
#
# Settings (environment): NOUS_CHECK_WAIT=<seconds> stops waiting for the approval after that long (default: the
# code's own lifetime, as the Portal sets it); NOUS_CHECK_HOME=<dir> puts the scratch folder elsewhere.
set -uo pipefail
here=$(cd "$(dirname "$0")/../.." && pwd)
hermes=$here/.venv/bin/hermes
model=${1:-deepseek/deepseek-v4.1-flash}
scratch=${NOUS_CHECK_HOME:-/home/dev/workspaces/_refs/tmp/model/nous-signin-$(date -u +%Y%m%dT%H%M%SZ)}
home=$scratch/home
if [ ! -x "$hermes" ]; then
  echo "No hermes at $hermes: run \`uv sync\` in $here first." >&2
  exit 2
fi
mkdir -p "$home" "$scratch/account" "$scratch/cache"
chmod 700 "$scratch"
printf 'model:\n  provider: nous\n  default: %s\n' "$model" > "$home/config.yaml"
echo "Scratch folder: $scratch (the Hermes home is $home)"

# Everything the run writes stays in the scratch folder: the Hermes home, the account home, the caches.
scoped=(env HERMES_HOME="$home" HOME="$scratch/account" XDG_CACHE_HOME="$scratch/cache" NO_COLOR=1 "$hermes")
run() { "${scoped[@]}" "$@"; }
next_steps() {
  echo
  echo "Nothing was signed in. What to do next:"
  echo "  - run this script again and approve the code in a browser within its lifetime;"
  echo "  - if the Portal showed a CAPTCHA or asked you to sign in first, finish that in a normal browser tab,"
  echo "    then run the script again;"
  echo "  - remove $scratch when you are done (it holds no login)."
}

if [ -n "${NOUS_CHECK_WAIT:-}" ]; then
  timeout --signal=INT "$NOUS_CHECK_WAIT" "${scoped[@]}" auth add nous --no-browser
else
  run auth add nous --no-browser
fi
status=$?
if [ "$status" -ne 0 ]; then
  [ "$status" -eq 124 ] && echo "Stopped waiting after ${NOUS_CHECK_WAIT}s (NOUS_CHECK_WAIT)."
  next_steps
  exit 1
fi
run auth status nous || true
if ! run -z "Reply with the single word: ready"; then
  echo
  echo "Signed in, but the turn failed: the words above say why. The login stays in $home."
  echo "Remove $scratch to forget it."
  exit 1
fi
echo
echo "Done. Remove $scratch to forget the login."
