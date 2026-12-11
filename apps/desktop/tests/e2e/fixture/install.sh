#!/bin/sh
# Stand-in for pm's installer (packaging/install.sh), speaking its stage protocol: --manifest, and
# --stage NAME --json [--non-interactive] [--dir D] [--hermes-home H]. The `command` stage puts a
# launcher at D/.hermes/bin/hermes that runs the stand-in backend. Knobs: STANDIN_INSTALL_FAIL=NAME
# fails that stage; STANDIN_INSTALL_SLOW=NAME makes that stage start a child and wait a minute.
fixture=$(cd "$(dirname "$0")" && pwd)
stage="" dir="" json=false non_interactive=false
while [ $# -gt 0 ]; do
    case "$1" in
        --manifest)
            printf '{"protocol_version":1,"stages":[%s,%s,%s,%s]}\n' \
                '{"name":"repository","title":"Download Hermes Agent","category":"runtime","needs_user_input":false}' \
                '{"name":"command","title":"Install the hermes command","category":"runtime","needs_user_input":false}' \
                '{"name":"setup","title":"Configure API keys and settings","category":"configuration","needs_user_input":true}' \
                '{"name":"complete","title":"Finish install","category":"runtime","needs_user_input":false}'
            exit 0 ;;
        --stage) stage=$2; shift ;;
        --dir) dir=$2; shift ;;
        --hermes-home | --branch | --commit) shift ;;
        --json) json=true ;;
        --non-interactive) non_interactive=true ;;
    esac
    shift
done
[ "$json" = true ] || exit 2
printf '\033[1;32m→\033[0m %s starting\n' "$stage"
echo "stand-in installer: $stage" >&2
if [ "${STANDIN_INSTALL_SLOW:-}" = "$stage" ]; then
    sleep 60 &
    echo "$!" > "$dir.slow-child.pid"
    wait
fi
if [ "${STANDIN_INSTALL_FAIL:-}" = "$stage" ]; then
    printf '{"ok":false,"stage":"%s","skipped":false,"reason":"the stand-in failed %s"}\n' "$stage" "$stage"
    exit 1
fi
case "$stage" in
    command)
        mkdir -p "$dir/.hermes/bin"
        printf '#!/bin/sh\nexec "%s/hermes" "$@"\n' "$fixture" > "$dir/.hermes/bin/hermes"
        chmod +x "$dir/.hermes/bin/hermes" ;;
    setup)
        if [ "$non_interactive" = true ]; then
            printf '{"ok":true,"stage":"setup","skipped":true,"reason":"needs user input"}\n'
            exit 0
        fi ;;
esac
printf '{"ok":true,"stage":"%s","skipped":false}\n' "$stage"
