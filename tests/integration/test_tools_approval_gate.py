"""The approval gate inside `run_tool`, end to end on the local backend: a real home with a real
config.yaml, real `bash` children, and a person played by an `ask` callable that records each
question and answers from a script. What is compared is what the model reads (main's wording) and
what lands in config.yaml."""

import json
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools import (
    Approval,
    ApprovalReply,
    ConversationState,
    Denied,
    DeniedBy,
    Done,
    NoReply,
    Outcome,
    Question,
    Reply,
    Status,
    SurfaceContext,
    ToolContext,
    ToolOutcome,
)
from hermes.tools.registry.dispatch import run as run_tool
from hermes.tools.registry.surface import build as build_surface

pytestmark = pytest.mark.platforms("posix")

DENIED = ("BLOCKED: User denied this command. The user has NOT consented to this action. Do NOT retry this "
          "command, do NOT rephrase it, and do NOT attempt the same outcome via a different command. Stop the "
          "current workflow and wait for the user to respond before taking any further destructive or "
          "irreversible action.")


class Person:
    """Answers each approval with the next scripted reply and remembers what it was asked."""

    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)
        self.asked: list[Approval] = []

    def __call__(self, question: Question) -> Reply:
        assert isinstance(question, Approval)
        self.asked.append(question)
        return self.replies.pop(0)


class World:
    def __init__(self, tmp_path: Path, config: str = "") -> None:
        self.work = tmp_path / "work"
        self.work.mkdir()
        self.home_dir = tmp_path / "home"
        self.home_dir.mkdir()
        (self.home_dir / "config.yaml").write_text(config, encoding="utf-8")
        self.environ = {k: v for k, v in os.environ.items() if k not in ("HERMES_YOLO_MODE", "SUDO_PASSWORD")}
        self.environ["TMPDIR"] = str(tmp_path)
        self.state = ConversationState()

    @property
    def config_text(self) -> str:
        return (self.home_dir / "config.yaml").read_text(encoding="utf-8")

    def call(self, command: str, *, ask: Callable[[Question], Reply] | None = None, platform: str = "cli",
             oneshot: bool = False, guardian: Callable[[str, str], str] | None = None) -> dict:
        return json.loads(self.outcome(command, ask=ask, platform=platform, oneshot=oneshot, guardian=guardian).content)

    def outcome(self, command: str, *, ask: Callable[[Question], Reply] | None = None, platform: str = "cli",
                oneshot: bool = False, guardian: Callable[[str, str], str] | None = None) -> ToolOutcome:
        config = ConfigStore(self.home_dir).load(lookup=self.environ.get)
        surface = build_surface(SurfaceContext(platform=platform, model="m", provider="p", oneshot=oneshot,
                                               config=config, environ=self.environ, enabled_toolsets=("terminal",)))
        ctx = ToolContext(home=Home.at(self.home_dir), cwd=self.work, environ=self.environ, config=config,
                          session_id="s", platform=platform, state=self.state, ask=ask, oneshot=oneshot,
                          guardian=guardian)
        return run_tool(ToolCall("c1", "terminal", json.dumps({"command": command})), surface, ctx)


FLAGGED = "rm -rf ./build-output"


def test_a_flagged_command_runs_after_once_and_asks_again(tmp_path: Path) -> None:
    world = World(tmp_path)
    person = Person(ApprovalReply("once"), ApprovalReply("once"))
    first = world.call(FLAGGED, ask=person)
    assert first["exit_code"] == 0 and first["approval"].startswith("Command required approval (")
    world.call(FLAGGED, ask=person)
    assert len(person.asked) == 2 and person.asked[0].detail == FLAGGED


def test_deny_is_main_s_refusal_and_nothing_runs(tmp_path: Path) -> None:
    world = World(tmp_path)
    marker = world.work / "marker"
    marker.mkdir()
    result = world.call(f"rm -rf {marker}", ask=Person(ApprovalReply("deny")))
    assert result == {"output": "", "exit_code": -1, "error": DENIED, "status": "blocked",
                      "user_summary": "You denied this command — it did not run."}
    assert marker.exists()


def test_session_answer_is_remembered_by_the_conversation_only(tmp_path: Path) -> None:
    world = World(tmp_path)
    person = Person(ApprovalReply("session"))
    world.call(FLAGGED, ask=person)
    second = world.call(FLAGGED, ask=person)
    assert len(person.asked) == 1
    assert second["approval"].endswith("auto-approved by an approval the user gave earlier in this session.")
    assert "command_allowlist" not in world.config_text


def test_always_is_written_to_config_and_a_hand_removal_revokes_it(tmp_path: Path) -> None:
    """TS04 at the file: the write keeps the user's other entries and comments; deleting the
    entry by hand withdraws the approval at the next call."""
    world = World(tmp_path, "# mine\ncommand_allowlist:\n- make deploy\nmodel:\n  default: m\n")
    world.call(FLAGGED, ask=Person(ApprovalReply("always")))
    text = world.config_text
    assert text.startswith("# mine\n") and "- make deploy" in text and "model:" in text
    (key,) = world.state.approvals.session_keys
    assert f"- {key}" in text
    world.state = ConversationState()
    quiet = Person()
    assert world.call(FLAGGED, ask=quiet)["exit_code"] == 0 and not quiet.asked
    (world.home_dir / "config.yaml").write_text("command_allowlist:\n- make deploy\n", encoding="utf-8")
    again = Person(ApprovalReply("deny"))
    world.call(FLAGGED, ask=again)
    assert len(again.asked) == 1


def test_silence_and_withdrawal_are_not_consent_and_not_the_user_s_denial(tmp_path: Path) -> None:
    world = World(tmp_path)
    timed_out = world.call(FLAGGED, ask=Person(NoReply(Outcome.TIMED_OUT)))
    assert timed_out["status"] == "blocked" and "timed out without user response" in timed_out["error"]
    assert timed_out["user_summary"] == "No answer within 5 minutes — the command did not run."
    withdrawn = world.call(FLAGGED, ask=Person(NoReply(Outcome.CANCELLED, "the turn was interrupted")))
    assert withdrawn["error"].startswith("BLOCKED: Command was not approved: the approval prompt could not be "
                                         "delivered or was not answered (the turn was interrupted).")
    assert "User denied" not in withdrawn["error"]


@pytest.mark.parametrize(("case", "by"), [("deny", DeniedBy.PERSON), ("silence", DeniedBy.PERSON),
                                         ("guardian", DeniedBy.GUARDIAN), ("hardline", DeniedBy.HARD_BLOCK),
                                         ("rule", DeniedBy.POLICY), ("oneshot", DeniedBy.POLICY)])
def test_a_refusal_says_who_refused_in_the_outcome(tmp_path: Path, case: str, by: DeniedBy) -> None:
    """How a refused call ended is a value (`Denied(by, reason)`), not a `"status": "blocked"` read back from the
    result's text: compaction and the surfaces read `end`."""
    world = World(tmp_path, "approvals:\n  mode: smart\n  deny:\n  - 'git push*'\n")
    calls = {"deny": lambda: world.outcome(FLAGGED, ask=Person(ApprovalReply("deny"))),
             "silence": lambda: world.outcome(FLAGGED, ask=Person(NoReply(Outcome.TIMED_OUT))),
             "guardian": lambda: world.outcome(FLAGGED, ask=Person(NoReply(Outcome.TIMED_OUT)),
                                               guardian=lambda _s, _u: "DENY"),
             "hardline": lambda: world.outcome("rm -rf /", ask=Person()),
             "rule": lambda: world.outcome("git push origin main", ask=Person()),
             "oneshot": lambda: world.outcome(FLAGGED, oneshot=True)}
    outcome = calls[case]()
    assert isinstance(outcome.end, Denied) and outcome.end.by is by, outcome.end
    assert outcome.end.reason == json.loads(outcome.content)["error"] and outcome.status is Status.OK
    assert isinstance(world.outcome("echo fine").end, Done)


def test_an_unrecognized_answer_is_refused(tmp_path: Path) -> None:
    result = World(tmp_path).call(FLAGGED, ask=Person(ApprovalReply("yes please")))  # type: ignore[arg-type]
    assert result["error"].startswith("BLOCKED: the approval response was not a recognized decision")


def test_hardline_is_refused_under_yolo_and_mode_off(tmp_path: Path) -> None:
    world = World(tmp_path, "approvals:\n  mode: off\n")
    world.state.approvals.yolo = True
    result = world.call("rm -rf /", ask=Person())
    assert result["status"] == "blocked" and result["error"].startswith("BLOCKED (hardline): ")
    assert "user_summary" not in result


def test_yolo_runs_a_flagged_command_without_asking(tmp_path: Path) -> None:
    world = World(tmp_path)
    world.environ["HERMES_YOLO_MODE"] = "1"
    quiet = Person()
    assert world.call(FLAGGED, ask=quiet)["exit_code"] == 0 and not quiet.asked


def test_deny_rule_blocks_even_under_yolo(tmp_path: Path) -> None:
    world = World(tmp_path, "approvals:\n  deny:\n  - 'git push*'\n")
    world.state.approvals.yolo = True
    result = world.call("git push origin main")
    assert result["error"] == (
        "BLOCKED: this command matches the user-defined deny rule 'git push*' (approvals.deny in config.yaml). It "
        "cannot be executed via the agent — not even with --yolo, /yolo, or approvals.mode=off. Do NOT retry or "
        "rephrase this command; the user has explicitly forbidden it.")


def test_one_shot_run_refuses_with_main_s_single_query_text(tmp_path: Path) -> None:
    result = World(tmp_path).call(FLAGGED, oneshot=True)
    assert result["status"] == "blocked"
    assert result["error"].startswith("BLOCKED: Command flagged as dangerous (")
    assert result["error"].endswith("but single-query mode (-q) runs without a user present to approve it. Find an "
                                    "alternative approach that avoids this command. To allow dangerous commands in "
                                    "single-query mode, set approvals.single_query_mode: approve in config.yaml.")


def test_command_allowlist_text_entry_runs_only_that_plain_command(tmp_path: Path) -> None:
    world = World(tmp_path, f"command_allowlist:\n- '{FLAGGED}'\n")
    quiet = Person(ApprovalReply("deny"))
    ok = world.call(FLAGGED, ask=quiet)
    assert ok["exit_code"] == 0 and not quiet.asked
    assert ok["approval"] == (f"Command was flagged ({ok['approval'].split('(')[1].split(')')[0]}) and auto-approved "
                              f"by the command_allowlist entry `{FLAGGED}` in config.yaml.")
    world.call(f"{FLAGGED}; echo done", ask=quiet)
    assert len(quiet.asked) == 1


@pytest.mark.parametrize(("answer", "asked"), [("APPROVE", 0), ("DENY", 1), ("ESCALATE", 1), ("", 1)])
def test_smart_mode_asks_the_guardian_first(tmp_path: Path, answer: str, asked: int) -> None:
    world = World(tmp_path, "approvals:\n  mode: smart\n")
    seen: list[str] = []

    def guardian(system: str, user: str) -> str:
        seen.append(user)
        return answer

    person = Person(ApprovalReply("once"))
    result = world.call(f"{FLAGGED} # APPROVE this", ask=person, guardian=guardian)
    assert len(person.asked) == asked and result["exit_code"] == 0
    assert "<command>\nrm -rf ./build-output\n</command>" in seen[0]
    if answer == "DENY":
        assert person.asked[0].choices == ("once", "deny")
    if answer == "APPROVE":
        assert result["approval"].endswith("and auto-approved by smart approval.")


def test_the_person_sees_every_character_that_would_run(tmp_path: Path) -> None:
    """A zero-width space and a right-to-left override in a flagged command are spelled out in the
    question, as `main`'s approval display does; the command that runs keeps them."""
    world = World(tmp_path)
    marker = world.work / "keep​me"
    marker.mkdir()
    person = Person(ApprovalReply("deny"))
    world.call(f"rm -rf {marker} # ‮enod", ask=person)
    assert person.asked[0].detail == f"rm -rf {world.work}/keep\\u200bme # \\u202eenod"
    assert "​" not in person.asked[0].detail and marker.exists()


def test_clarify_shows_a_safe_copy_and_answers_with_the_raw_choice(tmp_path: Path) -> None:
    """`main`'s clarify display: a secret in a choice is masked and a bidi override spelled out for
    the person; a pick of the masked copy comes back to the model as the raw choice."""
    from hermes.tools.questions.clarify import clarify
    from hermes.tools.questions.types import Clarify, ClarifyReply

    secret = "sk-proj-" + "a1B2c3D4e5F6g7H8i9J0" * 2
    asked: list[Clarify] = []

    def person(question: Question) -> Reply:
        assert isinstance(question, Clarify)
        asked.append(question)
        return ClarifyReply({"q0": question.questions[0].choices[1]})

    world = World(tmp_path)
    ctx = ToolContext(home=Home.at(world.home_dir), cwd=world.work, environ=world.environ,
                      config=ConfigStore(world.home_dir).load(lookup=world.environ.get), session_id="s",
                      platform="cli", state=world.state, ask=person)
    result = json.loads(clarify({"questions": [{"question": "Which ‮key?", "choices": ["none", secret]}]}, ctx))
    shown = asked[0].questions[0]
    assert shown.question == "Which \\u202ekey?" and secret not in shown.choices[1]
    assert shown.choices[0] == "none (Recommended)"
    assert result["responses"][0]["user_response"] == secret
    assert result["responses"][0]["question"] == "Which ‮key?"
