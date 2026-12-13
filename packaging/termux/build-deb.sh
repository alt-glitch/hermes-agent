#!/bin/sh
# The Termux package (`pkg install hermes-agent`):
#
#   packaging/termux/build-deb.sh [--out DIR] [--version X.Y.Z] [--ref REF]   on aarch64 Termux
#   packaging/termux/build-deb.sh --docker [...]                              anywhere with docker
#
# `hermes pm bundle` stages the linux-arm64-bionic payload (repo, tool store, venv), which becomes
# $PREFIX/lib/hermes-agent with $PREFIX/bin/hermes running its launcher. The package depends on
# nothing: Python, Node and the venv ship inside. --docker runs the same build in the termux-docker
# image pinned in src/pm/lock.json (an arm64 host, or qemu binfmt on another).
set -eu
repo=$(cd "$(dirname "$0")/../.." && pwd)
out=$repo/dist version="" ref=HEAD docker=false
while [ $# -gt 0 ]; do
    case "$1" in
        --out) out=$2; shift ;;
        --version) version=$2; shift ;;
        --ref) ref=$2; shift ;;
        --docker) docker=true ;;
        *) echo "usage: build-deb.sh [--docker] [--out DIR] [--version X.Y.Z] [--ref REF]" >&2; exit 2 ;;
    esac
    shift
done
mkdir -p "$out"
out=$(cd "$out" && pwd)

if [ "$docker" = true ]; then
    image=$(HERMES_INSTALL_LIB=1 sh -c '. "$1"; json_get "$2" "packages/termux-docker/artifacts/linux-arm64-bionic/url"' \
        _ "$repo/packaging/install.sh" "$repo/src/pm/lock.json")
    image=${image#docker://}
    exec docker run --rm --platform linux/arm64 -v "$repo:/repo:ro" -v "$out:/out" "$image" \
        sh -c 'pkg install -y git python >/dev/null && git config --global --add safe.directory /repo &&
               sh /repo/packaging/termux/build-deb.sh --out /out --ref "$1" ${2:+--version "$2"}' _ "$ref" "$version"
fi

if [ -z "${TERMUX_VERSION:-}" ] || [ "${PREFIX:-}" != /data/data/com.termux/files/usr ]; then
    echo "build-deb.sh: run on Termux with its default prefix, or pass --docker" >&2
    exit 1
fi
commit=$(git -C "$repo" rev-parse --verify --end-of-options "$ref^{commit}")
case $version in
    '') ;;
    [!0-9]* | *[!0-9A-Za-z:.+~-]*) echo "build-deb.sh: invalid version" >&2; exit 2 ;;
esac
python=$(sh "$repo/packaging/install.sh" --dir "$repo" --print-python)
work=$(mktemp -d)
cd "$work"
work=$(pwd -P)
# Keep the actual directory open as cwd so a failed build cannot remove a replacement.
own_stage() {
    [ ! -L "$work" ] || return 1
    pinned=$(pwd -P && ls -di .) || return 1
    current=$(cd "$work" && pwd -P && ls -di .) || return 1
    [ "$pinned" = "$current" ]
}
cleanup() { if own_stage; then rm -rf "$work"; fi; }
trap cleanup EXIT
(cd "$repo/src" && PYTHONPATH="$repo/src" "$python" -s -m pm bundle --ref "$commit" --out "$work/payload")
own_stage || { echo "build-deb.sh: staging directory changed" >&2; exit 1; }
version=$("$python" -I -B "$repo/packaging/termux/stage.py" "$work" "$repo" "$commit" "$version")
deb="$out/hermes-agent_${version}_aarch64.deb"
"$python" -I -B "$repo/packaging/bundle/publish.py" "$deb" dpkg-deb --build --root-owner-group "$work/root" @archive
echo "built $deb"
