#!/bin/sh
# A stand-in for packaging/install.sh that speaks its Hermes-Setup protocol (the same manifest shape, one
# JSON result line per stage) and records every call in $SETUP_CALLS. $SETUP_FAIL names a stage that fails.
# $HERMES_HOME/block-stage names a stage that never finishes on its own: it starts a process that shares
# its output (pid in $HERMES_HOME/held-pid), then waits on a FIFO nobody writes. $HERMES_HOME/linger-stage
# names a stage that finishes but leaves such a process running, as an installer that starts a gateway does.
echo "$*" >> "${SETUP_CALLS:-/dev/null}"
case "$1" in
    -Manifest)
        printf '%s\n' '{"protocol_version":1,"stages":[{"name":"prerequisites","title":"System prerequisites","category":"runtime","needs_user_input":false},{"name":"repository","title":"Download Hermes Agent","category":"runtime","needs_user_input":false},{"name":"setup","title":"Configure API keys and settings","category":"configuration","needs_user_input":true},{"name":"complete","title":"Finish install","category":"runtime","needs_user_input":false}]}'
        ;;
    -Stage)
        stage=$2
        printf '\033[1m→\033[0m running %s\n' "$stage"
        echo "a warning on stderr from $stage" >&2
        if [ "$stage" = "$(cat "$HERMES_HOME/block-stage" 2>/dev/null)" ]; then
            sleep 600 &
            echo $! > "$HERMES_HOME/held-pid"
            rm -f "$HERMES_HOME/gate"
            mkfifo "$HERMES_HOME/gate"
            echo "waiting in $stage"
            read -r _ < "$HERMES_HOME/gate"
        fi
        if [ "$stage" = "$(cat "$HERMES_HOME/linger-stage" 2>/dev/null)" ]; then
            sleep 600 &
            echo $! > "$HERMES_HOME/held-pid"
        fi
        if [ "$stage" = "${SETUP_FAIL:-}" ]; then
            printf '{"ok":false,"stage":"%s","skipped":false,"reason":"git clone failed: network unreachable"}\n' "$stage"
            exit 1
        fi
        if [ "$stage" = setup ]; then
            printf '{"ok":true,"stage":"setup","skipped":true,"reason":"needs user input"}\n'
            exit 0
        fi
        printf '{"ok":true,"stage":"%s","skipped":false,"reason":""}\n' "$stage"
        ;;
esac
