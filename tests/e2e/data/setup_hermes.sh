#!/bin/sh
# A stand-in for the installed `hermes` launcher as Hermes Setup's `--update` runs it: records `hermes <args>`
# in $SETUP_CALLS, prints what an update prints, and exits with the code in $HERMES_HOME/update-exit (0 when
# absent; 2 is `hermes update`'s "another update holds this install", with its own words).
echo "hermes $*" >> "${SETUP_CALLS:-/dev/null}"
printf '\033[1m→\033[0m Fetching updates\n'
echo "a note on stderr from hermes" >&2
code=$(cat "$HERMES_HOME/update-exit" 2>/dev/null || echo 0)
case "$code" in
    0) echo "✓ Update complete!" ;;
    2) echo "✗ Another \`hermes update\` is running on this install. Wait for it to finish, then run it again." ;;
    *) echo "✗ the environment could not be built" ;;
esac
exit "$code"
