"""PM-10 and PM-13: extra names and the user's extra selection.

PM-10: two PEP 503-equivalent spellings (`hermes_agent[voice]` / `Hermes-Agent[voice]`,
`foo.bar` / `foo-bar`) give the same results everywhere pm compares names.
PM-13: whatever sequence of `--extra`, `--without`, upstream changes and repairs happens, a sync
installs every extra the user added that the checkout still declares and this platform supports,
and never one the user removed.
"""

from __future__ import annotations

import random
import re

from hypothesis import example, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from pm.environments.project import Project, evaluate_marker
from pm.environments.state import InstallState, normalize

base_names = st.from_regex(r"[a-z][a-z0-9]{0,4}(-[a-z0-9]{1,4})?", fullmatch=True)


def respell(name: str, rng: random.Random) -> str:
    """A PEP 503-equivalent spelling: separators swapped and repeated, case changed."""
    parts = re.split(r"[-_.]+", name)
    out = parts[0]
    for part in parts[1:]:
        out += rng.choice(["-", "_", ".", "--", "_."]) + part
    return "".join(c.upper() if rng.random() < 0.5 else c for c in out)


def pyproject(project: str, extras: dict[str, list[str]], rng: random.Random) -> dict:
    return {"project": {"name": respell(project, rng), "optional-dependencies": {
        respell(extra, rng): [respell(r, rng) if r.startswith(project) else r for r in reqs]
        for extra, reqs in extras.items()}}}


@st.composite
def projects(draw: st.DrawFn) -> tuple[str, dict[str, list[str]]]:
    names = draw(st.lists(base_names, min_size=1, max_size=5, unique=True))
    extras: dict[str, list[str]] = {}
    for name in names:
        own = draw(st.lists(st.sampled_from(names), max_size=2))
        extras[name] = [f"pkg-{name}==1.0"] + ([f"hermes-agent[{','.join(own)}]"] if own else [])
    extras["all"] = [f"hermes-agent[{','.join(draw(st.lists(st.sampled_from(names), max_size=3)))}]"]
    return "hermes-agent", extras


@settings(max_examples=150)
@given(projects(), st.randoms(use_true_random=False))
@example(("hermes-agent", {"voice": ["faster-whisper==1.0"], "all": ["hermes_agent[voice]"]}),
         random.Random(1))  # main: `hermes_agent[voice]` left voice droppable; `hermes-agent[voice]` did not
def test_every_respelling_gives_the_same_answers(project: tuple[str, dict[str, list[str]]],
                                                 rng: random.Random) -> None:
    name, extras = project
    canonical = Project.parse({"project": {"name": name, "optional-dependencies": extras}})
    respelled = Project.parse(pyproject(name, extras, rng))
    assert respelled.droppable() == canonical.droppable()
    for extra in extras:
        wanted = frozenset({respell(extra, rng)})
        assert respelled.expand(wanted) == canonical.expand(frozenset({extra}))
    added = frozenset(normalize(respell(e, rng)) for e in extras)
    assert respelled.default_selection(added, frozenset()) == canonical.default_selection(added, frozenset())


class Selection(RuleBasedStateMachine):
    """One install's intent across user actions, upstream changes and platform gates."""

    @initialize(project=projects())
    def start(self, project: tuple[str, dict[str, list[str]]]) -> None:
        self.name, self.extras = project
        self.state = InstallState()
        self.added: set[str] = set()
        self.removed: set[str] = set()
        self.gated: set[str] = set()

    def _project(self) -> Project:
        gates = {g: "sys_platform == 'plan9'" for g in self.gated}
        return Project.parse({"project": {"name": self.name, "optional-dependencies": self.extras},
                              "tool": {"hermes": {"extras-platforms": gates}}})

    @rule(data=st.data())
    def user_adds(self, data: st.DataObject) -> None:
        extra = data.draw(st.sampled_from(sorted(self.extras)))
        self.state = self.state.add_extras([respell(extra, random.Random(len(extra)))])
        self.added.add(extra)
        self.removed.discard(extra)

    @rule(data=st.data())
    def user_removes(self, data: st.DataObject) -> None:
        extra = data.draw(st.sampled_from(sorted(self.extras)))
        self.state = self.state.remove_extras([extra.upper()])
        self.removed.add(extra)
        self.added.discard(extra)

    @rule(data=st.data())
    def upstream_drops_an_extra(self, data: st.DataObject) -> None:
        extra = data.draw(st.sampled_from(sorted(self.extras)))
        if extra != "all":
            self.extras = {k: v for k, v in self.extras.items() if k != extra}

    @rule(name=base_names)
    def upstream_adds_an_extra(self, name: str) -> None:
        self.extras = {**self.extras, name: [f"pkg-{name}==2.0"]}

    @rule(data=st.data())
    def a_platform_gate_excludes_one(self, data: st.DataObject) -> None:
        self.gated.add(data.draw(st.sampled_from(sorted(self.extras))))

    @rule()
    def the_state_is_written_and_read_back(self) -> None:
        self.state = InstallState.parse(__import__("json").loads(self.state.to_bytes()))

    @invariant()
    def a_sync_installs_what_the_user_wants_and_nothing_they_removed(self) -> None:
        selection = self._project().default_selection(self.state.extras_added, self.state.extras_removed)
        declared = set(self.extras) - self.gated
        assert {normalize(e) for e in self.added} & declared <= selection
        assert not selection & {normalize(e) for e in self.removed}


TestSelection = Selection.TestCase


@given(st.sampled_from(["linux", "win32", "darwin"]), st.sampled_from(["x86_64", "ARM64", "arm64"]))
def test_main_gates_evaluate_like_pep_508(platform: str, machine: str) -> None:
    env = {"sys_platform": platform, "platform_machine": machine, "platform_system": "Darwin", "os_name": "posix",
           "python_version": "3.14"}
    gate = ("(platform_machine != 'ARM64' or sys_platform != 'win32') and "
            "(platform_machine != 'x86_64' or sys_platform != 'darwin')")
    expected = (machine != "ARM64" or platform != "win32") and (machine != "x86_64" or platform != "darwin")
    assert evaluate_marker(gate, env) == expected
    assert evaluate_marker("python_version < '3.14'", env) is False
    assert evaluate_marker("python_version >= '3.9'", env) is True
