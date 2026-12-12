"""Slash handlers answer values: any args text gives a `Reply` (never an exception, never a print),
its effect one of the documented set; the queue verbs keep the waiting prompts a permutation of what
was queued; a destructive command asks first unless told not to, and only "once" or "always" run it;
and (TS10) a skill's /command never shadows a built-in or retired command name, and each /slug is
one skill.

The host is a plain object over a real profile home in a temporary directory (state.db and
config.yaml are real files), so handlers that read or save them run their real code."""

import os
import tempfile
from collections import deque
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.cli.slash import HANDLERS
from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.slash import Confirm, Host, skills
from hermes.slash import answer as shared_answer
from hermes.slash import dispatch as shared_dispatch
from hermes.slash.registry import Surface, registry
from hermes.slash.reply import EFFECTS, Effect, Reply, RetryTarget
from hermes.slash.reports import Facts


def dispatch(line: str, host: Host) -> Reply:
    """What the REPL runs: the shared handlers and the terminal's own."""
    return shared_dispatch(line, host, HANDLERS)


def answer(confirm: Confirm, raw: str | None, host: Host) -> Reply:
    return shared_answer(confirm, raw, host, HANDLERS)


STRINGS = Strings("en")
SETTINGS = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


class FakeHost:
    surface = Surface.CLI

    def __init__(self, home: Path, *, busy: bool = False, rows: tuple[Mapping[str, Any], ...] = (),
                 config: Mapping[str, Any] | None = None) -> None:
        self.home = Home.at(home)
        self.config: Mapping[str, Any] = config or {}
        self.environ: Mapping[str, str] = {"HOME": str(home.parent)}
        self.strings = STRINGS
        self.cwd = home
        self.busy = busy
        self.session_id = "20260101_000000_abcdef"
        self.settings: dict[str, Any] = {}
        self.queued: deque[str] = deque()
        self.expand = str
        self._rows = rows

    def messages(self) -> tuple[Mapping[str, Any], ...]:
        return self._rows

    def retry_target(self) -> RetryTarget | None:
        users = (row for row in reversed(self._rows) if row.get("role") == "user")
        return next((RetryTarget(row.get("content")) for row in users), None)

    def rewind(self, turns: int) -> tuple[int, str, int] | None:
        """As `Session.undo` does: the newest user turns leave; the oldest removed comes back."""
        users = [i for i, row in enumerate(self._rows) if row.get("role") == "user"]
        if not users:
            return None
        taken = min(turns, len(users))
        cut = users[-taken]
        removed, self._rows = self._rows[cut:], self._rows[:cut]
        return taken, str(removed[0].get("content") or ""), len(removed)

    def facts(self) -> Facts:
        return Facts(model="m", provider="custom", base_url="http://127.0.0.1:9/v1", api_key="sk-0123456789abcdef",
                     toolsets=("file", "web"), started=1_700_000_000.0, context_tokens=15, context_length=256_000,
                     estimated=False, prompt_tokens=10, max_turns=None, verbose=False, messages=len(self._rows),
                     compressions=0)

    def setting(self, name: str) -> Any:
        return self.settings.get(name)

    def set_setting(self, name: str, value: Any) -> None:
        self.settings[name] = value


@pytest.fixture(scope="module")
def home() -> Path:
    root = Path(tempfile.mkdtemp(prefix="slash-", dir=os.environ.get("TMPDIR")))
    (root / "home").mkdir()
    return root / "home"


ROWS = st.lists(st.fixed_dictionaries({"role": st.sampled_from(["user", "assistant", "tool", "system"]),
                                       "content": st.one_of(st.none(), st.text(max_size=30))}), max_size=4)
NAMES = sorted(f"/{name}" for command in registry().commands for name in command.names)
ARGS = st.one_of(st.text(max_size=40), st.sampled_from(["now", "--yes", "1", "2 1", "edit 1 x", "rm 1", "move 1 2",
                                                         "list", "clear", "show", "full", "skills", "-d", "0", "²"]))


@SETTINGS
@given(name=st.sampled_from(NAMES), args=ARGS, busy=st.booleans(), rows=ROWS)
@example(name="/queue", args="rm ²", busy=False, rows=[])
@example(name="/undo", args="now", busy=False, rows=[{"role": "user", "content": "x"}])
@example(name="/retry", args="", busy=False, rows=[{"role": "assistant", "content": "x"}])
@example(name="/retry", args="", busy=False, rows=[{"role": "user", "content": None}])
@example(name="/usage", args="", busy=False, rows=[])
def test_every_command_answers_a_reply(home: Path, name: str, args: str, busy: bool,
                                       rows: list[dict[str, Any]]) -> None:
    host = FakeHost(home, busy=busy, rows=tuple(rows))
    host.queued.extend(["a", "b"])
    reply = dispatch(f"{name} {args}", host)
    assert isinstance(reply, Reply)
    assert reply.effect in EFFECTS
    assert (reply.confirm is not None) == (reply.effect is Effect.CONFIRM)
    if reply.effect in (Effect.SUBMIT, Effect.QUEUE, Effect.STEER, Effect.RESUME):
        assert reply.payload


@pytest.mark.parametrize("content", [None, "", "   ", [{"type": "image_url", "image_url": "photo.png"}],
                                     [{"type": "text", "text": "hi", "metadata": "important"}]])
def test_retry_does_not_rewind_an_unreplayable_turn(home: Path, content: object) -> None:
    rows = ({"role": "user", "content": content}, {"role": "assistant", "content": "preserve"})
    host = FakeHost(home, rows=rows)
    reply = dispatch("/retry", host)
    assert reply.effect is Effect.NONE and "Cannot retry" in reply.plain()
    assert host.messages() == rows


def test_retry_combines_text_parts_only_after_validating_the_whole_request(home: Path) -> None:
    parts = ["start ", {"type": "input_text", "text": "here"}]
    host = FakeHost(home, rows=({"role": "user", "content": parts}, {"role": "assistant", "content": "again"}))
    reply = dispatch("/retry", host)
    assert reply.effect is Effect.SUBMIT and reply.payload == "start here"
    assert host.messages() == ()


def test_a_host_without_a_needed_member_is_told_not_built(home: Path) -> None:
    class Bare(FakeHost):
        def __getattribute__(self, name: str) -> Any:
            if name in ("queued", "environ", "rewind", "facts"):
                raise AttributeError(name)
            return super().__getattribute__(name)

    host = Bare(home)
    for command, (_, needs) in HANDLERS.items():
        if needs:
            assert dispatch(f"/{command}", host).plain() == f"/{command} is not in this build of Hermes yet."


VERB = st.one_of(
    st.tuples(st.just("rm"), st.integers(0, 6)).map(lambda v: f"rm {v[1]}"),


    st.tuples(st.integers(0, 6), st.integers(0, 6)).map(lambda v: f"move {v[0]} {v[1]}"),
    st.tuples(st.integers(0, 6), st.text("xyz", min_size=1, max_size=3)).map(lambda v: f"edit {v[0]} {v[1]}"),
    st.just("list"), st.just("clear"), st.text("abc ", min_size=1, max_size=6).map(lambda s: f"add {s}"))


@SETTINGS
@given(start=st.lists(st.text("pq", min_size=1, max_size=3), max_size=5), verbs=st.lists(VERB, max_size=6))
def test_queue_verbs_change_only_what_they_name(home: Path, start: list[str], verbs: list[str]) -> None:
    host = FakeHost(home, busy=True)
    host.queued.extend(start)
    for verb in verbs:
        before = list(host.queued)
        reply = dispatch(f"/queue {verb}", host)
        after = list(host.queued)
        word, *rest = verb.split(" ", 2)
        if word == "rm" and 1 <= int(rest[0]) <= len(before):
            assert after == before[:int(rest[0]) - 1] + before[int(rest[0]):]
        elif word == "move":
            assert sorted(after) == sorted(before)
        elif word == "edit" and 1 <= int(rest[0]) <= len(before):
            assert after == [rest[1] if i == int(rest[0]) - 1 else item for i, item in enumerate(before)]
        elif word == "clear":
            assert after == []
        elif word == "add" and verb[4:].strip():
            assert reply.effect is Effect.QUEUE and reply.payload == verb[4:].strip() and after == before
        else:
            assert after == before


DESTRUCTIVE = st.sampled_from(["/new", "/reset", "/clear", "/new My title", "/reset Later on"])


@SETTINGS
@given(line=DESTRUCTIVE, raw=st.one_of(st.none(), st.sampled_from(["1", "once", "y", "2", "always", "3", "cancel", "no",
                                                                   "", "maybe"])))
def test_destructive_commands_ask_and_only_a_yes_runs_them(home: Path, line: str, raw: str | None) -> None:
    host = FakeHost(home)
    (home / "config.yaml").write_text("")
    asked = dispatch(line, host)
    assert asked.effect is Effect.CONFIRM and asked.confirm is not None
    skipped = dispatch(f"{line} now", host)
    assert skipped.effect in (Effect.NEW_SESSION, Effect.CLEAR)
    after = answer(asked.confirm, raw, host)
    yes = raw is not None and raw.strip().lower() in ("1", "once", "y", "2", "always")
    assert after.effect is (skipped.effect if yes else Effect.NONE)
    always = raw in ("2", "always")
    assert ("destructive_slash_confirm: false" in (home / "config.yaml").read_text()) == always
    if always:
        assert dispatch(line, host).effect is skipped.effect  # no longer asks


SKILL_NAME = st.one_of(st.sampled_from(["help", "Help", "new_session", "q", "sessions", "set_home", "queue", "Quit",
                                        "arxiv", "my skill", "my_skill", "my-skill"]),
                       st.text("abcq-_ H", min_size=1, max_size=8))


@settings(max_examples=40, deadline=None)
@given(names=st.lists(SKILL_NAME, min_size=1, max_size=5))
@example(names=["sessions", "q", "my skill", "my_skill"])
def test_skill_commands_never_shadow_a_builtin(names: list[str]) -> None:
    """TS10. Counterexample in main before 370ebf2d35: a skill named `q` registered `/q`, which the
    skill map consulted before built-ins, so `/q` loaded the skill instead of queueing."""
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
        home = Path(tmp) / "home"
        for number, name in enumerate(names):
            folder = home / "skills" / f"s{number}"
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: skill {number}\n---\nbody\n")
        found = skills.skill_commands(FakeHost(home))
        table = registry()
        for key in found:
            assert table.resolve(key) is None and table.replacement(key) is None
        assert len({command.name for command in found.values()}) == len(found)
        for name in set(names):
            if skills.slug(name) and (table.resolve(skills.slug(name)) or table.replacement(skills.slug(name))):
                assert f"/{skills.slug(name)}" not in found
