#!/bin/sh
# A self-contained bundle of the commit checked out here, for this machine's platform:
#
#   packaging/bundle/build.sh [--format dmg|appimage|tar] [--ref REF] [--out DIR]
#
# `hermes pm bundle` stages the relocatable payload (repo, tool store, venv, launcher) for this
# machine's target; the platform tool wraps it:
#   dmg       (macOS default)  hdiutil: a compressed disk image with the payload as "Hermes Agent"
#   appimage  (Linux default)  appimagetool ($APPIMAGETOOL or on PATH): AppRun runs the launcher
#   tar       anywhere         hermes-<target>.tar.gz of the payload
# Local builds are unsigned; signing and notarization belong to the release pipeline. Windows:
# packaging/bundle/build.ps1.
set -eu
repo=$(cd "$(dirname "$0")/../.." && pwd)
format="" ref=HEAD out=$repo/dist
while [ $# -gt 0 ]; do
    case "$1" in
        --format) format=$2; shift ;;
        --ref) ref=$2; shift ;;
        --out) out=$2; shift ;;
        *) echo "usage: build.sh [--format dmg|appimage|tar] [--ref REF] [--out DIR]" >&2; exit 2 ;;
    esac
    shift
done
case "${format:-$(uname -s)}" in
    Darwin) format=dmg ;;
    Linux) format=appimage ;;
    dmg | appimage | tar) ;;
    *) echo "build.sh: --format must be dmg, appimage or tar" >&2; exit 2 ;;
esac
mkdir -p "$out"
out=$(cd "$out" && pwd)
work=$(mktemp -d)
work=$(cd "$work" && pwd)
trap 'rm -rf "$work"' EXIT

python=$(sh "$repo/packaging/install.sh" --dir "$repo" --print-python)
payload=$work/stage/payload
(cd "$repo/src" && PYTHONPATH="$repo/src" "$python" -s -m pm bundle --ref "$ref" --out "$payload")
read_manifest() { HERMES_INSTALL_LIB=1 sh -c '. "$1"; json_get "$2" "$3"' _ "$repo/packaging/install.sh" "$payload/manifest.json" "$1"; }
target=$(read_manifest target)
launcher=$(read_manifest runtime/commands/hermes)
commit=$(read_manifest commit)
short=$(git -C "$repo" rev-parse --verify --short --end-of-options "$commit^{commit}")
name="hermes-agent-$short-$target"
publish() { "$python" -I -B "$repo/packaging/bundle/publish.py" "$@"; }

case "$format" in
    tar)
        publish "$out/$name.tar.gz" tar -C "$work/stage" -czf @archive payload
        echo "built $out/$name.tar.gz" ;;
    dmg)
        mv "$payload" "$work/stage/Hermes Agent"
        publish "$out/$name.dmg" hdiutil create -volname "Hermes Agent" -srcfolder "$work/stage" -fs HFS+ -format UDZO @archive
        echo "built $out/$name.dmg" ;;
    appimage)
        tool=${APPIMAGETOOL:-$(command -v appimagetool || true)}
        [ -n "$tool" ] || { echo "build.sh: appimagetool not found (set APPIMAGETOOL)" >&2; exit 1; }
        case "$tool" in /*) ;; */*) tool="$PWD/$tool" ;; esac
        appdir=$work/Hermes.AppDir
        mkdir -p "$appdir"
        mv "$payload" "$appdir/payload"
        # shellcheck disable=SC2016  # AppRun expands APPDIR (set by the AppImage runtime) itself
        printf '#!/bin/sh\nexec "${APPDIR:-$(dirname "$0")}/payload/%s" "$@"\n' "$launcher" > "$appdir/AppRun"
        chmod +x "$appdir/AppRun"
        printf '[Desktop Entry]\nType=Application\nName=Hermes Agent\nExec=hermes\nIcon=hermes\nTerminal=true\nCategories=Development;\n' \
            > "$appdir/hermes.desktop"
        cp "$repo/assets/dmg-volume.png" "$appdir/hermes.png"
        case "$target" in linux-arm64*) arch=aarch64 ;; *) arch=x86_64 ;; esac
        ARCH=$arch publish "$out/$name.AppImage" "$tool" "$appdir" @archive
        echo "built $out/$name.AppImage" ;;
esac
