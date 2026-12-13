# syntax=docker/dockerfile:1
# The Hermes Agent image: `docker build -f packaging/docker/Dockerfile .` from a git checkout.
#
#   docker run -it -v ~/.hermes-docker:/opt/data nousresearch/hermes-agent            # chat
#   docker run -d -v ~/.hermes-docker:/opt/data nousresearch/hermes-agent gateway run
#   docker run ... -e HERMES_UID=$(id -u) -e HERMES_GID=$(id -g) ...   (or PUID/PGID)
#
# /opt/hermes is a `hermes pm bundle` payload (repo, tool store, relocatable venv), read-only at
# run time; every write goes to the /opt/data volume. s6-overlay is PID 1: it runs the boot hook
# (UID remap, volume ownership, first-run files), supervises the per-profile gateways,
# and runs the container's command as its main program, so the command's exit ends
# the container.

ARG DEBIAN=debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0

FROM ${DEBIAN} AS payload
RUN apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends ca-certificates curl git libatomic1 \
    && rm -rf /var/lib/apt/lists/*
COPY . /src
# pm needs only the standard library of Python 3.14 (the distribution's python3 is older): the
# installer fetches the pinned python-build-standalone from src/pm/lock.json, as it does for a user.
RUN cd /src/src \
    && python=$(HERMES_HOME=/tmp/pm-home HERMES_INSTALL_SYSTEM_PYTHON=0 sh /src/packaging/install.sh --print-python --dir /src) \
    && HERMES_HOME=/tmp/pm-home UV_CACHE_DIR=/tmp/uv-cache PYTHONPATH=/src/src \
       "$python" -s -m pm bundle --out /opt/hermes \
    && "$python" -c 'import json, sys; m = json.load(open("/opt/hermes/manifest.json")); \
sys.exit(None if m["runtime"]["commands"]["hermes"] == "bin/hermes" else "the payload launcher moved: update packaging/docker")' \
    && rm -rf /tmp/pm-home /tmp/uv-cache

FROM ${DEBIAN}
ARG TARGETARCH
ARG S6_OVERLAY_VERSION=3.2.3.0
ARG S6_NOARCH_SHA256=b720f9d9340efc8bb07528b9743813c836e4b02f8693d90241f047998b4c53cf
ARG S6_X86_64_SHA256=a93f02882c6ed46b21e7adb5c0add86154f01236c93cd82c7d682722e8840563
ARG S6_AARCH64_SHA256=0952056ff913482163cc30e35b2e944b507ba1025d78f5becbb89367bf344581
ARG S6_SYMLINKS_SHA256=a60dc5235de3ecbcf874b9c1f18d73263ab99b289b9329aa950e8729c4789f0e
# The second line is what the pinned Chromium links against; tmux backs interactive spawning;
# docker-cli drives a bind-mounted host daemon for the docker terminal backend.
RUN apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends ca-certificates curl git openssh-client procps tmux xz-utils \
       libatomic1 docker-cli iputils-ping \
       libasound2t64 libatk-bridge2.0-0t64 libatk1.0-0t64 libatspi2.0-0t64 libcairo2 libcups2t64 libdbus-1-3 \
       libgbm1 libglib2.0-0t64 libnspr4 libnss3 libpango-1.0-0 libx11-6 libxcb1 libxcomposite1 libxdamage1 \
       libxext6 libxfixes3 libxkbcommon0 libxrandr2 \
    && rm -rf /var/lib/apt/lists/*
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
        amd64) arch=x86_64 arch_sha=$S6_X86_64_SHA256 ;; \
        arm64) arch=aarch64 arch_sha=$S6_AARCH64_SHA256 ;; \
        *) echo "no s6-overlay for $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    base=https://github.com/just-containers/s6-overlay/releases/download/v$S6_OVERLAY_VERSION; \
    for pair in "noarch:$S6_NOARCH_SHA256" "$arch:$arch_sha" "symlinks-noarch:$S6_SYMLINKS_SHA256"; do \
        name=${pair%%:*}; \
        curl -fsSL --retry 5 --retry-all-errors -o /tmp/s6.tar.xz "$base/s6-overlay-$name.tar.xz"; \
        echo "${pair#*:}  /tmp/s6.tar.xz" | sha256sum -c -; \
        tar -C / -Jxpf /tmp/s6.tar.xz; \
    done; \
    rm /tmp/s6.tar.xz
# The build UID is recorded: after a remap, /etc/passwd no longer shows it.
RUN useradd -u 10000 -m -d /opt/data hermes \
    && mkdir -p /etc/hermes && id -u hermes > /etc/hermes/build-uid \
    && mkdir -p /tmp/hermes-runtime && chown hermes:hermes /tmp/hermes-runtime && chmod 0700 /tmp/hermes-runtime

COPY --from=payload /opt/hermes /opt/hermes
COPY --chmod=0755 packaging/docker/entrypoint.sh packaging/docker/main.sh packaging/docker/boot.sh /opt/hermes/docker/
COPY packaging/docker/seed.py packaging/docker/startup.py /opt/hermes/docker/
COPY --chmod=0755 packaging/docker/hermes /usr/local/bin/hermes
COPY packaging/docker/s6-rc.d/ /etc/s6-overlay/s6-rc.d/
RUN mkdir -p /etc/cont-init.d \
    && printf '#!/command/with-contenv /bin/sh\nexec /opt/hermes/docker/boot.sh\n' > /etc/cont-init.d/01-hermes \
    && chmod 0755 /etc/cont-init.d/01-hermes /etc/s6-overlay/s6-rc.d/profile-gateways/run \
    && printf 'docker\n' > /opt/hermes/.install_method

ENV HERMES_HOME=/opt/data \
    HERMES_WRITE_SAFE_ROOT=/opt/data \
    HERMES_DISABLE_LAZY_INSTALLS=1 \
    XDG_RUNTIME_DIR=/tmp/hermes-runtime \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/bin:/opt/data/.local/bin:/usr/sbin:/usr/bin:/sbin:/bin
WORKDIR /opt/hermes
VOLUME ["/opt/data"]
ENTRYPOINT ["/opt/hermes/docker/entrypoint.sh"]
CMD []
