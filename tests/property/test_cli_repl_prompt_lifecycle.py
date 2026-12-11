"""T12 (`notes/bugclasses/desktop-tui-state.md`): a question card lives exactly as long as its
request. In the chat: every question the agent opens is shown until the user answers it or the
agent closes it, never shown after, closed exactly once, and an interrupt cancels every open one
(none left on screen, the chat back to idle).

Each example runs one real turn: a `Session` against the scripted provider (real HTTP, real
`state.db`) whose model asks one to three `clarify` questions in one response, the REPL's `Host`
(the turn-state machine) and `Prompts` (what the screen shows) fed the turn's events as the chat's
pump feeds them, and a generated sequence of what the user does while a question is shown: answer
it, press Ctrl+C (the question is withdrawn, then the turn stopped), stop the turn (`/stop`: the
agent cancels it), or let its deadline pass (the prompts' clock is the test's). The counterexamples
kept as `@example`s are the class's "demote unanswered cards on Stop" (e4dac8415f): two questions
asked and the turn stopped, both ways.
"""

from __future__ import annotations

import os
import time
from collections import Counter, deque
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.e2e.fake_provider import serve

from hermes.agent import Outcome, QuestionClosed, QuestionOpened, Session, TurnEnded
from hermes.cli.repl.host import Host, TurnState
from hermes.cli.repl.prompts import Prompts
from hermes.cli.repl.display.skins import load
from hermes.core.home import Home
from hermes.core.i18n import Strings

ACTIONS = st.lists(st.sampled_from(("answer", "ctrl-c", "interrupt", "expire")), max_size=5)


def clarify(n: int) -> dict:
    return {"name": "clarify", "arguments": {"questions": [{"question": f"Question {n}?", "choices": ["A", "B"]}]}}


class Turn:
    """One turn driven to its end, the invariants checked at every event and every user action."""

    def __init__(self, root: Path, asks: int) -> None:
        self.root, self.asks = root, asks
        self.now = 0.0
        self.opened: Counter[str] = Counter()
        self.closed: dict[str, list[Outcome]] = {}
        self.settled: set[str] = set()      # answered or expired by the user's side
        self.interrupted_open: set[str] = set()
        self.ended = 0

    def run(self, actions: list[str]) -> None:
        home, work = self.root / "home", self.root / "work"
        home.mkdir(parents=True)
        work.mkdir()
        script = [{"tool_calls": [clarify(n) for n in range(self.asks)]}, {"text": "done"}]
        server = serve(script, self.root / "requests.jsonl")
        try:
            (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                              f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
            environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.root), "HERMES_HOME": str(home)}
            with Session.open(Home.at(home), environ=environ, cwd=work, ask=lambda question: None) as session:
                self.drive(Host(session), deque(actions))
        finally:
            server.shutdown()
            server.server_close()

    def drive(self, host: Host, actions: deque[str]) -> None:
        prompts = Prompts(Strings(), load("default"), {}, clock=lambda: self.now)
        host.submit("ask me")
        give_up = time.monotonic() + 60
        while host.busy:
            assert time.monotonic() < give_up, "the turn never ended"
            event = host.wait(0.05)
            if event is not None:
                host.settle(event)
                prompts.on_event(event)
                self.saw(event)
            elif prompts.asking:
                self.act(host, prompts, actions.popleft() if actions else "answer")
            self.check(host, prompts)
        assert self.ended == 1
        assert host.state is TurnState.IDLE and not host.questions and not prompts.shown
        assert set(self.opened) == set(self.closed), "a question opened and never closed (or closed unopened)"
        assert all(count == 1 for count in self.opened.values())
        assert all(len(outcomes) == 1 for outcomes in self.closed.values()), "a question closed twice"
        for question_id in self.interrupted_open:
            assert self.closed[question_id] == [Outcome.CANCELLED], "an interrupt left a question answered"

    def saw(self, event: object) -> None:
        if isinstance(event, QuestionOpened):
            self.opened[event.question.id] += 1
        elif isinstance(event, QuestionClosed):
            self.closed.setdefault(event.id, []).append(event.outcome)
        elif isinstance(event, TurnEnded):
            self.ended += 1

    def act(self, host: Host, prompts: Prompts, action: str) -> None:
        shown = prompts.modals.waiting[0]
        if action == "answer":
            prompts.modals.key("1")
            self.settled.add(shown)
        elif action == "expire":
            self.now += 100_000
            prompts.modals.tick()
            self.settled.add(shown)
        elif host.state is not TurnState.STOPPING:   # Ctrl+C closes the question first; /stop does not
            self.interrupted_open |= set(host.questions) - self.settled
            if action == "ctrl-c":
                prompts.modals.withdraw()
                self.settled |= self.interrupted_open
            host.interrupt()

    def check(self, host: Host, prompts: Prompts) -> None:
        waiting = set(prompts.modals.waiting)
        open_ = set(host.questions)
        assert waiting <= open_, f"shown after the agent closed it: {waiting - open_}"
        assert open_ - self.settled <= waiting, f"open but not shown: {open_ - self.settled - waiting}"
        if host.state is not TurnState.STOPPING and host.busy:
            assert (host.state is TurnState.ASKING) == bool(open_)


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(asks=st.integers(1, 3), actions=ACTIONS)
@example(asks=2, actions=["interrupt"])
@example(asks=2, actions=["ctrl-c"])
def test_each_question_is_shown_while_open_and_closed_exactly_once(tmp_path_factory, asks: int,
                                                                  actions: list[str]) -> None:
    Turn(tmp_path_factory.mktemp("turn"), asks).run(actions)
