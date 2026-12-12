#!/bin/sh
# The image's entrypoint. As PID 1 it starts s6-overlay's /init, which runs the boot hook, starts
# the services and then runs main.sh with the container's command. Under another init (docker run
# --init, Fly Machines) /init cannot run: boot and run the command directly, without services.
if [ "$$" = 1 ]; then
    if [ -t 0 ] && [ -t 1 ]; then
        # An interactive `docker run -it` gives the terminal to the command, not to s6's logger.
        export S6_LOGGING="${S6_LOGGING:-2}" S6_CMD_USE_TERMINAL="${S6_CMD_USE_TERMINAL:-1}"
    fi
    export HERMES_S6_BOOT=1
    exec /init /opt/hermes/docker/main.sh "$@"
fi
echo "[hermes] running under another init, without supervised profile gateways" >&2
export PATH="/command:$PATH"
/opt/hermes/docker/boot.sh || exit 1
exec /opt/hermes/docker/main.sh "$@"
