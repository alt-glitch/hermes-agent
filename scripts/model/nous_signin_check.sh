#!/usr/bin/env bash
# Sign in to a Nous Portal account with this build, then make one small request with it.
#
#   scripts/model/nous_signin_check.sh [MODEL]        (default model: deepseek/deepseek-v4.1-flash)
#
# What it opens: nothing by itself. It prints a Portal URL (https://portal.nousresearch.com/...) and a
# short code; open the URL in any browser, sign in to the test account and approve the code.
# What it stores, all under one new scratch home (printed at the start; never ~/.hermes):
#   <home>/auth.json            the login (`providers.nous`: access and refresh token, their times) and
#                               its pool row (`credential_pool.nous`, source device_code), mode 0600
#   <home>/shared/nous_auth.json  the copy other profiles of that home may import, mode 0600
#   <home>/config.yaml          model.provider nous and the model below
# Then: `hermes auth status nous`, and one one-shot turn (`-z`) asking for a one-word reply.
# Delete the scratch home afterwards to drop the tokens.
set -euo pipefail
here=$(cd "$(dirname "$0")/../.." && pwd)
wrapper=/home/dev/workspaces/_refs/wt2/model.sh
model=${1:-deepseek/deepseek-v4.1-flash}
home=/home/dev/workspaces/_refs/tmp/model/nous-signin-$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$home"
chmod 700 "$home"
printf 'model:\n  provider: nous\n  default: %s\n' "$model" > "$home/config.yaml"
echo "Scratch home: $home"
run() { BENCH_HOME="$home" "$wrapper" "$here/.venv/bin/hermes" "$@"; }
run auth add nous --no-browser
run auth status nous
run -z "Reply with the single word: ready"
echo "Done. Remove $home to forget the login."
