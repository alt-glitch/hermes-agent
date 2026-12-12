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

if [ -z "${TERMUX_VERSION:-}" ] || [ -z "${PREFIX:-}" ]; then
    echo "build-deb.sh: run on Termux, or pass --docker" >&2
    exit 1
fi
if [ -z "$version" ]; then
    # vX.Y.Z on a release, else 0~git<date>.<commit>, which sorts below every release.
    if tag=$(git -C "$repo" describe --tags --exact-match --match 'v[0-9]*' "$ref" 2>/dev/null); then
        version=${tag#v}
    else
        version="0~git$(git -C "$repo" log -1 --format=%cd --date=format:%Y%m%d "$ref").$(git -C "$repo" rev-parse --short "$ref")"
    fi
fi
python=$(sh "$repo/packaging/install.sh" --dir "$repo" --print-python)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
(cd "$repo/src" && PYTHONPATH="$repo/src" "$python" -s -m pm bundle --ref "$ref" --out "$work/payload")
launcher=$("$python" -c 'import json, sys; print(json.load(open(sys.argv[1]))["runtime"]["commands"]["hermes"])' \
    "$work/payload/manifest.json")

root=$work/root
mkdir -p "$root$PREFIX/lib" "$root$PREFIX/bin" "$root/DEBIAN"
mv "$work/payload" "$root$PREFIX/lib/hermes-agent"
printf 'apt\n' > "$root$PREFIX/lib/hermes-agent/.install_method"
# A script, not a symlink: the payload launcher finds its payload from its own path.
printf '#!%s/bin/sh\nexec %s/lib/hermes-agent/%s "$@"\n' "$PREFIX" "$PREFIX" "$launcher" > "$root$PREFIX/bin/hermes"
chmod 0755 "$root$PREFIX/bin/hermes"
cat > "$root/DEBIAN/control" <<CONTROL
Package: hermes-agent
Version: $version
Architecture: aarch64
Maintainer: Nous Research <noreply@nousresearch.com>
Homepage: https://hermes-agent.nousresearch.com
Description: Hermes Agent, the self-improving AI agent (self-contained: Python, Node and venv inside)
CONTROL
deb="$out/hermes-agent_${version}_aarch64.deb"
dpkg-deb --build --root-owner-group "$root" "$deb"
echo "built $deb"
