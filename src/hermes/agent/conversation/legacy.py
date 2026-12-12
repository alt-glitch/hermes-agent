"""The one reader of text forms: a row stored without parts (written by `main`, or by this tree before
parts were kept, or edited by `main` since) becomes a typed message, once, at the store's boundary.

This is the only module of the package that knows the forms by their spelling: the notice envelope's
opening, `main`'s bracket notices (`LEGACY`, the notices lead's table of every form ever stored), the
image hint lines and `[screenshot]` markers, a compaction's carrier (its prefixes, end and prior lines)
and its stubs (the one-line stub, the demotion line, the archive pointer, the skill marker). What it
finds keeps the row's text byte for byte (`Earlier`, `Summary.raw`, `Stub.content`), so a resumed request
is byte-equal to what was sent before, beside what the text says it is; nothing downstream reads the
text again.
"""

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from hermes.agent.compaction.policy import texts
from hermes.agent.conversation import wire
from hermes.agent.conversation.parts import (
    Detail,
    Earlier,
    Image,
    Kept,
    Layout,
    Linked,
    Stub,
    StubKind,
    Summary,
    UserMessage,
)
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
    parts were kept) is that `Notice` again; a compaction's carrier is its `Summary`; anything else
    keeps its text as an `Earlier` part."""
    sent = api_content if api_content is not None else content
    if (summary := carrier(sent, "user")) is not None and sent == content:
        return UserMessage((summary,))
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


# --- a compaction's carrier ----------------------------------------------------------------------

_PARAPHRASE_WINDOW = 400


@cache
def _snapshot_section() -> re.Pattern[str]:
    post = texts()["post"]
    headings = "|".join(re.escape(h) for h in (post["snapshot_heading"], post["legacy_heading"]))
    return re.compile(rf"(?ms)^(?:{headings})\s*\n.*?(?=^## |\Z)")


def _mark(text: str, key: str) -> str:
    """The frame string *key* as *text* holds it: the envelope's, else `main`'s bracket one (rows
    stored before the envelope). The envelope's end contains the old end line, so it is looked for first."""
    frame = texts()["frame"]
    return frame[key] if frame[key] in text else frame["legacy"][key]


def _has_prefix(text: str, paraphrased: bool) -> bool:
    frame = texts()["frame"]
    if text.startswith((frame["prefix"], frame["sentence"], frame["legacy_prefix"], *frame["historical_prefixes"])):
        return True
    marker = frame["marker_prefix"]
    if not (paraphrased and text.startswith(marker)):
        return False
    window = text[len(marker):len(marker) + _PARAPHRASE_WINDOW].lower()
    return any(t in window for t in ("compacted", "handoff")) and bool(_snapshot_section().search(text))


def _is_carrier(text: str, paraphrased: bool) -> bool:
    text = text.lstrip()
    delimiter = _mark(text, "delimiter")
    if delimiter in text:
        return _has_prefix(text.split(delimiter, 1)[1].lstrip(), paraphrased)
    return _has_prefix(text, paraphrased)


def _prior(text: str) -> str:
    """A carrier's kept row's own text ("" when it held only the summary)."""
    delimiter, header, end = _mark(text, "delimiter"), _mark(text, "prior_header"), _mark(text, "end")
    if delimiter in text:
        prior = text.split(delimiter, 1)[0].strip()
        return prior[len(header):].lstrip() if prior.startswith(header) else prior
    if end in text:
        return text.split(end, 1)[1].lstrip()
    return ""


def _unprefixed(text: str) -> str:
    """The summary a carrier holds: no prior content, prefix or end marker."""
    frame = texts()["frame"]
    text = text.strip()
    if (delimiter := _mark(text, "delimiter")) in text:
        text = text.split(delimiter, 1)[1].strip()
    for prefix in (frame["prefix"], frame["sentence"], frame["legacy_prefix"], *frame["historical_prefixes"],
                   frame["marker_prefix"]):
        if text.startswith(prefix):
            text = text[len(prefix):].lstrip()
            break
    return text[:end].rstrip() if (end := text.find(_mark(text, "end"))) >= 0 else text


def _body(text: str) -> str:
    """The summary without the archive list (it stays on the stored row only)."""
    text, heading = _unprefixed(text), texts()["post"]["archive_heading"]
    if heading not in text:
        return text
    pattern = r"\n*" + re.escape(heading) + r"(?:\n- [^\n]*cache/pruned/[A-Za-z0-9_.-]+)+(?=\n|$)"
    return re.sub(pattern, "", text).rstrip()


def _unframed(text: str) -> str:
    """A request as typed, without the frame an earlier restatement put ahead of it."""
    marker = _mark(text, "in_progress")
    return text.rsplit(marker, 1)[1].removeprefix("\n") if marker in text else text


def _restated(text: str) -> str | None:
    """The request a user-role carrier restates after its last end line, None when none."""
    end = _mark(text, "end")
    if end not in text:
        return None
    after = text.rsplit(end, 1)[1]
    return _unframed(after) if _mark(after, "in_progress") in after else None


def carrier(text: str, role: str, *, calls: bool = False) -> Summary | None:
    """*text* (a row's) as a compaction's summary carrier, recognised as `main` recognises one, so a
    resumed session finds it again; None for any other row. The text is kept exactly (`raw`)."""
    if not _is_carrier(text, role == "assistant" and not calls):
        return None
    prior = _prior(text)
    layout = Layout.MERGED if _mark(text, "delimiter") in text else Layout.AHEAD if prior else Layout.OWN_ROW
    hit = recognise(prior) if prior else None
    restated = (_restated(text) or "") if role == "user" else ""
    archives = tuple(dict.fromkeys(_ARCHIVE_REF.findall(text)))
    return Summary(text, _body(text), layout, prior, hit.kind if hit else None, restated, archives, marked(text),
                   raw=text)


# --- a compaction's stubs ------------------------------------------------------------------------

_POINTER = re.compile(r" — full result: \S*?(cache/pruned/[A-Za-z0-9_.-]+)")
_ARCHIVE_REF = re.compile(r"cache/pruned/[A-Za-z0-9_.-]+")
_DEMOTED = re.compile(r"\[[^\s\]]* output demoted at compaction — [\d,]+ chars preserved in session history\.")
_MARKER_PREFIX = "[SKILL_PRUNED:"


@cache
def _skill_marker() -> re.Pattern[str]:
    return re.compile(re.escape(_MARKER_PREFIX) + r"[^\]]*?reload with skill_view\(name='([^']+)'\)")


def marked(text: str) -> tuple[str, ...]:
    """The skills a stored text's `[SKILL_PRUNED: ...]` markers name, in order, once each."""
    return tuple(dict.fromkeys(m.group(1) for m in _skill_marker().finditer(text or "")))


def _pointer(content: str) -> str | None:
    if len(content) >= 2_000 or texts()["stubs"]["pointer"] not in content:
        return None
    return m.group(1) if (m := _POINTER.search(content)) is not None else None


def stub(content: object) -> Stub | None:
    """A stored tool result that is already one of compaction's shortened forms (`main`'s or this
    tree's before parts were kept), as `main` tells one; None for a tool's own output."""
    if not isinstance(content, str):
        return None
    stubs = texts()["stubs"]
    rule = texts()["skills"]["rule"]
    bare = content.replace(f"\n\n{rule}", "")
    archive = _pointer(bare)
    if content == stubs["placeholder"]:
        kind = StubKind.CLEARED
    elif content.startswith("[Duplicate tool output"):
        kind = StubKind.DUPLICATE
    elif content.startswith("[screenshot removed"):
        kind = StubKind.NO_PICTURES
    elif content.startswith(stubs["archived"]):
        kind = StubKind.ARCHIVED
    elif len(bare) < 1_000 and _DEMOTED.match(bare):
        kind = StubKind.DEMOTED
    elif archive is not None or (bare.startswith("[") and (" chars)" in bare or " chars result)" in bare)
                                 and len(bare) < 400):
        kind = StubKind.STUB
    else:
        return None
    failed = bare.startswith("[skill_view] ") and " FAILED" in bare.split(" (", 1)[0]
    return Stub(kind, content, archive, marked(content), failed, ruled=bare != content)
