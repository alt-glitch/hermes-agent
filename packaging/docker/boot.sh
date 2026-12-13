#!/bin/sh
# Container boot, as root before any service starts (s6 cont-init, or entrypoint.sh without s6):
#   - HERMES_UID / HERMES_GID (or PUID / PGID): the hermes user takes the host's IDs
#   - the volume: the directories Hermes writes are owned by hermes; other files are left alone
#   - first run: the data directories, .env, config.yaml and SOUL.md, and an API_SERVER_KEY
#   - a bind-mounted docker socket: hermes joins the socket's group
#   - the runtime directory and the scandir the profile gateways register in
set -u
# Root must not resolve commands from a user's bind-mounted .local/bin.
export PATH=/command:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export HERMES_HOME="${HERMES_HOME:-/opt/data}"
REPO=/opt/hermes/repo
log() { echo "[boot] $*"; }

runtime_dirs() {
    mkdir -p "${XDG_RUNTIME_DIR:-/tmp/hermes-runtime}" /run/hermes-service
    chmod 0700 "${XDG_RUNTIME_DIR:-/tmp/hermes-runtime}" 2>/dev/null || :
    # /run is no tmpfs under a plain `docker run`: a restarted container still holds the last run's
    # gateway slots and their supervise state, which the scanner would start again and which block
    # re-registering. The slots are rebuilt from the volume once the services are up (startup.py).
    find /run/hermes-service -mindepth 1 -maxdepth 1 -exec rm -rf {} +
}
if [ "$(id -u)" != 0 ]; then
    # Started as hermes (docker run --user hermes): no remap or ownership work is possible, and
    # s6 has handed /run to this user, so the profile gateways' scandir can still exist.
    runtime_dirs
    exit 0
fi
as_hermes() { s6-setuidgid hermes "$@"; }
mkdir -p "$HERMES_HOME"

valid_id() { case "$1" in '' | *[!0-9]*) return 1 ;; esac; [ "$1" -ge 1 ] && [ "$1" -le 65534 ]; }
gid=${HERMES_GID:-${PGID:-}}
uid=${HERMES_UID:-${PUID:-}}
if valid_id "$gid" && [ "$gid" != "$(id -g hermes)" ]; then
    log "hermes group -> $gid"
    groupmod -o -g "$gid" hermes || exit 1
fi
home=$(getent passwd hermes | cut -d: -f6)
[ -n "$home" ] || exit 1
# docker restart retains passwd. A killed boot may already have changed the
# UID, but left the image account pointing at its temporary directory.
case "$home" in
    /tmp/hermes-uid-remap.???????? | /nonexistent)
        home=/opt/data
        usermod -d "$home" hermes || exit 1 ;;
esac
if valid_id "$uid" && [ "$uid" != "$(id -u hermes)" ]; then
    log "hermes user -> $uid"
    # usermod re-owns everything under the passwd home, which is the whole volume: point the
    # home elsewhere for the change, then re-own only the build UID's files, once (below).
    staging=$(mktemp -d /tmp/hermes-uid-remap.XXXXXXXX) || exit 1
    status=0
    if usermod -d "$staging" hermes; then
        usermod -o -u "$uid" hermes || status=1
        usermod -d "$home" hermes || status=1
    else
        status=1
    fi
    rmdir "$staging"
    [ "$status" = 0 ] || exit 1
fi
hermes_uid=$(id -u hermes) || exit 1

# Files the image's build UID left on the volume belong to hermes's new UID. The walk is recorded
# only once it finished, so an interrupted one runs again; a volume as big as a NAS share is
# walked once per UID change, not on every boot.
build_uid=$(cat /etc/hermes/build-uid) || exit 1
marker="$HERMES_HOME/.hermes-uid-remap"
recorded=
if [ ! -L "$marker" ] && [ -f "$marker" ]; then
    recorded=$(dd if="$marker" bs=16 count=1 iflag=nofollow,nonblock status=none) || recorded=
fi
# A default-UID boot can create more files. Invalidate any earlier walk, including
# the one from a different UID when the new walk is interrupted.
if [ "$hermes_uid" = "$build_uid" ] || [ "$recorded" != "$hermes_uid" ]; then
    rm -f "$marker" || log "cannot clear $marker"
fi
if [ "$hermes_uid" != "$build_uid" ] && [ "$recorded" != "$hermes_uid" ]; then
    log "re-owning files of UID $build_uid in $HERMES_HOME"
    # Create exclusively. A link or pipe planted during the walk cannot redirect the write.
    if find "$HERMES_HOME" -xdev -user "$build_uid" -exec chown -h "$hermes_uid" {} + &&
        printf '%s\n' "$hermes_uid" | dd of="$marker" conv=excl oflag=nofollow,nonblock status=none; then
        chown -h hermes:hermes "$marker"
    else
        log "could not complete or record ownership repair, retrying at next boot"
    fi
fi

# Only what Hermes writes: the volume may be a host directory holding the user's own files.
[ -L "$HERMES_HOME" ] || chown hermes:hermes "$HERMES_HOME" 2>/dev/null || log "cannot chown $HERMES_HOME (rootless?)"
for sub in cron sessions logs hooks memories skills skins plans workspace home profiles pairing platforms \
    installs cache; do
    path="$HERMES_HOME/$sub"
    if [ -d "$path" ] && [ ! -L "$path" ] && find "$path" ! -user hermes -print -quit | grep -q .; then
        chown -R hermes:hermes "$path" 2>/dev/null || log "cannot chown $path"
    fi
done
for file in .env .env.lock config.yaml auth.json state.db state.db-wal state.db-shm gateway.pid gateway_state.json; do
    path="$HERMES_HOME/$file"
    if [ ! -L "$path" ] && [ -f "$path" ] && [ "$(stat -c %h "$path")" = 1 ]; then
        chown -h hermes:hermes "$path"
    fi
done

as_hermes mkdir -p "$HERMES_HOME/cron" "$HERMES_HOME/sessions" "$HERMES_HOME/logs" "$HERMES_HOME/hooks" \
    "$HERMES_HOME/memories" "$HERMES_HOME/skills" "$HERMES_HOME/skins" "$HERMES_HOME/plans" \
    "$HERMES_HOME/workspace" "$HERMES_HOME/home"
seed() { # NAME SOURCE
    [ -e "$HERMES_HOME/$1" ] || [ ! -f "$REPO/$2" ] || as_hermes cp "$REPO/$2" "$HERMES_HOME/$1"
}
seed config.yaml cli-config.yaml.example
seed SOUL.md SOUL.md
as_hermes /opt/hermes/store/python-*/bin/python3 -I /opt/hermes/docker/seed.py || log "API key setup failed"

# s6-setuidgid rebuilds the group list from /etc/group, so `--group-add` alone is lost: give the
# socket's GID a group entry and put hermes in it.
if [ -S /var/run/docker.sock ]; then
    sock_gid=$(stat -c %g /var/run/docker.sock)
    group=$(getent group "$sock_gid" | cut -d: -f1)
    if [ -z "$group" ]; then group=docker-host; groupadd -o -g "$sock_gid" "$group"; fi
    id -nG hermes | tr ' ' '\n' | grep -qx "$group" || usermod -aG "$group" hermes
fi

runtime_dirs
chown hermes:hermes "${XDG_RUNTIME_DIR:-/tmp/hermes-runtime}" /run/hermes-service
exit 0
