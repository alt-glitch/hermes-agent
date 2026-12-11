"""The one reader of text forms: a user row stored without parts (written by `main`, or by this tree
before parts were kept, or edited by `main` since) becomes a `UserMessage`, once, at the store's
boundary.

This is the only module of the package that knows the forms by their spelling: the notice
envelope's opening, `main`'s bracket notices (`LEGACY`, the notices lead's table of every form ever
stored), the image hint lines and `[screenshot]` markers. What it finds is kept as an `Earlier` part
(the row's text, sent and shown exactly as stored, so a resumed request is byte-equal to what was
sent before) with what the text says it is; nothing downstream reads the text again.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from hermes.agent.conversation import wire
from hermes.agent.conversation.parts import Detail, Earlier, Image, Kept, Linked, UserMessage
from hermes.agent.notices import POLICY, REF_PATTERN, TAG, Intent, Kind, Notice, Source, Urgency, notice_ref, render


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
HINT = re.compile(r"^\[Image attached(?P<local> at)?: (?P<ref>.+)\]$")
MARKER = re.compile(r"^\[screenshot(?: detail=(?P<detail>low|high|auto))?\]$")


_ENVELOPE = re.compile(
    rf'<{TAG} kind="(?P<kind>[a-z-]+)"(?: ref="(?P<ref>{REF_PATTERN})")?(?: from="(?P<source>user)")?'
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


# A recall fenced onto a message: this tree's notice, `main`'s `<memory-context>` block.
_RECALLED = re.compile(r'<hermes-notice kind="memory-recall"[^>\n]*>\n[\s\S]*?\n</hermes-notice>')
_FENCED = re.compile(r"<\s*memory-context\s*>[\s\S]*?</\s*memory-context\s*>", re.IGNORECASE)
_DELEGATION_FRAME = re.compile(r"\[ASYNC DELEGATION BATCH COMPLETE — (?P<ref>[^\]\n]+)\]")


def decode(content: str, api_content: str | None = None) -> UserMessage:
    """A user row from its stored text: *api_content* (what the model was sent, when it differs) and
    *content* (what clients show). A row that is exactly one envelope (stored by this tree before
    parts were kept) is that `Notice` again; anything else keeps its text as an `Earlier` part."""
    sent = api_content if api_content is not None else content
    if sent == content and (notice := parse(sent)) is not None and render(notice) == sent \
            and wire.stored(as_notice := UserMessage((notice,))).content == content:
        return as_notice
    hit = recognise(sent)
    frame = _DELEGATION_FRAME.match(sent.lstrip()) if hit is not None and hit.kind is Kind.DELEGATION else None
    unrecalled = _RECALLED.sub("", _FENCED.sub("", sent)).rstrip()
    return UserMessage((Earlier(sent, content, hit.kind if hit else None, hit is None or hit.kind is Kind.REDIRECT,
                                unrecalled if unrecalled != sent.rstrip() else sent, pieces(sent),
                                frame["ref"] if frame else None),))


def pieces(text: str) -> tuple[str | Image, ...]:
    """The row cut where its pictures stood, when its `[screenshot]` lines pair one to one with its
    `[Image attached ...]` hints (`main`'s stored form of a message with pictures); () otherwise. A
    picture kept on a path the profile still has can be sent again (the replay)."""
    lines = text.split("\n")
    markers = [(i, m["detail"]) for i, line in enumerate(lines) if (m := MARKER.match(line))]
    hints = [m for line in lines if (m := HINT.match(line))]
    if not markers or len(hints) != len(markers):
        return ()
    out: list[str | Image] = []
    start = 0
    for (i, detail), hint in zip(markers, hints, strict=True):
        if i > start:
            out.append("\n".join(lines[start:i]))
        source = Kept(Path(hint["ref"]), None) if hint["local"] else Linked(hint["ref"])
        out.append(Image(source, None, Detail(detail) if detail else Detail.UNNAMED))
        start = i + 1
    if start < len(lines):
        out.append("\n".join(lines[start:]))
    return tuple(out)
