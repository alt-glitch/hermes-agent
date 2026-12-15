"""A delegated child's dangerous command is put to the person the parent's turn reaches, or refused: never run
because nobody was asked (harness invariant 42).

Real `Session`s, real homes, the real approval gate and terminal, the scripted provider (one script per
conversation). `main` asks the parent's person for a child's flagged command (its child threads share the
parent's approval callback and session context), judges a cron or unattended parent's child by that parent's
`approvals.<ctx>_mode`, asks a background child's request through whichever turn of the parent runs then, and
refuses it when no chat can show it (`approval/notify_lease.py`, #133514).
"""

import json
import os
import threading
from pathlib import Path

from tests.integration.test_agent_delegation import delegate, provider, tool_results
from tests.integration.test_plugins_delegation_backends import OPTIONS, install

from hermes.agent import Session, SessionOptions
from hermes.agent.questions import OpenQuestion
from hermes.tools.questions.types import Approval, ApprovalReply, Decision

SYNC = SessionOptions(detached_results=False)   # the parent's call waits for its children


def _remove(target: Path) -> dict:
    return {"tool_calls": [{"name": "terminal", "arguments": {"command": f"rm -rf {target}"}}]}


def _queues(target: Path) -> dict[str, list[dict]]:
    return {"": [delegate(tasks=[{"goal": "Clean the build folder"}]), {"text": "Done."}],
            "Clean the build": [_remove(target), {"text": "I tried."}]}


class Person:
    """The parent conversation's host: records each question and answers it with *decision*."""

    def __init__(self, decision: Decision) -> None:
        self.decision = decision
        self.asked: list[OpenQuestion] = []
        self.shown = threading.Event()

    def __call__(self, pending: OpenQuestion) -> None:
        self.asked.append(pending)
        self.shown.set()
        pending.answer(ApprovalReply(self.decision))


def test_a_waiting_childs_command_is_put_to_the_parents_person_and_denied_runs_nothing(tmp_path: Path) -> None:
    target = tmp_path / "work" / "build"
    target.mkdir(parents=True)
    person = Person("deny")
    with provider(tmp_path, _queues(target)) as (home, environ, work, _log), \
            Session.open(home, environ=environ, cwd=work, options=SYNC, ask=person) as session:
        session.run_turn("Clean up the build folder.")
        (result,) = tool_results(session)
    (asked,) = person.asked
    assert isinstance(asked.question, Approval) and f"rm -rf {target}" in asked.question.detail
    assert asked.id.startswith(f"{session.id}:")   # asked in the parent's conversation, where its person is
    assert target.exists()
    assert result["results"][0]["status"] == "completed"


def test_a_waiting_childs_command_runs_once_the_parents_person_allows_it(tmp_path: Path) -> None:
    target = tmp_path / "work" / "build"
    target.mkdir(parents=True)
    person = Person("once")
    with provider(tmp_path, _queues(target)) as (home, environ, work, _log), \
            Session.open(home, environ=environ, cwd=work, options=SYNC, ask=person) as session:
        session.run_turn("Clean up the build folder.")
    assert len(person.asked) == 1 and not target.exists()


def _read(fifo: Path) -> dict:
    return {"tool_calls": [{"name": "terminal", "arguments": {"command": f"cat {fifo}"}}]}


class Background:
    """A parent that dispatches one background child and, in a later turn, waits in a command the test releases.

    The child first reads FIFO `child` (it goes on when the test opens and closes it), then tries `rm -rf build`.
    The parent's second turn reads FIFO `parent`: the test opening it for writing returns once that turn is running,
    and closing it lets the turn end. So the child asks at a moment the test chose: between the parent's turns, or
    while a later one runs."""

    def __init__(self, tmp_path: Path) -> None:
        self.work = tmp_path / "work"
        self.target = self.work / "build"
        self.target.mkdir(parents=True)
        self.child, self.parent = tmp_path / "child", tmp_path / "parent"
        os.mkfifo(self.child)
        os.mkfifo(self.parent)
        self.queues = {"": [delegate(tasks=[{"goal": "Clean the build folder"}]), {"text": "Dispatched."},
                            _read(self.parent), {"text": "Turn two is done."}, {"text": "Noted."}],
                       "Clean the build": [_read(self.child), _remove(self.target), {"text": "Finished."}]}

    @staticmethod
    def release(fifo: Path) -> None:
        with fifo.open("w"):
            pass

    def child_results(self, log: Path) -> list[str]:
        bodies = [json.loads(line)["body"] for line in log.read_text().splitlines()]
        return [m["content"] for b in bodies if "Clean the build folder" in json.dumps(b.get("messages", [])[:2])
                for m in b.get("messages", []) if m.get("role") == "tool"]


def test_a_background_child_nobody_can_be_asked_for_is_refused_in_mains_words(tmp_path: Path) -> None:
    """Between the parent's turns no chat shows a question: refused in `main`'s stranded words, nothing asked."""
    world, person = Background(tmp_path), Person("once")
    with provider(tmp_path, world.queues) as (home, environ, work, log):
        with Session.open(home, environ=environ, cwd=work, ask=person) as session:
            done = threading.Event()
            session.on_completion(lambda _event: done.set())
            session.run_turn("Clean up the build folder.")
            world.release(world.child)
            assert done.wait(60), "the background child never finished"
        sent = world.child_results(log)
    refusal = next(json.loads(c) for c in sent if "approval channel" in c)
    assert refusal["status"] == "blocked" and refusal["error"].startswith(
        "BLOCKED: no approval channel is available to ask the user")
    assert person.asked == [] and world.target.exists()


def _while_a_later_turn_runs(tmp_path: Path, person: Person | Silent) -> tuple[Background, str, list[str]]:
    world = Background(tmp_path)
    with provider(tmp_path, world.queues) as (home, environ, work, log):
        with Session.open(home, environ=environ, cwd=work, ask=person) as session:
            done = threading.Event()
            session.on_completion(lambda _event: done.set())
            session.run_turn("Clean up the build folder.")
            later = threading.Thread(target=session.run_turn, args=("Anything else?",), daemon=True)
            later.start()
            with world.parent.open("w"):          # returns once the later turn is running its command
                world.release(world.child)
                assert person.shown.wait(60), "the background child's question never reached the person"
            later.join(60)
            assert done.wait(60), "the background child never finished"
            sid = session.id
        return world, sid, world.child_results(log)


def test_a_background_child_asks_through_a_later_turn_of_the_parent(tmp_path: Path) -> None:
    """`main`'s notify lease (#133514): a background child's prompt goes to the parent's chat through whichever turn
    is running there, not only the one that dispatched it."""
    person = Person("once")
    world, sid, _sent = _while_a_later_turn_runs(tmp_path, person)
    (asked,) = person.asked
    assert isinstance(asked.question, Approval) and f"rm -rf {world.target}" in asked.question.detail
    assert asked.id.startswith(f"{sid}:")     # shown in the parent's conversation
    assert not world.target.exists()


class Silent:
    """A parent's host that shows the question and never answers it."""

    def __init__(self) -> None:
        self.asked: list[OpenQuestion] = []
        self.shown = threading.Event()

    def __call__(self, pending: OpenQuestion) -> None:
        self.asked.append(pending)
        self.shown.set()


def test_a_background_childs_question_closes_with_the_turn_it_was_shown_in(tmp_path: Path) -> None:
    """`main`'s unregister_gateway_notify at the end of a turn on a surface with no background transport: the
    question shown in that turn is withdrawn, so the child's command is refused and nothing runs."""
    person = Silent()
    world, _sid, sent = _while_a_later_turn_runs(tmp_path, person)
    (asked,) = person.asked
    assert asked.closed and world.target.exists()
    refusal = next(json.loads(c) for c in sent if "BLOCKED" in c)
    assert "the turn it was shown in ended" in refusal["error"]


def test_an_unattended_parents_child_is_judged_by_the_parents_setting(tmp_path: Path) -> None:
    """An API-server conversation has nobody to ask: its child follows `approvals.unattended_mode`, refused by
    default in that context's words and run when the setting approves (as a top-level conversation there)."""
    unattended = SessionOptions(source="api_server", platform="api_server", detached_results=False)
    target = tmp_path / "work" / "build"
    target.mkdir(parents=True)
    with provider(tmp_path, _queues(target)) as (home, environ, work, log):
        with Session.open(home, environ=environ, cwd=work, options=unattended) as session:
            session.run_turn("Clean up the build folder.")
        sent = [m["content"] for line in log.read_text().splitlines()
                for m in json.loads(line)["body"].get("messages", []) if m.get("role") == "tool"]
    refusal = next(json.loads(c) for c in sent if "BLOCKED" in c)
    assert "set approvals.unattended_mode: approve" in refusal["error"] and target.exists()

    allowed = tmp_path / "again"
    allowed.mkdir()
    target = allowed / "work" / "build"
    target.mkdir(parents=True)
    approve = "approvals:\n  unattended_mode: approve\n"
    with provider(allowed, _queues(target), config=approve) as (home, environ, work, _log), \
            Session.open(home, environ=environ, cwd=work, options=unattended) as session:
        session.run_turn("Clean up the build folder.")
    assert not target.exists()


def _profile_route(tmp_path: Path, target: Path, profile_approvals: str) -> tuple[Person, Path]:
    """A parent whose delegation backend routes the task to profile `coder` (its own home and config, with
    *profile_approvals* appended): the child asks or not by the profile's setting, and asks the parent's person."""
    options = OPTIONS.replace("        - {name: fast, model: fast-model}\n",
                              "        - {name: coder, profile: coder}\n")
    queues = {"": [delegate(tasks=[{"goal": "Clean the build folder", "option": "coder"}]), {"text": "Done."}],
              "Clean the build": [_remove(target), {"text": "I tried."}]}
    person = Person("deny")
    with provider(tmp_path, queues, options) as (home, environ, work, _log):
        install(home.path)
        coder = home.path / "profiles" / "coder"
        coder.mkdir(parents=True)
        (coder / "config.yaml").write_text((home.path / "config.yaml").read_text().split("delegation:")[0]
                                           + profile_approvals)
        with Session.open(home, environ=environ, cwd=work, options=SYNC, ask=person) as session:
            session.run_turn("Clean up the build folder.")
            (result,) = tool_results(session)
    assert result["results"][0]["route"]["backend"] == "pick"   # it really ran as the routed profile
    return person, target


def test_a_profile_routed_childs_command_is_put_to_the_parents_person(tmp_path: Path) -> None:
    target = tmp_path / "work" / "build"
    target.mkdir(parents=True)
    person, target = _profile_route(tmp_path, target, "")
    (asked,) = person.asked
    assert isinstance(asked.question, Approval) and f"rm -rf {target}" in asked.question.detail
    assert target.exists()


def test_a_profile_routed_child_follows_its_own_profiles_approval_mode(tmp_path: Path) -> None:
    """`main` b599102f3f: the routed profile's own `approvals.mode` governs its child, not the parent's."""
    target = tmp_path / "work" / "build"
    target.mkdir(parents=True)
    person, target = _profile_route(tmp_path, target, "approvals:\n  mode: \"off\"\n")
    assert person.asked == [] and not target.exists()
