#!/bin/sh
# A `hermes` that cannot start until the test creates $SETUP_FIXED, then runs the real one.
if [ ! -e "$SETUP_FIXED" ]; then
    if [ "${SETUP_UPGRADING:-}" = 1 ]; then  # attach's deadline passed while the store upgrade ran
        echo '{"state":"starting","reason_code":"upgrading","endpoint":null,"detail":"Hermes is updating this profile'"'"'s stored history for this version."}'
        exit 5
    fi
    if [ "${SETUP_FULL:-}" = 1 ]; then
        echo '{"state":"inaccessible","reason_code":"disk_full","endpoint":null,"detail":"No storage available."}'
        exit 7
    fi
    echo "OSError: [Errno 13] Permission denied: '$HERMES_HOME/rpc'" >&2
    exit 1
fi
exec "$SETUP_HERMES" "$@"
