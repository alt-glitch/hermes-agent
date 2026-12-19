"""How Hermes itself speaks to the model mid-conversation: one envelope, one writer.

A notification is a `Notice` (kind, body, the session-relative thing it is about, whether it asks
the model to act, who it carries words from); `render` is the only code that writes the envelope,
`neutralise` escapes look-alikes in every other text before the model sees it. Reading a notice
back from stored text (this tree's envelope, `main`'s bracket forms) is `conversation.legacy`'s alone.
`POLICY` says, per kind, where it goes, when it is delivered, whether it may start a turn and how
a client labels its stored row. The ruleset in words: `notes/plans/notices.md`.
"""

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

REF_PATTERN: Final = r"[A-Za-z0-9_.:-]{1,128}"
_REF: Final = re.compile(REF_PATTERN)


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
    GUIDANCE = "turn-guidance"
    MODEL_SWITCH = "model-switch"
    SKILLS_RELOAD = "skills-reload"
    MCP_RECONCILE = "mcp-reconcile"
    PERSONALITY = "personality-switch"
    FIRST_CONTACT = "first-contact"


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
        case Kind.GUIDANCE:
            # How to answer this one message (a voice turn's), on the model's copy of it: `main` prefixes
            # such a note onto the model input and leaves the prompt alone, so the cached prefix survives
            # (`tui_gateway/session_notifications._prepend_note`, the CLI's voice prefix).
            return Spec(Placement.MODEL_COPY, Delivery.WITH_MESSAGE, Intent.INFORM)
        case Kind.MODEL_SWITCH | Kind.SKILLS_RELOAD | Kind.MCP_RECONCILE | Kind.PERSONALITY:
            # `/model` moved the conversation: the next message's model copy says so, as `main` prepends its note
            # to the next user message only (cli_model_switch_mixin.py, gateway slash_commands_model.py). A
            # personality change rides the same way; `main`'s terminal UI stores its pivot as a row of its own.
            return Spec(Placement.MODEL_COPY, Delivery.WITH_MESSAGE, Intent.INFORM)
        case Kind.FIRST_CONTACT:
            # The install's very first message on a human surface: a one-shot note after the person's words, on the
            # model's copy only (`main`'s agent/onboarding.first_contact_turn_note, appended as "first\n\n[note]";
            # the host decides when, gateway run_turn_prepare._hmwa_first_contact_notes).
            return Spec(Placement.MODEL_COPY, Delivery.WITH_MESSAGE, Intent.INFORM)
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
    def rides(self) -> bool:
        """Rides on the model's copy of a message without changing what the row is (a person's row
        stays the person's)."""
        return self.spec.placement is Placement.MODEL_COPY and self.spec.delivery is Delivery.WITH_MESSAGE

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


# Opaque proxy model ids (Palantir Foundry) are noise to a reader; stripped for display only (`main`'s
# format_model_for_display).
_OPAQUE_MODEL_PREFIXES = ("ri.language-model-service..language-model.",)


def _model_shown(model: str) -> str:
    for prefix in _OPAQUE_MODEL_PREFIXES:
        if model.startswith(prefix):
            return model[len(prefix):] or model
    return model


def model_switched(old: str, new: str, via: str, *, once: bool = False) -> Notice:
    """What the model is told on the first message after a `/model` switch, in `main`'s words."""
    return Notice(Kind.MODEL_SWITCH, f"[Note: model was just switched from {_model_shown(old)} to "
                                     f"{_model_shown(new)} via {via}. "
                                     f"{'This override applies to the next turn only. ' if once else ''}"
                                     "Adjust your self-identification accordingly.]")


def skills_reloaded(added: Sequence[tuple[str, str]], removed: Sequence[tuple[str, str]]) -> Notice:
    """What the model is told on the first message after `/reload skills` found changes, in `main`'s words and in
    the shape its prompt lists skills (`    - name: description`); each item is (name, description)."""
    sections = ["[USER INITIATED SKILLS RELOAD:"]
    for header, items in (("Added Skills:", added), ("Removed Skills:", removed)):
        if items:
            sections += ["", header, *(f"    - {name}: {about}" if about else f"    - {name}" for name, about in items)]
    sections += ["", "Use skills_list to see the updated catalog.]"]
    return Notice(Kind.SKILLS_RELOAD, "\n".join(sections))


def personality_switched(prompt: str) -> Notice:
    """What the model is told on the first message after `/personality` in the terminal UI or the desktop, in `main`'s
    words (tui_gateway/agent_callbacks.py `_apply_personality_to_session`'s pivot marker); *prompt* is the new
    persona's text, empty when the personality was cleared."""
    return Notice(Kind.PERSONALITY, "[System: The user has changed the assistant's personality. From this point "
                                    f"forward, adopt the following persona and respond accordingly: {prompt}]"
                  if prompt else "[System: The user has cleared the personality overlay. From this point forward, "
                                 "respond in your normal default style.]")


def mcp_reconciled(added: Sequence[str], restarted: Sequence[str], removed: Sequence[str], tools: int) -> Notice:
    """What the model is told after `/reload mcp`, in `main`'s words (tools/mcp/schema.py
    `format_mcp_reconcile_notice`, there inside a `<system-reminder>`)."""
    parts = [f"{label}: {', '.join(sorted(names))}"
             for label, names in (("added", added), ("restarted", restarted), ("removed", removed)) if names]
    detail = f" ({'; '.join(parts)})" if parts else ""
    summary = f"{tools} MCP tool(s) available" if tools else "no MCP tools available"
    return Notice(Kind.MCP_RECONCILE, f"MCP servers reconciled{detail}; {summary}.")
