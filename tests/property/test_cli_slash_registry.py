"""One slash registry for every surface: each name and alias resolves to its own command from any
spelling a user or a chat app sends (`/Name`, `name`, `set_home` for `set-home`); a retired name
resolves to no command and answers what replaced it; a unique prefix expands the way completion
does; and a command with no handler in this build says so instead of doing something else."""

import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import cast

from hypothesis import given
from hypothesis import strategies as st

from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.rpc.handlers.slash import TABLE as TERMINAL
from hermes.rpc.handlers.slash import RpcHost
from hermes.slash import Host, Reply
from hermes.slash import dispatch as shared_dispatch
from hermes.slash.registry import Surface, normalize, registry


def dispatch(line: str, host: Host) -> Reply:
    """What the terminal UI's server runs for a line (`commands.run`)."""
    return shared_dispatch(line, cast(RpcHost, host), TERMINAL)


TABLE = registry()
NAMES = sorted({name for command in TABLE.commands for name in command.names})
CLI_NAMES = sorted({f"/{n}" for c in TABLE.commands if c.runs_on(Surface.CLI) for n in c.names})


# Every surface runs in a profile, so a host always has a home (`Host.home: Home`); this one is empty: no
# plugins, no skills, no config.
EMPTY_HOME = Home.at(tempfile.mkdtemp(prefix="hermes-slash-"))


def _host(**settings: object) -> Host:
    """A host without the optional members (`queued`, `rewind`): the commands that need them say so."""
    return cast(Host, SimpleNamespace(surface=Surface.CLI, home=EMPTY_HOME, config={}, environ={},
                                      strings=Strings("en"), cwd=Path("."), busy=False, session_id=None,
                                      messages=lambda: (), setting=settings.get, set_setting=lambda name, value: None))


@given(st.data())
def test_every_spelling_resolves_to_its_command(data: st.DataObject) -> None:
    name = data.draw(st.sampled_from(NAMES))
    command = TABLE.resolve(name)
    assert command is not None and name in command.names
    cased = "".join(ch.upper() if data.draw(st.booleans()) else ch for ch in name)
    spelled = ("/" if data.draw(st.booleans()) else "") + cased.replace("-", "_" if data.draw(st.booleans()) else "-")
    assert TABLE.resolve(spelled) is command


def test_names_are_unique_and_retired_names_are_not_commands() -> None:
    keys = [normalize(name) for command in TABLE.commands for name in command.names]
    assert len(keys) == len(set(keys))
    assert (len(TABLE.commands), len(TABLE.retired)) == (91, 27)
    for old, new in TABLE.retired.items():
        assert TABLE.resolve(old) is None
        assert dispatch(f"/{old}", _host()).plain() == f"`/{old}` is now `/{new}`."
    assert set(TERMINAL.handlers) <= {command.name for command in TABLE.commands}


@given(st.sampled_from(sorted(command.name for command in TABLE.commands if command.runs_on(Surface.CLI))))
def test_a_unique_prefix_runs_its_command(name: str) -> None:
    for cut in range(1, len(name)):
        typed = "/" + name[:cut]
        matches = [k for k in CLI_NAMES if k.startswith(typed)]
        shortest = [m for m in matches if len(m) == min(len(x) for x in matches)]
        expands = typed not in CLI_NAMES and f"/{name}" in (matches if len(matches) == 1 else shortest[:1])
        if expands and TABLE.replacement(typed) is None and name in TERMINAL.refused and len(shortest) == 1:
            assert dispatch(typed, _host()).plain() == TERMINAL.refused[name].words(Strings("en"), f"/{name}")


def test_unknown_and_messaging_only_commands_say_so() -> None:
    unknown = dispatch("/zzzz", _host()).plain()
    assert "/zzzz" in unknown and "/help" in unknown
    assert "/sethome" in dispatch("/sethome", _host()).plain()
