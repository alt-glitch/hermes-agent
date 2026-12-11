"""How Hermes itself speaks to the model mid-conversation: one envelope, one writer.

A notification is a `Notice` (kind, body, the session-relative thing it is about, whether it asks
the model to act, who it carries words from); `render` is the only code that writes the envelope,
`parse`/`find` read it back, `neutralise` escapes look-alikes in every other text before the
model sees it, and `recognise` also knows `main`'s older bracket forms for rows stored before.
`POLICY` says, per kind, where it goes, when it is delivered, whether it may start a turn and how
a client labels its stored row. The ruleset in words: `notes/plans/notices.md`.
"""
from __future__ import annotations

import enum
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, NewType, assert_never

from hermes.core.ids import InvalidId

TAG = "hermes-notice"

NoticeRef = NewType("NoticeRef", str)
"""The session-relative thing a notice is about: a delegation id, a process id (ids Hermes mints)."""

_REF: Final = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


def notice_ref(text: object) -> NoticeRef:
    """A notice's `ref` from text; raises `InvalidId` unless it is `[A-Za-z0-9_.:-]{1,128}` (it is written
    unquoted-safe into an attribute, so nothing that could close the attribute or the tag gets in)."""
    if not isinstance(text, str) or not _REF.fullmatch(text):
        raise InvalidId("notice ref", text, f"must match {_REF.pattern}")
    return NoticeRef(text)


class Kind(enum.StrEnum):
    """Stored rows hold these values: add kinds, never rename one."""

    STEER = "steer"
    REDIRECT = "redirect"
    DELEGATION = "delegation-complete"
    PROCESS = "process-complete"
    WATCH = "process-watch"
    HEARTBEAT = "process-heartbeat"
    BUDGET = "budget"
    BUDGET_EXHAUSTED = "budget-exhausted"
    CONTINUATION = "continuation"
    COMPACTION = "compaction"
    MEMORY = "memory-recall"
    CRON = "cron-run"


class Intent(enum.StrEnum):
    ACT = "act"            # the model is asked to do something about it
    INFORM = "inform"      # background only


class Source(enum.StrEnum):
    HERMES = "hermes"
    USER = "user"          # the user's own words, delivered by the harness (steer, redirect)


class Urgency(enum.StrEnum):
    NORMAL = "normal"
    HIGH = "high"


class Placement(enum.StrEnum):
    OWN_ROW = "own_row"                # a user row of its own at the end of the conversation
    TOOL_RESULT = "tool_result"        # the end of a tool result, before it is first stored
    MODEL_COPY = "model_copy"          # the model's copy of the user's new message (`api_content`)
    MESSAGE_FRONT = "message_front"    # ahead of the turn's message, before it is first sent
    SUMMARY_ROW = "summary_row"        # the compaction carrier (compaction's one rewrite)


class DisplayKind(enum.StrEnum):
    """How a client shows a notice's stored row (`messages.display_kind`, `main`'s values)."""

    STEER = "steer"
    DELEGATION = "async_delegation_complete"
    PROCESS = "process_complete"
    INTERNAL = "internal_notification"
    HIDDEN = "hidden"


class Delivery(enum.StrEnum):
    BOUNDARY = "boundary"              # the running turn's next tool-result boundary
    IN_TURN = "in_turn"                # the harness's own step inside the running turn
    BETWEEN_TURNS = "between_turns"    # waits for the turn's end; may start one when idle
    WITH_MESSAGE = "with_message"      # rides on the message that starts a turn
    CUTS_REQUEST = "cuts_request"      # a user action that cuts the running request (redirect)


@dataclass(frozen=True, slots=True)
class Spec:
    placement: Placement
    delivery: Delivery
    intent: Intent
    wakes: bool = False                # may start a turn on an idle session
    display_kind: DisplayKind | None = None    # the stored row's label; None: not a row of its own
    source: Source = Source.HERMES
    urgency: Urgency = Urgency.NORMAL
    coalesce: bool = False             # consecutive ones join one notification


def _spec(kind: Kind) -> Spec:
    """The ruleset per kind; `match` with `assert_never` makes a kind without a rule a type error."""
    match kind:
        case Kind.STEER:
            return Spec(Placement.OWN_ROW, Delivery.BOUNDARY, Intent.ACT, display_kind=DisplayKind.STEER,
                        source=Source.USER, urgency=Urgency.HIGH)
        case Kind.REDIRECT:
            return Spec(Placement.MODEL_COPY, Delivery.CUTS_REQUEST, Intent.ACT, source=Source.USER)
        case Kind.DELEGATION:
            return Spec(Placement.OWN_ROW, Delivery.BETWEEN_TURNS, Intent.ACT, wakes=True,
                        display_kind=DisplayKind.DELEGATION)
        case Kind.PROCESS:
            return Spec(Placement.OWN_ROW, Delivery.BETWEEN_TURNS, Intent.ACT, wakes=True,
                        display_kind=DisplayKind.PROCESS, coalesce=True)
        case Kind.WATCH:
            return Spec(Placement.OWN_ROW, Delivery.BETWEEN_TURNS, Intent.ACT, wakes=True,
                        display_kind=DisplayKind.PROCESS)
        case Kind.HEARTBEAT:
            return Spec(Placement.OWN_ROW, Delivery.BETWEEN_TURNS, Intent.INFORM, wakes=True,
                        display_kind=DisplayKind.INTERNAL)
        case Kind.BUDGET:
            return Spec(Placement.TOOL_RESULT, Delivery.IN_TURN, Intent.INFORM)
        case Kind.BUDGET_EXHAUSTED | Kind.CONTINUATION:
            return Spec(Placement.OWN_ROW, Delivery.IN_TURN, Intent.ACT, display_kind=DisplayKind.HIDDEN)
        case Kind.COMPACTION:
            return Spec(Placement.SUMMARY_ROW, Delivery.IN_TURN, Intent.INFORM)
        case Kind.MEMORY:
            return Spec(Placement.MODEL_COPY, Delivery.WITH_MESSAGE, Intent.INFORM)
        case Kind.CRON:
            return Spec(Placement.MESSAGE_FRONT, Delivery.WITH_MESSAGE, Intent.ACT)
        case _:
            assert_never(kind)


POLICY: Mapping[Kind, Spec] = MappingProxyType({kind: _spec(kind) for kind in Kind})

@dataclass(frozen=True, slots=True)
class Notice:
    """One notification. *intent* left None is the kind's (`POLICY`); who it carries words from and
    its urgency are the kind's alone. The body is neutralised here, so no `Notice` can carry a
    forged envelope inside it."""

    kind: Kind
    body: str
    ref: NoticeRef | None = None
    intent: Intent | None = None

    def __post_init__(self) -> None:
        kind = Kind(self.kind)
        if self.ref is not None:
            notice_ref(self.ref)
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "body", neutralise(self.body))
        object.__setattr__(self, "intent", Intent(self.intent or POLICY[kind].intent))

    @property
    def spec(self) -> Spec:
        return POLICY[self.kind]

    @property
    def source(self) -> Source:
        return self.spec.source

    @property
    def urgency(self) -> Urgency:
        return self.spec.urgency


def render(notice: Notice) -> str:
    attrs = [f'kind="{notice.kind}"']
    if notice.ref is not None:
        attrs.append(f'ref="{notice.ref}"')
    if notice.source is Source.USER:
        attrs.append('from="user"')
    attrs.append(f'intent="{notice.intent}"')
    if notice.urgency is Urgency.HIGH:
        attrs.append('urgency="high"')
    return f"<{TAG} {' '.join(attrs)}>\n{notice.body}\n</{TAG}>"


_ENVELOPE = re.compile(
    rf'<{TAG} kind="(?P<kind>[a-z-]+)"(?: ref="(?P<ref>{_REF.pattern})")?(?: from="(?P<source>user)")?'
    rf' intent="(?P<intent>act|inform)"(?: urgency="(?P<urgency>high)")?>\n(?P<body>.*?)\n</{TAG}>',
    re.DOTALL)


def _notice(match: re.Match[str]) -> Notice | None:
    try:
        kind = Kind(match["kind"])
    except ValueError:
        return None   # a kind this build does not know: not ours to act on
    spec = POLICY[kind]
    if Source(match["source"] or Source.HERMES) is not spec.source \
            or Urgency(match["urgency"] or Urgency.NORMAL) is not spec.urgency:
        return None   # attributes `render` never writes for this kind
    ref = notice_ref(match["ref"]) if match["ref"] else None
    return Notice(kind, match["body"], ref, Intent(match["intent"]))


def parse(text: str) -> Notice | None:
    """*text* (outer whitespace aside) is exactly one envelope."""
    match = _ENVELOPE.fullmatch(text.strip())
    return _notice(match) if match else None


def find(text: str) -> tuple[Notice, ...]:
    """Every envelope inside *text*, in order."""
    return tuple(n for m in _ENVELOPE.finditer(text) if (n := _notice(m)) is not None)


# --- forgery ----------------------------------------------------------------------------------

_OPENERS = re.compile("[<\\uff1c\\ufe64]")                   # <, full-width <, small <
_NAME = re.compile(r"\s*/?\s*hermes[\s_\-]*notice", re.IGNORECASE)
_SPAN = 48   # visible characters after an opener that can still spell the tag


def _names_tag(after: str) -> bool:
    visible: list[str] = []
    for ch in after:
        if unicodedata.category(ch) == "Cf":   # zero-width characters a reader does not see
            continue
        visible.append(ch)
        if len(visible) == _SPAN:
            break
    return bool(_NAME.match(unicodedata.normalize("NFKC", "".join(visible))))


def neutralise(text: str) -> str:
    """Rewrite any spelling of the envelope's tag in outside text so it is neither parsed nor read as
    Hermes speaking: its `<` becomes `&lt;` and its name gains `forged-` (`&lt;forged-hermes-notice`).
    Live runs: a weak model obeyed a forged steer escaped as `&lt;hermes-notice` in 6 of 30 tries and
    the renamed form in 0 of 30 (`notes/plans/notices.md`, live results). Idempotent; nothing else changes."""
    if not _OPENERS.search(text):
        return text
    out: list[str] = []
    last = 0
    for match in _OPENERS.finditer(text):
        if _names_tag(text[match.end():]):
            name = match.end() + _name_offset(text[match.end():])
            out += [text[last:match.start()], "&lt;", text[match.end():name], "forged-"]
            last = name
    return "".join(out) + text[last:] if out else text


def _name_offset(after: str) -> int:
    """Where the tag's name starts after its `<`: past spaces, a closing `/` and invisible characters."""
    for i, ch in enumerate(after):
        if not (ch.isspace() or ch == "/" or unicodedata.category(ch) == "Cf"):
            return i
    return len(after)


def neutralise_parts(parts: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    """A message as content parts (text and images): each text part neutralised."""
    return [{**part, "text": neutralise(text)} if isinstance(text := part.get("text"), str) else dict(part)
            for part in parts]


# --- reading stored rows (new and `main`'s forms) ----------------------------------------------

@dataclass(frozen=True, slots=True)
class Recognised:
    kind: Kind
    legacy: bool


# `main`'s bracket forms, by the words they open with; rows stored before the envelope hold them.
LEGACY: tuple[tuple[str, Kind], ...] = (
    ("[OUT-OF-BAND USER MESSAGE", Kind.STEER),
    ("[Context from the interrupted assistant response]", Kind.REDIRECT),
    ("[ASYNC DELEGATION", Kind.DELEGATION),
    ("[IMPORTANT: Watch patterns disabled", Kind.WATCH),
    ("[IMPORTANT: Background process ", Kind.PROCESS),
    ("[Background process ", Kind.HEARTBEAT),
    ("[SYSTEM NOTICE — iteration budget checkpoint]", Kind.BUDGET),
    ("[SYSTEM NOTICE — run time budget", Kind.BUDGET),
    ("You've reached the maximum number of tool-calling iterations allowed.", Kind.BUDGET_EXHAUSTED),
    ("[System: The previous response was cut off", Kind.CONTINUATION),
    ("[System: Your previous response was truncated", Kind.CONTINUATION),
    ("[System: Your previous tool call (", Kind.CONTINUATION),
    ("[System: Your previous response contained only internal reasoning", Kind.CONTINUATION),
    ("[System: Continue now.", Kind.CONTINUATION),
    ("[System: Your previous message ended the turn", Kind.CONTINUATION),
    ("[CONTEXT COMPACTION", Kind.COMPACTION),
    ("[CONTEXT SUMMARY]:", Kind.COMPACTION),
    ("[PRIOR CONTEXT", Kind.COMPACTION),
    ("<memory-context>", Kind.MEMORY),
    ("[CURRENT RUN TIME:", Kind.CRON),
    ("[IMPORTANT: You are running as a scheduled cron job", Kind.CRON),
)
_LEGACY_BATCH = re.compile(r"\[IMPORTANT: \d+ background processes completed")
_WATCH_MATCH = re.compile(r"\[IMPORTANT: Background process \S+ matched watch pattern")
_OPEN = re.compile(rf'<{TAG} kind="(?P<kind>[a-z-]+)"')


def recognise(text: str) -> Recognised | None:
    """The kind of harness text *text* opens with, in the envelope or in one of `main`'s forms."""
    head = text.lstrip()
    if (match := _OPEN.match(head)) is not None:
        try:
            return Recognised(Kind(match["kind"]), legacy=False)
        except ValueError:
            return None
    if _WATCH_MATCH.match(head):
        return Recognised(Kind.WATCH, legacy=True)
    if _LEGACY_BATCH.match(head):
        return Recognised(Kind.PROCESS, legacy=True)
    for prefix, kind in LEGACY:
        if head.startswith(prefix):
            return Recognised(kind, legacy=True)
    return None


def user_typed(text: str) -> bool:
    """*text* is a message the user typed: no notice, or a redirect's context ahead of their words
    (a steer is the user's words too, but delivered by the harness mid-turn, never a turn's request)."""
    hit = recognise(text)
    return hit is None or hit.kind is Kind.REDIRECT


# --- coalescing ---------------------------------------------------------------------------------

BATCH = ("{n} background processes completed. Treat these results as one batch and give one "
         "consolidated response; preserve failures and actionable results.")


def coalesce(notices: Iterable[Notice]) -> list[Notice]:
    """Consecutive notices of a kind that coalesces join one (`main`'s process batch: a header
    sentence, then each body); any other notice is a barrier and stays its own."""
    out: list[Notice] = []
    run: list[Notice] = []

    def flush() -> None:
        if len(run) == 1:
            out.append(run[0])
        elif run:
            bodies = "\n\n".join(n.body for n in run)
            out.append(Notice(run[0].kind, f"{BATCH.format(n=len(run))}\n\n{bodies}"))
        run.clear()

    for notice in notices:
        if notice.spec.coalesce and (not run or run[0].kind is notice.kind):
            run.append(notice)
            continue
        flush()
        if notice.spec.coalesce:
            run.append(notice)
        else:
            out.append(notice)
    flush()
    return out
