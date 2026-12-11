#!/bin/sh
# Stand-in for pm's installer (packaging/install.sh) speaking its stage protocol, whose `command`
# stage installs a launcher for the REAL backend ($SETUP_HERMES), so the app that installed it
# runs on Hermes afterwards. Knobs: SETUP_INSTALL_FAIL=NAME fails that stage; SETUP_INSTALL_PAUSE
# sleeps that many seconds in each stage (so a test sees the stages run).
stage="" dir=""
while [ $# -gt 0 ]; do
    case "$1" in
        --manifest)
            printf '{"protocol_version":1,"stages":[%s,%s,%s]}\n' \
                '{"name":"repository","title":"Download Hermes Agent","category":"runtime","needs_user_input":false}' \
                '{"name":"command","title":"Install the hermes command","category":"runtime","needs_user_input":false}' \
                '{"name":"setup","title":"Configure API keys and settings","category":"configuration","needs_user_input":true}'
            exit 0 ;;
        --stage) stage=$2; shift ;;
        --dir) dir=$2; shift ;;
        --hermes-home | --branch | --commit) shift ;;
    esac
    shift
done
echo "setup stand-in: $stage starting"
echo "setup stand-in: $stage on stderr" >&2
sleep "${SETUP_INSTALL_PAUSE:-0}"
if [ "${SETUP_INSTALL_FAIL:-}" = "$stage" ]; then
    printf '{"ok":false,"stage":"%s","skipped":false,"reason":"the stand-in failed %s"}\n' "$stage" "$stage"
    exit 1
fi
case "$stage" in
    command)
        mkdir -p "$dir/.hermes/bin"
        printf '#!/bin/sh\nexec "%s" "$@"\n' "$SETUP_HERMES" > "$dir/.hermes/bin/hermes"
        chmod +x "$dir/.hermes/bin/hermes" ;;
    setup)
        printf '{"ok":true,"stage":"setup","skipped":true,"reason":"needs user input"}\n'
        exit 0 ;;
esac
printf '{"ok":true,"stage":"%s","skipped":false}\n' "$stage"
