"""Questions a tool puts to the user mid-turn, and the replies it gets back.

A handler asks through `ToolContext.ask(question) -> Reply`; the session that runs the turn owns
the channel to the user (`hermes.agent`). `ToolContext.ask` is None when nobody can answer (a
one-shot run, a host that passed no `ask`), so a tool can tell "no channel" from "not answered".
"""

import enum
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal

Decision = Literal["once", "session", "always", "deny"]


class Outcome(enum.StrEnum):
    """How a question closed."""

    ANSWERED = "answered"
    CANCELLED = "cancelled"            # the turn was interrupted, or the host withdrew it
    TIMED_OUT = "timed_out"            # the host stopped waiting
    UNDELIVERED = "undelivered"        # it never reached the user


@dataclass(frozen=True, slots=True)
class Approval:
    """Permission for something a tool is about to do (a command line, a write)."""

    title: str
    detail: str                        # what will run, e.g. the command line
    choices: tuple[Decision, ...] = ("once", "session", "always", "deny")
    timeout: float | None = None       # seconds a host waits before answering TIMED_OUT (None: no limit)


@dataclass(frozen=True, slots=True)
class ClarifyQuestion:
    id: str                            # "q0", "q1", ...: the key its answer comes back under
    question: str
    choices: tuple[str, ...] = ()      # best first; empty means a free-text answer
    multi_select: bool = False


@dataclass(frozen=True, slots=True)
class Clarify:
    questions: tuple[ClarifyQuestion, ...]
    timeout: float | None = None       # seconds a host waits before answering TIMED_OUT (None: no limit)


class SecretPurpose(enum.StrEnum):
    """What a `Secret` asks for, so a surface that words it (a phone's lock screen) can say it as `main` does."""

    CREDENTIAL = "credential"                    # a variable a tool or skill needs (`main`'s `secret` request)
    ONE_TIME_CODE = "one_time_code"              # a site's verification code (`main`'s `vault.code`)
    SAVE_LOGIN = "save_login"                    # the sign-in name of a login to save (`main`'s `vault.save_login`)
    SAVE_LOGIN_PASSWORD = "save_login_password"  # that login's password, asked right after its sign-in name


@dataclass(frozen=True, slots=True)
class Secret:
    """A credential the tool needs; its value is never written to the transcript."""

    name: str
    description: str
    purpose: SecretPurpose = SecretPurpose.CREDENTIAL
    site: str = ""                     # the host a vault prompt is for ("" for a credential)


Question = Approval | Clarify | Secret


@dataclass(frozen=True, slots=True)
class ApprovalReply:
    decision: Decision
    reason: str | None = None          # with a deny: the person's words for why, relayed to the model


@dataclass(frozen=True, slots=True)
class ClarifyReply:
    """Answers by question id: a missing id is unanswered, an id mapped to None was skipped. *outcome* is how the
    question closed: answered, or (`main`'s settle_batch) timed out, cancelled or undelivered with the answers the
    person had already given one question at a time standing; *notice* says why, as `NoReply.notice`."""

    answers: Mapping[str, str | tuple[str, ...] | None] = field(default_factory=dict)
    outcome: Outcome = Outcome.ANSWERED
    notice: str = ""


@dataclass(frozen=True, slots=True)
class SecretReply:
    value: str | None = field(repr=False)  # None declines


@dataclass(frozen=True, slots=True)
class NoReply:
    outcome: Outcome
    notice: str = ""                   # why, in words a model can relay


Reply = ApprovalReply | ClarifyReply | SecretReply | NoReply

Asker = Callable[[Question], Reply]
"""What a handler calls: blocks until the question closes, returns how."""
