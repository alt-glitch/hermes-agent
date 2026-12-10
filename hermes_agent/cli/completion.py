"""bash, zsh and fish completion scripts, rendered from the command table alone.

The scripts name each listed top-level command with its help row, and for each one either its
listed subcommands or, for a command without any, its own option strings. Rows without a help
entry (`login`) stay out, as they stay out of `hermes --help`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes_agent.cli import table
from hermes_agent.cli.spec import Arg, Home

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

# Profile actions that take a profile name as their next argument.
PROFILE_NAME_ACTIONS = ("use", "delete", "show", "alias", "rename", "export")


@dataclass(frozen=True, slots=True)
class Command:
    name: str
    help: str
    flags: tuple[str, ...]
    subcommands: tuple[tuple[str, str], ...]  # (name, help), sorted


def _clean(text: str, maxlen: int = 60) -> str:
    """Strip shell-unsafe characters and truncate."""
    return text.replace("'", "").replace('"', "").replace("\\", "")[:maxlen]


def commands(text: Callable[[object], str]) -> list[Command]:
    """Every listed top-level command, sorted by name. `text` renders a help value."""
    from hermes_agent.cli.parser import module_nodes

    found = []
    for row in table.COMMANDS:
        if row.help is None:
            continue
        nodes = module_nodes(row.module)
        spec = nodes[(row.name,)]
        flags = ("-h", "--help") if spec.parser.get("add_help", True) else ()
        flags += tuple(f for a in spec.arguments if isinstance(a, Arg) for f in a.flags if f.startswith("-"))
        subs = sorted((child.path[1], _clean(text(child.help))) for path, child in nodes.items()
                      if len(path) == 2 and child.help is not None)
        found.append(Command(row.name, _clean(text(row.help)), flags, tuple(subs)))
    return sorted(found, key=lambda command: command.name)


def renderer(home: Callable[[], Mapping[str, str]]) -> Callable[[object], str]:
    def text(value: object) -> str:
        if isinstance(value, Home):
            from hermes_agent.cli.parser import render

            return render(value, home())
        return str(value or "")

    return text


def bash(cmds: list[Command]) -> str:
    cases: list[str] = []
    for cmd in cmds:
        if cmd.name == "profile" and cmd.subcommands:
            words = " ".join(name for name, _ in cmd.subcommands)
            cases.append(
                f"        profile)\n"
                f"            case \"$prev\" in\n"
                f"                profile)\n"
                f"                    COMPREPLY=($(compgen -W \"{words}\" -- \"$cur\"))\n"
                f"                    return\n"
                f"                    ;;\n"
                f"                {'|'.join(PROFILE_NAME_ACTIONS)})\n"
                f"                    COMPREPLY=($(compgen -W \"$(_hermes_profiles)\" -- \"$cur\"))\n"
                f"                    return\n"
                f"                    ;;\n"
                f"            esac\n"
                f"            ;;")
        elif cmd.subcommands or cmd.flags:
            words = " ".join([name for name, _ in cmd.subcommands] or cmd.flags)
            cases.append(
                f"        {cmd.name})\n"
                f"            COMPREPLY=($(compgen -W \"{words}\" -- \"$cur\"))\n"
                f"            return\n"
                f"            ;;")
    return BASH.format(cases="\n".join(cases), top=" ".join(cmd.name for cmd in cmds))


def _describe(pairs: tuple[tuple[str, str], ...], indent: str) -> str:
    return "\n".join(f"{indent}'{name}:{help_}'" for name, help_ in pairs)


def zsh(cmds: list[Command]) -> str:
    cases: list[str] = []
    for cmd in cmds:
        if not cmd.subcommands:
            continue
        if cmd.name == "profile":
            cases.append(
                f"                profile)\n"
                f"                    case ${{line[2]}} in\n"
                f"                        {'|'.join(PROFILE_NAME_ACTIONS)})\n"
                f"                            _hermes_profiles\n"
                f"                            ;;\n"
                f"                        *)\n"
                f"                            local -a profile_cmds\n"
                f"                            profile_cmds=(\n"
                f"{_describe(cmd.subcommands, ' ' * 24)}\n"
                f"                            )\n"
                f"                            _describe 'profile command' profile_cmds\n"
                f"                            ;;\n"
                f"                    esac\n"
                f"                    ;;")
        else:
            safe = cmd.name.replace("-", "_")
            cases.append(
                f"                {cmd.name})\n"
                f"                    local -a {safe}_cmds\n"
                f"                    {safe}_cmds=(\n"
                f"{_describe(cmd.subcommands, ' ' * 20)}\n"
                f"                    )\n"
                f"                    _describe '{cmd.name} command' {safe}_cmds\n"
                f"                    ;;")
    top = _describe(tuple((cmd.name, cmd.help) for cmd in cmds), " " * 16)
    return ZSH.format(top=top, cases="\n".join(cases))


def fish(cmds: list[Command]) -> str:
    top = " ".join(cmd.name for cmd in cmds)
    lines = FISH_HEAD.splitlines()
    lines += [f"complete -c hermes -f -n 'not __fish_seen_subcommand_from {top}' -a {cmd.name} -d '{cmd.help}'"
              for cmd in cmds]
    lines += ["", "# Subcommand completions"]
    for cmd in cmds:
        if not cmd.subcommands:
            continue
        lines.append(f"# {cmd.name}")
        lines += [f"complete -c hermes -f -n '__fish_seen_subcommand_from {cmd.name}' -a {name} -d '{help_}'"
                  for name, help_ in cmd.subcommands]
        if cmd.name == "profile":
            lines += [f"complete -c hermes -f -n '__fish_seen_subcommand_from {action}; "
                      f"and __fish_seen_subcommand_from profile' -a '(__hermes_profiles)' -d 'Profile name'"
                      for action in sorted(PROFILE_NAME_ACTIONS)]
    lines.append("")
    return "\n".join(lines)


SHELLS: dict[str, Callable[[list[Command]], str]] = {"bash": bash, "zsh": zsh, "fish": fish}

BASH = """# Hermes Agent bash completion
# Add to ~/.bashrc:
#   eval "$(hermes completion bash)"

_hermes_profiles() {{
    local profiles_dir="$HOME/.hermes/profiles"
    local profiles="default"
    if [ -d "$profiles_dir" ]; then
        for f in "$profiles_dir"/*/; do
            [ -d "$f" ] && profiles="$profiles $(basename "$f")"
        done
    fi
    echo "$profiles"
}}

_hermes_completion() {{
    local cur prev
    COMPREPLY=()
    cur="${{COMP_WORDS[COMP_CWORD]}}"
    prev="${{COMP_WORDS[COMP_CWORD-1]}}"

    # Complete profile names after -p / --profile
    if [[ "$prev" == "-p" || "$prev" == "--profile" ]]; then
        COMPREPLY=($(compgen -W "$(_hermes_profiles)" -- "$cur"))
        return
    fi

    if [[ $COMP_CWORD -ge 2 ]]; then
        case "${{COMP_WORDS[1]}}" in
{cases}
        esac
    fi

    if [[ $COMP_CWORD -eq 1 ]]; then
        COMPREPLY=($(compgen -W "{top}" -- "$cur"))
    fi
}}

complete -F _hermes_completion hermes
"""

ZSH = """#compdef hermes
# Hermes Agent zsh completion
# Add to ~/.zshrc:
#   eval "$(hermes completion zsh)"

_hermes_profiles() {{
    local -a profiles
    profiles=(default)
    if [[ -d "$HOME/.hermes/profiles" ]]; then
        profiles+=($HOME/.hermes/profiles/*(N/:t))
    fi
    _describe 'profile' profiles
}}

_hermes() {{
    local context state line
    typeset -A opt_args

    _arguments -C \\
        '(-)'{{-h,--help}}'[Show help and exit]' \\
        '(-)'{{-V,--version}}'[Show version and exit]' \\
        '(-)'{{-p,--profile}}'[Profile name]:profile:_hermes_profiles' \\
        '1:command:->commands' \\
        '*::arg:->args'

    case $state in
        commands)
            local -a subcmds
            subcmds=(
{top}
            )
            _describe 'hermes command' subcmds
            ;;
        args)
            case ${{line[1]}} in
{cases}
            esac
            ;;
    esac
}}

compdef _hermes hermes
"""

FISH_HEAD = """# Hermes Agent fish completion
# Add to your config:
#   hermes completion fish | source

# Helper: list available profiles
function __hermes_profiles
    echo default
    if test -d $HOME/.hermes/profiles
        for d in $HOME/.hermes/profiles/*/
            basename $d
        end
    end
end

# Disable file completion by default
complete -c hermes -f

# Complete profile names after -p / --profile
complete -c hermes -f -s p -l profile -d 'Profile name' -xa '(__hermes_profiles)'

# Top-level subcommands"""
