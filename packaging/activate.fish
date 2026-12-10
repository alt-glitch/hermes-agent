# Hermes developer environment for fish:
#
#   source packaging/activate.fish [--test-extras a,b]
#
# The same as `activate` for bash and zsh: pm brings this checkout's install up to date (with the
# test environment), its tools go on PATH, `hermes` runs this checkout, and `deactivate` restores
# what activation changed. A failure leaves the shell as it was.

set -l repo (realpath (dirname (status filename))/..)
set -l test_environment --test-environment
set -l next 0
for arg in $argv
    if test $next = 1
        set test_environment --test-environment=$arg
        set next 0
        continue
    end
    switch $arg
        case --test-extras
            set next 1
        case '--test-extras=*'
            set test_environment --test-environment=(string replace -- --test-extras= '' $arg)
    end
end

if set -q __HERMES_REPO; and functions -q deactivate
    deactivate
end

# In sh, so `cd` and a failure stay out of this shell; pm env arrives as KEY<tab>VALUE lines.
set -l lines (sh -c '
    python=$(sh "$1/packaging/install.sh" --dir "$1" --print-python) || exit 1
    cd "$1/src" || exit 1
    PYTHONPATH="$1/src" "$python" -s -m pm install --trust-recorded "$2" >&2 || exit 1
    PYTHONPATH="$1/src" "$python" -s -m pm env | "$python" -s -c "
import json, sys
for key, value in json.load(sys.stdin).items():
    print(key + chr(9) + value)"' sh $repo $test_environment)
or begin
    echo "activate.fish: the install did not finish; the shell is unchanged" >&2
    return 1
end

set -g __HERMES_REPO $repo
set -g __HERMES_KEYS
set -g __HERMES_WERE_UNSET
set -a lines __HERMES_ACTIVATED\t$repo
for line in $lines
    set -l pair (string split -m 1 \t -- $line)
    set -a __HERMES_KEYS $pair[1]
    if set -q $pair[1]
        set -g __HERMES_OLD_$pair[1] $$pair[1]
    else
        set -a __HERMES_WERE_UNSET $pair[1]
    end
    if test $pair[1] = PATH
        set -gx PATH (string split : -- $pair[2]) $PATH
    else
        set -gx $pair[1] $pair[2]
    end
end

function hermes --description 'Hermes from this checkout'
    $__HERMES_REPO/.hermes/bin/hermes $argv
end

if functions -q fish_prompt
    functions -c fish_prompt __hermes_old_prompt
    function fish_prompt
        printf '(hermes) '
        __hermes_old_prompt
    end
end

function deactivate --description 'Undo the Hermes activation'
    for key in $__HERMES_KEYS
        if contains -- $key $__HERMES_WERE_UNSET
            set -e $key
        else
            set -l old __HERMES_OLD_$key
            set -gx $key $$old
            set -e $old
        end
    end
    if functions -q __hermes_old_prompt
        functions -e fish_prompt
        functions -c __hermes_old_prompt fish_prompt
        functions -e __hermes_old_prompt
    end
    set -e __HERMES_REPO __HERMES_KEYS __HERMES_WERE_UNSET
    functions -e hermes deactivate
end
