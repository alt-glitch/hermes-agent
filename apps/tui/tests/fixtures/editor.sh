#!/bin/sh
# An $EDITOR for the Ctrl+G test: appends to the draft file it is given.
printf '%s, then the editor\n' "$(cat "$1")" > "$1"
