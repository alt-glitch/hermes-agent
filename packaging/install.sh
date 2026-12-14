#!/bin/sh
# shellcheck disable=SC2015,SC2016  # `a && b || fail` and literal $VARs in rc lines are meant
# Hermes Agent installer for Linux, macOS and Termux.
#
#   curl -fsSL https://hermes-agent.nousresearch.com/install.sh | sh
#   curl -fsSL https://hermes-agent.nousresearch.com/install.sh | sh -s -- --skip-browser
#
# Clones Hermes into $HERMES_HOME/hermes-agent, finds or downloads a Python >= 3.14 to run pm,
# lets pm install the pinned tools and the Python environment, links ~/.local/bin/hermes, and
# prepares the data directory. Re-running converges: it moves a clean checkout forward, and when
# pm fails after the move it puts the checkout back, so the install that worked keeps working.
# `hermes` lands on PATH only once it runs.
#
# Options (PowerShell spellings such as -NonInteractive are accepted too):
#   --channel stable|main  stable (default for the official repository's main branch): the latest
#                          vX.Y.Z release; main: every commit. Also HERMES_INSTALL_CHANNEL.
#   --branch NAME          follow branch NAME (default main)
#   --commit SHA           install exactly SHA (must be on --branch)
#   --dir PATH             the checkout (default $HERMES_HOME/hermes-agent; HERMES_INSTALL_DIR)
#   --hermes-home PATH     the data directory (default ~/.hermes; HERMES_HOME)
#   --skip-browser         leave the browser (Chromium) out, now and on later updates; undo with
#                          `hermes pm install chromium`. Alias: --no-playwright
#   --skip-computer-use    leave the computer-use driver out; undo with `hermes pm install cua-driver`
#   --include-desktop     build Hermes Desktop from source (also done on a repair of an existing app)
#   --non-interactive      skip the stages that ask questions (setup, gateway). Alias: --skip-setup
#   --install-gateway-service | --no-gateway-service
#                          run the gateway at login (best effort), or record that you do not want it
#   --print-python         print a Python that can run pm for --dir, downloading it if needed
#   --manifest             print the stage list as JSON (Hermes-Setup)
#   --stage NAME [--json]  run one stage; --json ends with one result line (Hermes-Setup)
#
# Environment: HERMES_REPO_URL is the git URL to clone, and may be a local path or file:// URL
# (an offline install from a local repository). HERMES_INSTALL_SYSTEM_PYTHON=0 ignores the
# Pythons on PATH and uses the pinned build from src/pm/lock.json.
# Sourcing with HERMES_INSTALL_LIB=1 defines the functions (detect_libc_of FILE, ...) and runs nothing.

set -u

say() { printf '%s %s\n' "→" "$*"; }
ok() { printf '%s %s\n' "✓" "$*"; }
warn() { printf '%s %s\n' "⚠" "$*" >&2; }
fail() { STAGE_REASON=$1; printf '%s %s\n' "✗" "$1" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }

# The libc of FILE from the first dynamic loader name in its first 64 KiB: `musl` when ld-musl-
# comes first, `glibc` when ld-linux does, nothing when neither appears. The same rule as pm's
# `libc_of_loader_bytes` (src/pm/artifacts/target.py), so the installer and pm agree on the target. Both
# names use only [a-z-], so mapping every other byte to a newline keeps their offsets and order.
detect_libc_of() {
    dd if="$1" bs=65536 count=1 2>/dev/null | LC_ALL=C tr -c 'a-z-' '\n' \
        | LC_ALL=C grep -o -e 'ld-musl-' -e 'ld-linux' | head -n 1 \
        | sed -e 's/^ld-musl-$/musl/' -e 's/^ld-linux$/glibc/'
}

detect_libc() {
    if [ -n "${TERMUX_VERSION:-}" ] || [ "$(uname -o 2>/dev/null)" = Android ]; then
        echo bionic
        return
    fi
    libc=$(detect_libc_of /bin/sh)
    echo "${libc:-glibc}"
}

# This host as a src/pm/lock.json target, the way pm's `_target.detect` names it.
detect_target() {
    case "$(uname -m)" in
        x86_64 | amd64) arch=x64 ;;
        aarch64 | arm64) arch=arm64 ;;
        *) return 1 ;;
    esac
    case "$(uname -s)" in
        Darwin)
            # Under Rosetta uname reports x86_64; the native build is the one to install.
            [ "$(sysctl -n sysctl.proc_translated 2>/dev/null)" = 1 ] && arch=arm64
            echo "darwin-$arch" ;;
        Linux)
            case "$(detect_libc)" in
                bionic) if [ "$arch" = arm64 ]; then echo linux-arm64-bionic; else echo linux-x64; fi ;;
                musl) echo "linux-$arch-musl" ;;
                *) echo "linux-$arch" ;;
            esac ;;
        *) return 1 ;;
    esac
}

# json_get FILE A/B/C: the scalar at that key path (array items are numbered from 0). A small
# tokenizer rather than line matching, so it does not depend on how the JSON is laid out.
json_get() {
    awk -v want="$2" '
        { text = text $0 "\n" }
        function found(v,   path, d) {
            path = key[1]
            for (d = 2; d <= depth; d++) path = path "/" key[d]
            if (path == want) { print v; exit }
        }
        END {
            n = length(text); i = 1; depth = 0
            while (i <= n) {
                c = substr(text, i, 1)
                if (c == "{") { depth++; kind[depth] = "o"; key[depth] = ""; want_key[depth] = 1; i++ }
                else if (c == "[") { depth++; kind[depth] = "a"; key[depth] = 0; i++ }
                else if (c == "}" || c == "]") { depth--; i++ }
                else if (c == ",") { if (kind[depth] == "a") key[depth]++; else want_key[depth] = 1; i++ }
                else if (c == ":") { want_key[depth] = 0; i++ }
                else if (c == "\"") {
                    s = ""; i++
                    while (i <= n && (c = substr(text, i, 1)) != "\"") {
                        if (c == "\\") { i++; c = substr(text, i, 1) }
                        s = s c; i++
                    }
                    i++
                    if (kind[depth] == "o" && want_key[depth]) key[depth] = s; else found(s)
                }
                else if (c ~ /[-0-9a-z]/) {
                    s = ""
                    while (i <= n && (c = substr(text, i, 1)) ~ /[-+.0-9a-zA-Z]/) { s = s c; i++ }
                    found(s)
                }
                else i++
            }
        }' "$1"
}

sha256_of() {
    if has sha256sum; then sha256sum "$1" | cut -d' ' -f1
    elif has shasum; then shasum -a 256 "$1" | cut -d' ' -f1
    else openssl dgst -sha256 "$1" | sed 's/.*= *//'
    fi
}

download() { # URL FILE
    if has curl; then curl -fL --retry 3 --connect-timeout 20 -sS -o "$2" "$1"
    elif has wget; then wget -q -O "$2" "$1"
    else fail "curl or wget is required to download $1"
    fi
}

# The data root above a profile home, and the tool store pm uses (src/pm/layout.py).
data_root() {
    parent=$(dirname "$HERMES_HOME")
    if [ "$(basename "$parent")" = profiles ]; then dirname "$parent"; else printf '%s\n' "$HERMES_HOME"; fi
}
store_dir() { printf '%s\n' "${HERMES_RUNTIME_DIR:-$(data_root)/tools}"; }

check_pin() {
    case "$1" in *[!0-9a-f]*) fail "invalid sha256 pin" ;; esac
    [ "${#1}" -eq 64 ] || fail "invalid sha256 pin"
}

# fetch_pinned URL SHA256 MIRROR_FILE: verify even a cache hit before unpacking a bootstrap runtime.
fetch_pinned() {
    check_pin "$2"
    downloads="$(store_dir)/.downloads"
    FETCHED="$downloads/$2"
    if [ -L "$FETCHED" ] || [ -d "$FETCHED" ]; then fail "expected a regular file at $FETCHED"; fi
    if [ -f "$FETCHED" ] && [ "$(sha256_of "$FETCHED")" = "$2" ]; then return 0; fi
    mkdir -p "$downloads" || fail "cannot create $downloads"
    part=$(mktemp "$downloads/.$2.installer-XXXXXXXX") || fail "cannot create a download in $downloads"
    mirror=""
    if [ -f "$3" ]; then
        mirror="$(json_get "$3" origin)/$(json_get "$3" prefix)$2"
    fi
    say "Downloading $1"
    if ! download "$1" "$part"; then
        rm -f "$part"
        { [ -n "$mirror" ] && download "$mirror" "$part"; } || { rm -f "$part"; fail "could not download $1"; }
    fi
    got=$(sha256_of "$part")
    [ "$got" = "$2" ] || { rm -f "$part"; fail "sha256 mismatch for $1: got $got, pinned $2"; }
    mv -f "$part" "$FETCHED" || fail "cannot write $FETCHED"
}

python_ok() { # a Python >= 3.14 that runs: pm's source uses 3.14's lazy annotations, like the rest of the tree
    "$1" -c 'import sys; sys.exit(sys.version_info < (3, 14))' >/dev/null 2>&1
}

bootstrap_owned() {
    [ ! -L "$staging" ] || return 1
    pinned=$(pwd -P && ls -di .) || return 1
    current=$(cd "$staging" && pwd -P && ls -di .) || return 1
    [ "$pinned" = "$current" ]
}
release_bootstrap() { if bootstrap_owned; then rm -rf "$staging"; fi; }

# Sets BOOT_PY to a Python that can run pm for the checkout $1: one on PATH, else pm's own store
# Python from an earlier install, else the pinned python-build-standalone build named in the
# checkout's src/pm/lock.json, downloaded, verified and unpacked beside the store.
bootstrap_python() {
    BOOT_PY=""
    if [ "${HERMES_INSTALL_SYSTEM_PYTHON:-1}" != 0 ]; then
        for name in python3.14 python3 python; do
            candidate=$(command -v "$name" 2>/dev/null) || continue
            # macOS's /usr/bin/python3 is a stub that opens an install dialog without the CLT.
            [ "$(uname -s)" = Darwin ] && [ "$candidate" = /usr/bin/python3 ] && continue
            if python_ok "$candidate"; then BOOT_PY=$candidate; return 0; fi
        done
    fi
    for candidate in "$(store_dir)"/python-*/bin/python3; do
        if [ -x "$candidate" ] && python_ok "$candidate"; then BOOT_PY=$candidate; return 0; fi
    done
    if [ -n "${TERMUX_VERSION:-}" ]; then
        say "Installing Python with pkg"
        pkg install -y python >&2 || fail "pkg install python failed"
        python_ok "$PREFIX/bin/python3" || fail "Termux's python3 is older than 3.14; run pkg upgrade"
        BOOT_PY="$PREFIX/bin/python3"
        return 0
    fi
    target=$(detect_target) || fail "unsupported platform: $(uname -s) $(uname -m)"
    lock="$1/src/pm/lock.json"
    [ -f "$lock" ] || fail "$lock is missing: $1 is not a Hermes checkout this installer understands"
    url=$(json_get "$lock" "packages/python/artifacts/$target/url")
    sha=$(json_get "$lock" "packages/python/artifacts/$target/sha256")
    [ -n "$url" ] && [ -n "$sha" ] || fail "src/pm/lock.json pins no Python for $target"
    check_pin "$sha"
    cache="$(data_root)/cache/bootstrap"
    dest="$cache/python-$(printf '%.12s' "$sha")"
    # A path returned by --print-python may be in use long after this script exits.
    # Reuse a working older install or a completed export. Ignore interrupted jobs.
    for candidate in "$dest" "$dest".export-*; do
        [ -d "$candidate" ] && [ ! -L "$candidate" ] && [ ! -L "$candidate/python" ] \
            && [ ! -L "$candidate/python/bin" ] || continue
        if [ "$candidate" != "$dest" ]; then
            [ -f "$candidate/.ready" ] && [ ! -L "$candidate/.ready" ] \
                && printf '%s\n' "$sha" | cmp -s - "$candidate/.ready" || continue
        fi
        if python_ok "$candidate/python/bin/python3"; then BOOT_PY=$candidate/python/bin/python3; return 0; fi
    done
    fetch_pinned "$url" "$sha" "$1/src/pm/artifact-mirror.json"
    mkdir -p "$cache" || fail "cannot create $cache"
    staging=$(mktemp -d "$dest.$2-XXXXXXXX") || fail "cannot create a bootstrap folder in $cache"
    # Both callers run in their own shell. Pin the directory before extraction
    # and leave another process's files untouched if the name is replaced.
    case "$FETCHED" in /*) ;; *) FETCHED="$PWD/$FETCHED" ;; esac
    cd "$staging" || fail "cannot enter $staging"
    trap release_bootstrap EXIT
    # -o: never restore the archive's owner (as root that would hand the tree to its builder).
    tar -o -xzf "$FETCHED" -C . || fail "cannot unpack $FETCHED"
    BOOT_PY="$staging/python/bin/python3"
    python_ok ./python/bin/python3 || fail "the pinned Python does not run on this host"
    bootstrap_owned || fail "bootstrap directory changed during install"
    if [ "$2" = export ]; then
        printf '%s\n' "$sha" > .ready || fail "cannot mark $staging ready"
        trap - EXIT
    fi
}

# pm, run by the bootstrap Python from the checkout's own source, as `hermes pm` would run it.
run_pm() {
    bootstrap_python "$INSTALL_DIR" install
    (cd "$INSTALL_DIR/src" && env -u PYTHONHOME PYTHONPATH="$INSTALL_DIR/src" "$BOOT_PY" -s -m pm "$@")
}

# --- the stages -------------------------------------------------------------------------------

# config comes before python-deps, so the new `hermes` is tried against the files it will read.
STAGES="prerequisites repository config python-deps command setup gateway complete"

stage_title() {
    case "$1" in
        prerequisites) echo "System prerequisites|runtime|false" ;;
        repository) echo "Download Hermes Agent|runtime|false" ;;
        python-deps) echo "Install tools and Python dependencies|runtime|false" ;;
        config) echo "Prepare config and skills|configuration|false" ;;
        command) echo "Install the hermes command|runtime|false" ;;
        setup) echo "Configure API keys and settings|configuration|true" ;;
        gateway) echo "Configure gateway service|configuration|true" ;;
        complete) echo "Finish install|runtime|false" ;;
    esac
}

print_manifest() {
    printf '{"protocol_version":1,"stages":['
    sep=""
    for name in $STAGES; do
        IFS='|' read -r title category needs <<EOF
$(stage_title "$name")
EOF
        printf '%s{"name":"%s","title":"%s","category":"%s","needs_user_input":%s}' \
            "$sep" "$name" "$title" "$category" "$needs"
        sep=","
    done
    printf ']}\n'
}

# A system library the pinned Node.js links against: present, installed, or a precise remedy.
ensure_system_lib() { # FILE PACKAGE-per-manager...
    for dir in /lib /lib64 /usr/lib /usr/lib64 /lib/*-linux-* /usr/lib/*-linux-*; do
        [ -e "$dir/$1" ] && return 0
    done
    if has apt-get; then cmd="apt-get install -y $2"
    elif has dnf; then cmd="dnf install -y $3"
    elif has yum; then cmd="yum install -y $3"
    elif has zypper; then cmd="zypper install -y $2"
    elif has pacman; then cmd="pacman -S --noconfirm $4"
    elif has apk; then cmd="apk add $5"
    else fail "Node.js needs $1; install it with your package manager and re-run"
    fi
    if [ "$(id -u)" = 0 ]; then
        say "Installing $1: $cmd"
        $cmd || fail "could not install $1: $cmd"
    elif has sudo && [ "$NON_INTERACTIVE" = false ] && has_terminal; then
        say "Node.js needs $1; sudo may ask for your password"
        # shellcheck disable=SC2086,SC2024  # word splitting is meant; the tty is for sudo's prompt
        sudo $cmd </dev/tty || fail "could not install $1: sudo $cmd"
    else
        fail "Node.js needs $1. Install it (sudo $cmd) and re-run"
    fi
}

has_terminal() { (: </dev/tty) 2>/dev/null; }

stage_prerequisites() {
    case "$(uname -s)" in
        Linux | Darwin) ;;
        *) fail "unsupported platform: $(uname -s). On Windows use install.ps1" ;;
    esac
    target=$(detect_target) || fail "unsupported architecture: $(uname -m)"
    if [ -n "${TERMUX_VERSION:-}" ] && ! has git; then
        pkg install -y git || fail "pkg install git failed"
    fi
    if [ "$(uname -s)" = Darwin ] && has git && ! git --version >/dev/null 2>&1; then
        # /usr/bin/git is a stub until Apple's Command Line Tools are installed.
        xcode-select --install >/dev/null 2>&1
        fail "git needs Apple's Command Line Tools: finish the install dialog (or run xcode-select --install), then re-run"
    fi
    has git || fail "git is required; install it with your system package manager"
    has tar || fail "tar is required"
    has curl || has wget || fail "curl or wget is required"
    case "$target" in
        linux-*-musl) ensure_system_lib libstdc++.so.6 libstdc++6 libstdc++ gcc-libs libstdc++ ;;
        linux-x64 | linux-arm64) ensure_system_lib libatomic.so.1 libatomic1 libatomic gcc-libs libatomic ;;
    esac
    ok "prerequisites ($target)"
}

official_repo() {
    printf '%s' "$1" | tr '[:upper:]' '[:lower:]' \
        | grep -Eq '^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)nousresearch/hermes-agent(\.git)?/?$'
}

# The release to install, empty to follow the branch, or "-" when stable applies but no release
# answered. $1 is the repository URL.
stable_release() {
    [ -z "$COMMIT" ] || return 0
    case "$CHANNEL" in
        main) return 0 ;;
        stable) ;;
        *) [ "$BRANCH" = main ] && official_repo "$1" || return 0 ;;
    esac
    tag=$(git ls-remote --tags --refs "$1" 'refs/tags/v*' 2>/dev/null | sed 's#.*refs/tags/##' \
        | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sed 's/^v//' | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1)
    printf '%s' "${tag:+v$tag}"
    [ -n "$tag" ] || printf -- '-'
}

# git that never forks a detached gc or maintenance child (main ea665a911d): one would keep writing into
# .git after the installer ends, under an update or an uninstall that removes the checkout.
git_held() { git -c gc.autoDetach=false -c maintenance.auto=false "$@"; }
git_in() { git_held -C "$INSTALL_DIR" "$@"; }

stage_repository() {
    if [ -e "$INSTALL_DIR/.git" ] && ! GIT_CEILING_DIRECTORIES=$(dirname "$INSTALL_DIR") \
            git_in rev-parse --verify -q HEAD >/dev/null 2>&1; then
        aside="$INSTALL_DIR.broken-$(date -u +%Y%m%d-%H%M%S)"
        warn "$INSTALL_DIR is not a usable git checkout; moving it aside to $aside"
        mv "$INSTALL_DIR" "$aside" || fail "cannot move $INSTALL_DIR aside"
    fi
    if [ -d "$INSTALL_DIR/.git" ]; then update_checkout; else clone_checkout; fi
}

clone_checkout() {
    if [ -e "$INSTALL_DIR" ]; then
        [ -d "$INSTALL_DIR" ] && [ -z "$(ls -A "$INSTALL_DIR")" ] \
            || fail "$INSTALL_DIR exists and is not a Hermes checkout; move it aside or pass --dir"
        rmdir "$INSTALL_DIR"
    fi
    release=$(stable_release "$REPO_URL")
    [ "$release" != - ] || fail "could not look up the latest stable release; re-run, or pass --channel main"
    parent=$(dirname "$INSTALL_DIR")
    mkdir -p "$parent" || fail "cannot create $parent"
    # Cloned beside the destination and renamed into place: an interrupted clone is never mistaken
    # for a checkout.
    staged=$(mktemp -d "$parent/.hermes-clone.XXXXXX") || fail "cannot create a directory in $parent"
    tree="$staged/tree"
    for attempt in 1 2 3; do
        say "Cloning $REPO_URL ($BRANCH)"
        git_held clone -q --filter=blob:none --no-checkout --branch "$BRANCH" "$REPO_URL" "$tree" 2>&1 && break
        rm -rf "$tree"
        [ "$attempt" = 3 ] && { rm -rf "$staged"; fail "git clone of $REPO_URL failed"; }
        sleep $((attempt * 5))
    done
    ref="origin/$BRANCH"
    if [ -n "$COMMIT" ]; then
        git_held -C "$tree" merge-base --is-ancestor "$COMMIT" "origin/$BRANCH" 2>/dev/null \
            || { rm -rf "$staged"; fail "commit $COMMIT is not on branch $BRANCH"; }
        ref=$COMMIT
    elif [ -n "$release" ]; then
        git_held -C "$tree" fetch -q origin "+refs/tags/$release:refs/tags/$release" \
            || { rm -rf "$staged"; fail "could not fetch $release"; }
        ref=$release
        say "Installing the latest stable release ($release); --channel main follows every commit"
    fi
    if [ "$ref" = "origin/$BRANCH" ]; then
        git_held -C "$tree" reset -q --hard HEAD
    else
        git_held -C "$tree" checkout -q --detach "$ref"
    fi || { rm -rf "$staged"; fail "could not check out $ref"; }
    mv "$tree" "$INSTALL_DIR" || { rm -rf "$staged"; fail "cannot move the clone to $INSTALL_DIR"; }
    rmdir "$staged"
    ok "Hermes Agent cloned into $INSTALL_DIR"
}

# Branch names contain no whitespace and cannot start with '-'. A lone '-' means detached.
current_branch() {
    head=$(git_in symbolic-ref -q HEAD) || head=-
    printf '%s' "${head#refs/heads/}"
}

receipt_path() {
    state="$INSTALL_DIR/.hermes"
    file="$state/install-rollback"
    [ ! -L "$state" ] && [ ! -L "$file" ] || return 1
    [ -e "$file" ] || return 0
    # v1 held only the starting commit and branch. Recognize those receipts
    # for cleanup, but never use them to move an unverified checkout.
    [ -f "$file" ] && awk '
        function sha(s) { return (length(s)==40 || length(s)==64) && s ~ /^[0-9a-f]+$/ }
        NR == 1 { valid = (NF <= 2 && sha($1)) || (NF == 5 && $1 == "v2" && sha($2) && sha($4)) }
        END { exit !(NR == 1 && valid) }' "$file"
}

same_receipt() { receipt_path && [ -f "$file" ] && [ "$(cat "$file")" = "$pending" ]; }

# Seal the intended move before changing HEAD. An interrupted or failed checkout
# cannot authorize a rollback unless it reached exactly this commit and branch.
record_move() {
    target=$(git_in rev-parse --verify --end-of-options "$1^{commit}") || fail "unknown update target"
    if [ "$before" = "$target" ] && [ "$branch_before" = "$2" ]; then return 0; fi
    receipt_path || fail "unsafe rollback path: $file"
    mkdir -p "$state" || fail "cannot prepare $state"
    part=$(mktemp "$state/.install-rollback.XXXXXXXX") || fail "cannot stage $file"
    if ! printf 'v2 %s %s %s %s\n' "$before" "$branch_before" "$target" "$2" > "$part" \
            || ! receipt_path || ! mv -f "$part" "$file"; then
        rm -f "$part"
        fail "cannot record rollback in $file"
    fi
}

# Move a clean checkout forward (never over local work), remembering where it was so
# python-deps can put it back if an update cannot be installed.
update_checkout() {
    [ -z "${HERMES_REPO_URL:-}" ] || git_in remote set-url origin "$REPO_URL" || fail "cannot set origin"
    changes=$(git_in status --porcelain --untracked-files=no) || fail "cannot inspect checkout"
    if [ -n "$changes" ]; then
        warn "$INSTALL_DIR has local changes; leaving its code as it is (\`hermes update\` moves it)"
        return 0
    fi
    before=$(git_in rev-parse HEAD) || fail "cannot identify installed commit"
    branch_before=$(current_branch)
    release=$(stable_release "$(git_in config --get remote.origin.url)")
    if [ "$release" = - ]; then
        warn "could not look up the latest stable release; keeping the checkout where it is"
        return 0
    elif [ -n "$release" ]; then
        git_in fetch -q origin "+refs/tags/$release:refs/tags/$release" || fail "could not fetch $release"
        if git_in merge-base --is-ancestor HEAD "refs/tags/$release"; then
            record_move "refs/tags/$release" -
            git_in checkout -q --no-overwrite-ignore --detach "$target" || fail "could not check out $release"
        else
            say "Keeping the checkout: it is not behind $release"
        fi
    else
        git_in check-ref-format "refs/heads/$BRANCH" || fail "invalid branch name"
        case "$BRANCH" in -*) fail "invalid branch name" ;; esac
        remote="refs/remotes/origin/$BRANCH"
        git_in fetch -q origin "+refs/heads/$BRANCH:$remote" || fail "git fetch failed"
        if [ -n "$COMMIT" ]; then
            requested=$(git_in rev-parse --verify --end-of-options "$COMMIT^{commit}") || fail "invalid commit"
            git_in merge-base --is-ancestor "$requested" "$remote" || fail "commit $COMMIT is not on branch $BRANCH"
            record_move "$requested" -
            git_in checkout -q --no-overwrite-ignore --detach "$target" || fail "could not check out $COMMIT"
        elif [ "$branch_before" = "$BRANCH" ]; then
            if git_in merge-base --is-ancestor HEAD "$remote"; then
                record_move "$remote" "$BRANCH"
                git_in merge --ff-only --no-overwrite-ignore -q "$target" || fail "could not update $BRANCH"
            elif ! git_in merge-base --is-ancestor "$remote" HEAD; then
                warn "$BRANCH has diverged from origin/$BRANCH; keeping it (\`hermes update\` decides)"
            fi
        elif git_in show-ref --verify -q "refs/heads/$BRANCH"; then
            record_move "$remote" "$BRANCH"
            git_in checkout -q --no-overwrite-ignore "$BRANCH" &&
                git_in merge --ff-only --no-overwrite-ignore -q "$target" || fail "could not move to $BRANCH"
        else
            record_move "$remote" "$BRANCH"
            git_in checkout -q --no-overwrite-ignore -b "$BRANCH" "$target" || fail "could not check out $BRANCH"
            git_in branch -q --set-upstream-to "$remote" "$BRANCH" || fail "could not track $BRANCH"
        fi
    fi
    if [ "$(git_in rev-parse HEAD)" != "$before" ]; then
        ok "checkout moved to $(git_in rev-parse --short HEAD)"
    else
        ok "checkout is current"
    fi
}

restore_move() {
    read -r schema before old_branch after new_branch < "$file" || return 1
    [ "$schema" = v2 ] && [ "$(current_branch)" = "$new_branch" ] || return 1
    [ "$(git_in rev-parse HEAD)" = "$after" ] || return 1
    case "$before" in "" | *[!0-9a-f]*) return 1 ;; esac
    [ "$(git_in rev-parse --verify "$before^{commit}")" = "$before" ] || return 1
    changes=$(git_in status --porcelain --untracked-files=no) || return 1
    [ -z "$changes" ] || return 1
    if [ "$old_branch" = - ]; then
        git_in checkout -q --no-overwrite-ignore --detach "$before"
        return
    fi
    case "$old_branch" in -*) return 1 ;; esac
    ref="refs/heads/$old_branch"
    git_in check-ref-format "$ref" || return 1
    if [ "$old_branch" = "$new_branch" ]; then
        # checkout -B would reset a user's new commit. Detach first, then change
        # the branch only if its current tip still matches the installed update.
        git_in checkout -q --no-overwrite-ignore --detach "$before" || return 1
        git_in update-ref "$ref" "$before" "$after" || return 1
    else
        [ "$(git_in rev-parse --verify "$ref")" = "$before" ] || return 1
    fi
    git_in checkout -q --no-overwrite-ignore "$old_branch"
}

rollback_checkout() {
    same_receipt || return 0
    if restore_move; then
        same_receipt && rm -f "$file"
        warn "the checkout is back at $(git_in rev-parse --short HEAD), the code that was installed"
    else
        warn "could not safely restore this checkout; inspect $file before retrying"
    fi
}

stage_python_deps() {
    [ -f "$INSTALL_DIR/src/pm/lock.json" ] || fail "$INSTALL_DIR has no src/pm: not a checkout this installer can set up"
    receipt_path || fail "unsafe rollback path: $file"
    pending=""
    if [ -f "$file" ]; then pending=$(cat "$file") || fail "cannot read $file"; fi
    set -- install
    [ "$SKIP_BROWSER" = false ] || set -- "$@" --without chromium
    [ "$SKIP_COMPUTER_USE" = false ] || set -- "$@" --without cua-driver
    launcher="$INSTALL_DIR/.hermes/bin/hermes"
    # In a subshell, so a failure anywhere (no Python, pm, the new launcher) reaches the rollback.
    if (run_pm "$@") && "$launcher" --version >/dev/null; then
        same_receipt && rm -f "$file"
        ok "tools and Python environment installed"
    else
        rollback_checkout
        fail "pm install failed; re-run the installer to retry"
    fi
}

stage_config() {
    for dir in cron sessions logs pairing hooks image_cache audio_cache memories skills; do
        mkdir -p "$HERMES_HOME/$dir" || fail "cannot create $HERMES_HOME/$dir"
    done
    if [ ! -f "$HERMES_HOME/.env" ]; then
        (umask 077 && { cp "$INSTALL_DIR/.env.example" "$HERMES_HOME/.env" 2>/dev/null || : > "$HERMES_HOME/.env"; })
    fi
    chmod 600 "$HERMES_HOME/.env"
    if [ ! -f "$HERMES_HOME/config.yaml" ] && [ -f "$INSTALL_DIR/cli-config.yaml.example" ]; then
        cp "$INSTALL_DIR/cli-config.yaml.example" "$HERMES_HOME/config.yaml"
    fi
    ok "config prepared in $HERMES_HOME"
}

# The guarded line keeps a login shell that reads two rc files from adding ~/.local/bin twice.
PATH_LINE='case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac'

add_path_line() { # RC LINE
    pattern='^[[:space:]]*(export[[:space:]]+)?PATH=.*\.local/bin'
    case "$1" in */config.fish) pattern='^[[:space:]]*fish_add_path.*\.local/bin' ;; esac
    if [ -f "$1" ] && { grep -Fxq "$2" "$1" || grep -Eq "$pattern" "$1"; }; then return 0; fi
    mkdir -p "$(dirname "$1")" && printf '\n# Hermes Agent command\n%s\n' "$2" >> "$1" \
        || fail "cannot update PATH in $1"
    ok "added ~/.local/bin to PATH in $1"
}

desktop_present() {
    for folder in linux-unpacked linux-arm64-unpacked mac mac-arm64 win-unpacked win-ia32-unpacked win-arm64-unpacked; do
        [ -d "$INSTALL_DIR/apps/desktop/release/$folder" ] && return 0
        [ -d "$INSTALL_DIR/apps/desktop/release/.previous/$folder" ] && return 0
    done
    return 1
}

stage_command() {
    launcher="$INSTALL_DIR/.hermes/bin/hermes"
    # python-deps ran it; a launcher that is not there means that stage did not finish.
    [ -f "$launcher" ] && [ -x "$launcher" ] || fail "$launcher is missing; run the python-deps stage first"
    if [ "$INCLUDE_DESKTOP" = true ] || desktop_present; then
        say "Preparing Hermes Desktop"
        (cd "$INSTALL_DIR" && "$launcher" desktop --build-only </dev/null) || fail "Hermes Desktop build failed"
    fi
    if [ -n "${TERMUX_VERSION:-}" ]; then bin="$PREFIX/bin"; else bin="$HOME/.local/bin"; fi
    if [ "$(readlink "$bin/hermes" 2>/dev/null)" != "$launcher" ]; then
        mkdir -p "$bin" || fail "cannot create $bin"
        # Stage an unguessable link next to the old launcher. Do not let mv
        # treat a directory (including a link to one) as an output folder.
        private=$(mktemp -d "$bin/.hermes.XXXXXXXX") || fail "cannot create a directory in $bin"
        if ! ln -s "$launcher" "$private/hermes" || [ -d "$bin/hermes" ] || ! mv -f "$private/hermes" "$bin/hermes"; then
            rm -f "$private/hermes"
            rmdir "$private"
            fail "cannot link $bin/hermes"
        fi
        rmdir "$private"
        [ "$(readlink "$bin/hermes")" = "$launcher" ] || fail "the launcher changed during installation"
    fi
    ok "linked $bin/hermes"
    [ -z "${TERMUX_VERSION:-}" ] || return 0
    case "${SHELL:-}" in
        */zsh) add_path_line "$HOME/.zshrc" "$PATH_LINE"; add_path_line "$HOME/.zprofile" "$PATH_LINE" ;;
        */fish) add_path_line "$HOME/.config/fish/config.fish" 'fish_add_path "$HOME/.local/bin"' ;;
        *)
            add_path_line "$HOME/.bashrc" "$PATH_LINE"
            add_path_line "$HOME/.profile" "$PATH_LINE"
            # A login bash reads only the first of these, and an existing one hides .profile.
            for rc in "$HOME/.bash_profile" "$HOME/.bash_login"; do
                [ ! -f "$rc" ] || add_path_line "$rc" "$PATH_LINE"
            done ;;
    esac
}

stage_setup() {
    [ "$GATEWAY_SERVICE" != decline ] || "$INSTALL_DIR/.hermes/bin/hermes" gateway install --decline </dev/null \
        || warn "could not save the gateway service choice"
    if ! has_terminal; then say "no terminal: run 'hermes setup' to configure Hermes"; return 0; fi
    "$INSTALL_DIR/.hermes/bin/hermes" setup </dev/tty || warn "setup did not finish; run 'hermes setup' later"
}

stage_gateway() {
    hermes="$INSTALL_DIR/.hermes/bin/hermes"
    case "$GATEWAY_SERVICE" in
        decline) "$hermes" gateway install --decline </dev/null || warn "could not save the gateway choice" ;;
        install)
            # Best effort: a container or a host without a service manager still finishes.
            "$hermes" gateway install --if-missing --start-on-login --no-start-now </dev/null || {
                STAGE_REASON="gateway service not enabled"
                warn "gateway service not installed; run 'hermes gateway install' later"
            } ;;
        *)
            if ! has_terminal; then say "no terminal: run 'hermes gateway install' to set up the gateway"; return 0; fi
            "$hermes" gateway install --if-missing </dev/tty || warn "run 'hermes gateway install' later" ;;
    esac
}

stage_complete() {
    commit=$(git_in rev-parse --verify HEAD 2>/dev/null) || fail "cannot identify the installed checkout"
    marker="$INSTALL_DIR/.hermes-bootstrap-complete"
    if [ -L "$marker" ] || { [ -e "$marker" ] && [ ! -f "$marker" ]; }; then
        fail "expected a regular file at $marker"
    fi
    branch_json=$(json_str "$BRANCH")
    # Read by Hermes-Setup and the desktop app; rewritten only when the install changed.
    if ! { grep -Fq "\"pinnedCommit\": \"$commit\"" "$marker" 2>/dev/null \
            && grep -Fq "\"pinnedBranch\": $branch_json" "$marker"; }; then
        part=$(mktemp "$marker.XXXXXXXX") || fail "cannot create a receipt in $INSTALL_DIR"
        if ! printf '{\n  "schemaVersion": 1,\n  "pinnedCommit": "%s",\n  "pinnedBranch": %s,\n  "completedAt": "%s"\n}\n' \
            "$commit" "$branch_json" "$(date -u +%Y-%m-%dT%H:%M:%S.000Z)" > "$part" \
            || [ -d "$marker" ] || ! mv -f "$part" "$marker"; then
            rm -f "$part"
            fail "cannot write $marker"
        fi
    fi
    if [ -n "$CHANNEL" ]; then
        "$INSTALL_DIR/.hermes/bin/hermes" update --set-channel "$CHANNEL" </dev/null \
            || warn "could not save the $CHANNEL update channel"
    fi
    ok "Hermes Agent is installed. Run: hermes"
    # `hermes update` follows main (as main's does): an install of another branch is told how to stay on it.
    [ "$BRANCH" = main ] || say "This is a trial install of branch $BRANCH: update it with hermes update --branch $BRANCH"
}

json_str() {
    printf '"%s"' "$(printf '%s' "$1" | LC_ALL=C tr -d '\000-\037' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')"
}

stage_end() { # EXIT-STATUS, in the stage's subshell
    [ "$JSON" = true ] || return 0
    ok=true
    if [ "$1" -ne 0 ]; then ok=false; STAGE_REASON=${STAGE_REASON:-"stage failed (exit $1)"}; fi
    printf '{"ok":%s,"stage":%s,"skipped":%s' "$ok" "$(json_str "$STAGE")" "$STAGE_SKIPPED"
    [ -z "$STAGE_REASON" ] || printf ',"reason":%s' "$(json_str "$STAGE_REASON")"
    printf '}\n'
}

run_stage() (
    # Setup can invoke each stage in a separate shell. Git variables inherited
    # from a hook must never redirect recovery or completion to that checkout.
    unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GIT_COMMON_DIR GIT_NAMESPACE
    GIT_CEILING_DIRECTORIES=$(dirname "$INSTALL_DIR")
    export GIT_CEILING_DIRECTORIES
    STAGE=$1 STAGE_REASON="" STAGE_SKIPPED=false
    trap 'stage_end $?' EXIT
    case "$STAGE" in
        # Older callers request the combined products stage or force a Desktop build.
        # Keep both dispatchable without adding another build to the manifest.
        products) stage_command; exit $? ;;
        desktop) INCLUDE_DESKTOP=true; stage_command; exit $? ;;
        setup | gateway)
            # Hermes-Setup runs with --non-interactive; an explicit service choice needs no input.
            if [ "$NON_INTERACTIVE" = true ] && { [ "$STAGE" = setup ] || [ -z "$GATEWAY_SERVICE" ]; }; then
                STAGE_SKIPPED=true STAGE_REASON="needs user input"
                exit 0
            fi ;;
    esac
    case " $STAGES " in
        *" $STAGE "*) "stage_$(printf '%s' "$STAGE" | tr - _)" ;;
        *) fail "unknown stage: $STAGE" ;;
    esac
)

usage() {
    if [ -f "$0" ]; then sed -n '3,/^$/p' "$0" | sed 's/^# \{0,1\}//'
    else echo "Options: https://hermes-agent.nousresearch.com/docs/getting-started/installation"; fi
}

main() {
    REPO_URL=${HERMES_REPO_URL:-https://github.com/NousResearch/hermes-agent.git}
    BRANCH=main COMMIT="" CHANNEL=${HERMES_INSTALL_CHANNEL:-} HERMES_HOME=${HERMES_HOME:-$HOME/.hermes}
    INSTALL_DIR=${HERMES_INSTALL_DIR:-} STAGE="" ACTION=install JSON=false NON_INTERACTIVE=false
    GATEWAY_SERVICE="" SKIP_BROWSER=false SKIP_COMPUTER_USE=false INCLUDE_DESKTOP=false
    while [ $# -gt 0 ]; do
        case "$1" in
            --branch | -Branch | --commit | -Commit | --channel | -Channel | --dir | -InstallDir \
                | --hermes-home | -HermesHome | --stage | -Stage)
                [ $# -ge 2 ] && [ -n "$2" ] || { printf '%s needs a value\n' "$1" >&2; exit 2; }
                case "$1" in
                    --branch | -Branch) BRANCH=$2 ;;
                    --commit | -Commit) COMMIT=$2 ;;
                    --channel | -Channel) CHANNEL=$2 ;;
                    --dir | -InstallDir) INSTALL_DIR=$2 ;;
                    --hermes-home | -HermesHome) HERMES_HOME=$2 ;;
                    *) STAGE=$2 ACTION=stage ;;
                esac
                shift ;;
            --manifest | -Manifest) ACTION=manifest ;;
            --print-python) ACTION=python ;;
            --json | -Json) JSON=true ;;
            --non-interactive | -NonInteractive | --skip-setup | -SkipSetup) NON_INTERACTIVE=true ;;
            --skip-browser | --no-playwright | -SkipBrowser) SKIP_BROWSER=true ;;
            --skip-computer-use | -SkipComputerUse) SKIP_COMPUTER_USE=true ;;
            --install-gateway-service | -InstallGatewayService) GATEWAY_SERVICE=install ;;
            --no-gateway-service | -NoGatewayService) GATEWAY_SERVICE=decline ;;
            --include-desktop | -IncludeDesktop) INCLUDE_DESKTOP=true ;;
            --verbose | -Verbose) ;;
            -h | --help) usage; exit 0 ;;
            *) printf 'unknown option: %s (see --help)\n' "$1" >&2; exit 2 ;;
        esac
        shift
    done
    case "$CHANNEL" in "" | stable | main) ;; *) echo "--channel must be stable or main" >&2; exit 2 ;; esac
    INSTALL_DIR=${INSTALL_DIR:-$HERMES_HOME/hermes-agent}
    # Absolute paths: the stages run git -C and pm from other directories.
    case "$INSTALL_DIR" in /*) ;; *) INSTALL_DIR="$PWD/$INSTALL_DIR" ;; esac
    case "$HERMES_HOME" in /*) ;; *) HERMES_HOME="$PWD/$HERMES_HOME" ;; esac
    export HERMES_HOME
    # uv must not read a uv.toml or pyproject.toml from another user's home under sudo -u.
    export UV_NO_CONFIG=1
    case "$ACTION" in
        manifest) print_manifest ;;
        python) bootstrap_python "$INSTALL_DIR" export >&2 && printf '%s\n' "$BOOT_PY" ;;
        stage) run_stage "$STAGE" ;;
        install)
            printf '\n  Hermes Agent installer\n\n'
            for name in $STAGES; do run_stage "$name" || exit $?; done
            case ":$PATH:" in
                *":$HOME/.local/bin:"*) ;;
                *) [ -n "${TERMUX_VERSION:-}" ] || say "Open a new terminal (or reload your shell rc file) to use hermes" ;;
            esac ;;
    esac
}

if [ "${HERMES_INSTALL_LIB:-}" != 1 ]; then main "$@"; fi
