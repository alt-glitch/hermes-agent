#!/bin/sh
# The container's command, as the hermes user:
#   (nothing)            hermes
#   a program on PATH    that program (bash, sleep infinity, hermes ...)
#   anything else        hermes with those arguments (chat -q hi, --tui, --version)
if [ -z "${HERMES_HOME:-}" ] && [ -z "${HERMES_MAIN_ENV:-}" ] && [ -x /command/with-contenv ]; then
    # /init may hand over a cleared environment; take the container's back once.
    HERMES_MAIN_ENV=1 exec /command/with-contenv /bin/sh "$0" "$@"
fi
unset HERMES_MAIN_ENV
uid=$(/usr/bin/id -u) || exit 1
if [ "$uid" != 0 ] && [ "$uid" != "$(/usr/bin/id -u hermes)" ]; then
    cat >&2 <<MSG
[hermes] the container runs as UID $uid, which is not the hermes user; --user is not supported.
Start it as root (the default) with your host IDs instead, and files on the volume will be yours:
    docker run -e HERMES_UID=\$(id -u) -e HERMES_GID=\$(id -g) ...    (or PUID / PGID)
MSG
    exit 1
fi
export HOME=/opt/data
run() {
    if [ "${HERMES_S6_BOOT:-}" = 1 ]; then
        set -- /opt/hermes/store/python-*/bin/python3 -I /opt/hermes/docker/startup.py "$@"
    fi
    [ "$uid" = 0 ] && set -- /command/s6-setuidgid hermes "$@"
    exec "$@"
}
[ $# -gt 0 ] || run hermes
case "$1" in
    -*) ;;
    *) command -v "$1" >/dev/null 2>&1 && run "$@" ;;
esac
run hermes "$@"
