#!/bin/sh
# Stand-in `hermes update` for the hand-off: `--check --json` answers from STANDIN_UPDATE_LATEST;
# `--desktop-handoff` records its arguments, waits for the desktop pid to exit, then records that.
[ "$1" = update ] || exit 2
shift
case "$1" in
    --check)
        if [ -n "${STANDIN_UPDATE_LATEST:-}" ]; then
            printf '{"available": true, "current": "1.0.0", "latest": "%s"}\n' "$STANDIN_UPDATE_LATEST"
        else
            printf '{"available": false, "current": "1.0.0", "latest": null}\n'
        fi ;;
    --desktop-handoff)
        # The test waits for the file to appear before reading the complete argument list.
        printf '%s\n' "$@" > "$STANDIN_UPDATE_DIR/handoff-args.tmp" || exit 1
        mv "$STANDIN_UPDATE_DIR/handoff-args.tmp" "$STANDIN_UPDATE_DIR/handoff-args" || exit 1
        pid=$3
        while kill -0 "$pid" 2>/dev/null; do sleep 0.05; done
        echo "desktop $pid exited" > "$STANDIN_UPDATE_DIR/handoff-done" ;;
    *) exit 2 ;;
esac
