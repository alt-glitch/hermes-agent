"""A delegated child's dangerous command is put to the person the parent's turn reaches, or refused: never run
because nobody was asked (harness invariant 42).

Real `Session`s, real homes, the real approval gate and terminal, the scripted provider (one script per
conversation). `main` asks the parent's person for a child's flagged command (its child threads share the
parent's approval callback and session context), judges a cron or unattended parent's child by that parent's
`approvals.<ctx>_mode`, and refuses a background child's request no chat can show (`approval/notify_lease.py`,
#133514).
"""

import json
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

    def __call__(self, pending: OpenQuestion) -> None:
        self.asked.append(pending)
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


def test_a_background_child_nobody_can_be_asked_for_is_refused_in_mains_words(tmp_path: Path) -> None:
    target = tmp_path / "work" / "build"
    target.mkdir(parents=True)
    person = Person("once")
    queues = {"": [delegate(tasks=[{"goal": "Clean the build folder"}]), {"text": "Dispatched."},
                   {"text": "It could not."}],
              "Clean the build": [_remove(target), {"text": "I was refused."}]}
    with provider(tmp_path, queues) as (home, environ, work, log):
        with Session.open(home, environ=environ, cwd=work, ask=person) as session:
            done = threading.Event()
            session.on_completion(lambda _event: done.set())
            session.run_turn("Clean up the build folder.")
            assert done.wait(60), "the background child never finished"
        child_requests = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    sent = [m["content"] for body in child_requests for m in body.get("messages", []) if m.get("role") == "tool"]
    refusal = next(json.loads(c) for c in sent if "approval channel" in c)
    assert refusal["status"] == "blocked" and refusal["error"].startswith(
        "BLOCKED: no approval channel is available to ask the user")
    assert person.asked == [] and target.exists()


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
