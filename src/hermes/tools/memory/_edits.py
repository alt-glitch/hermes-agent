"""Each memory operation as a pure function of the store's current entries and its char limit.

An operation returns a `Change` (the entries to save and what to tell the model) or a `Refusal`
(the error the model reads). The wording is the product's: the model acts on it.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hermes.tools.memory._files import DELIMITER

PATCH_DROP_HINT = ("To drop text inside an entry, patch a longer span that contains it; "
                   "'remove' deletes the whole entry.")
_ALL_OR_NOTHING = " No operations were applied (batch is all-or-nothing)."
# Models re-type typography differently from what was stored: every quote and backtick folds to
# "'", every dash and minus to "-"; whitespace runs (re-wrapped lines, NBSP) to one space.
_FOLD = str.maketrans({**dict.fromkeys("\"`\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f", "'"),
                       **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-")})


@dataclass(frozen=True, slots=True)
class Refusal:
    """Nothing was written. `counted`: a failed consolidation attempt (the per-turn cap counts
    these). `over_budget`: the char limit refused it, so an oversized entry may be the real cause."""

    error: str
    fields: Mapping[str, Any] = field(default_factory=dict)
    counted: bool = False
    over_budget: bool = False

    def body(self) -> dict[str, Any]:
        return {"success": False, "error": self.error, **self.fields}


@dataclass(frozen=True, slots=True)
class Change:
    """`entries` is the new store; `write` is False when the call changes nothing on disk."""

    entries: list[str]
    message: str
    fields: Mapping[str, Any] = field(default_factory=dict)
    write: bool = True


def size(entries: Sequence[str]) -> int:
    return len(DELIMITER.join(entries))


def usage(entries: Sequence[str], limit: int) -> str:
    return f"{size(entries):,}/{limit:,}"


def threat(content: str) -> str | None:
    """Why *content* may not enter the system prompt, or None. Memory is shown in every future
    session, so the strict scope applies."""
    # The scanner belongs to the prompt package (it also screens context files); imported on use.
    from hermes.agent.prompt import _threats

    found = _threats.scan(content, "strict")
    if not found:
        return None
    if found[0].startswith("invisible_unicode_"):
        codepoint = found[0].removeprefix("invisible_unicode_")
        return f"Blocked: content contains invisible unicode character {codepoint} (possible injection)."
    return (f"Blocked: content matches threat pattern '{found[0]}'. Content is injected into the system prompt "
            "and must not contain injection or exfiltration payloads.")


# --- finding the entry -------------------------------------------------------------------------


def _folded(text: str) -> str:
    # A newline over-escaped to a literal backslash-n counts as whitespace too.
    return " ".join(text.replace("\\n", " ").translate(_FOLD).split())


def _containing(entries: Sequence[str], old_text: str) -> list[int]:
    """Entries holding *old_text*: byte-exact first, else typography-folded."""
    if exact := [i for i, e in enumerate(entries) if old_text in e]:
        return exact
    needle = _folded(old_text)
    if not any(c.isalnum() for c in needle):  # punctuation alone would select a whole entry
        return []
    return [i for i, e in enumerate(entries) if needle in _folded(e)]


def _find(entries: Sequence[str], old_text: str) -> list[int]:
    """The entries *old_text* selects; more than one means it is ambiguous. An entry equal to
    *old_text* wins over entries that merely contain it, so a short entry stays addressable when a
    longer sibling contains its whole text."""
    return [i for i, e in enumerate(entries) if e == old_text] or _containing(entries, old_text)


def _ambiguous(entries: Sequence[str], found: list[int]) -> bool:
    # Copies of one text (a batch patch can make one) are a single target: the first is taken.
    return len({entries[i] for i in found}) > 1


def _no_match(entries: Sequence[str], old_text: str, verb: str) -> tuple[str, list[str]]:
    """The error, and the entries sharing most words with *old_text*: a paraphrased or stale
    old_text usually still shares most of them."""
    def words(text: str) -> set[str]:
        return set(re.findall(r"\w+", text.lower()))
    wanted = words(old_text)
    scored = sorted(((len(wanted & words(e)) / len(wanted), i) for i, e in enumerate(entries)) if wanted else [],
                    key=lambda pair: (-pair[0], pair[1]))
    closest = [entries[i] for score, i in scored[:3] if score >= 0.3]
    hint = (" old_text must come from ONE entry ('§' separates entries); use one op per entry."
            if "§" in old_text else "")
    tail = " (closest_entries below)." if closest else "."
    return (f"No entry matched '{old_text}'.{hint} Retry the {verb} with old_text copied verbatim from the intended "
            f"entry{tail}"), closest


def _locate(entries: list[str], old_text: str, verb: str) -> int | Refusal:
    found = _find(entries, old_text)
    if _ambiguous(entries, found):
        shown = [entries[i][:80] + ("..." if len(entries[i]) > 80 else "") for i in _containing(entries, old_text)]
        return Refusal(f"Multiple entries matched '{old_text}'. Be more specific.", {"matches": shown})
    if not found:
        error, closest = _no_match(entries, old_text, verb)
        extra = {"closest_entries": closest} if closest else {}
        return Refusal(error, {**extra, "current_entries": entries}, counted=True)
    return found[0]


def patched(entry: str, old_text: str, new_text: str) -> str | Refusal:
    """*entry* with its one occurrence of *old_text* replaced. Single and batch patches share it."""
    count = sum(entry.startswith(old_text, i) for i in range(len(entry) - len(old_text) + 1))
    if count > 1:  # overlapping occurrences count: '00' occurs twice in '1000'
        return Refusal(f"'{old_text}' appears {count} times in the matched entry, and patch edits one span. "
                       "Include more surrounding text so old_text occurs once.")
    after = entry.replace(old_text, new_text, 1)
    if after == entry:
        return Refusal(f"Patch is a no-op: '{old_text}' -> '{new_text}' leaves the entry unchanged.")
    if blocked := threat(after):
        return Refusal(blocked)
    return after


# --- the single operations (the flat call shape older transcripts replay) ---------------------------


def overflow(entries: list[str], limit: int, content: str) -> Refusal:
    """A lone add over the limit: the live entries come back so the model can consolidate (its
    prompt snapshot may predate other sessions' writes)."""
    over = size([*entries, content]) - limit
    return Refusal(
        f"Memory at {size(entries):,}/{limit:,} chars; adding this entry ({len(content)} chars) would exceed the "
        f"limit by {over:,} chars. Retry as ONE 'operations' batch that removes or shortens (patch) stale entries "
        f"from current_entries below to free at least {over:,} chars AND adds this entry — the limit is checked "
        "only on the batch result.",
        {"current_entries": entries, "usage": usage(entries, limit)}, counted=True, over_budget=True)


def add(entries: list[str], limit: int, content: str) -> Change | Refusal:
    if content in entries:
        return Change(entries, "Entry already exists (no duplicate added).", write=False)
    if size([*entries, content]) > limit:
        return overflow(entries, limit, content)
    return Change([*entries, content], "Entry added.")


def remove(entries: list[str], limit: int, old_text: str) -> Change | Refusal:
    at = _locate(entries, old_text, "remove")
    if isinstance(at, Refusal):
        return at
    return Change(entries[:at] + entries[at + 1:], "Entry removed.", {"removed_entry": entries[at]})


def patch(entries: list[str], limit: int, old_text: str, new_text: str) -> Change | Refusal:
    at = _locate(entries, old_text, "patch")
    if isinstance(at, Refusal):
        return at
    after = patched(entries[at], old_text, new_text)
    if isinstance(after, Refusal):
        return after
    result = [*entries[:at], after, *entries[at + 1:]]
    if (total := size(result)) > limit:
        return Refusal(
            f"Patch would put memory at {total:,}/{limit:,} chars. Shorten the new text, or 'remove' other stale or "
            "less important entries to make room (see current_entries below), then retry — all in this turn.",
            {"current_entries": entries, "usage": usage(entries, limit)}, counted=True, over_budget=True)
    return Change(result, "Entry patched.", {"patched_entry_before": entries[at], "patched_entry_after": after})


# --- the batch (the advertised call shape) ----------------------------------------------------------


def _op_text(op: Mapping[str, Any]) -> tuple[str, str, str]:
    """`(action, content, old_text)`; whole-entry actions are stripped, a patch span keeps its
    whitespace (it is part of the text replaced: "tea " -> "coffee ")."""
    action = str(op.get("action") or "")
    content, old_text = str(op.get("content") or op.get("new_text") or ""), str(op.get("old_text") or "")
    return (action, content, old_text) if action == "patch" else (action, content.strip(), old_text.strip())


def _apply_one(working: list[str], action: str, content: str, old_text: str,
               pos: str) -> Refusal | tuple[str | None, str | None]:
    """Apply one op to *working* in place: `(entry it replaced or removed, entry a patch made)`
    (both None for an add), or the refusal whose error names the op."""
    if action == "add":
        if not content:
            return Refusal(f"{pos}: content is required.")
        if content not in working:  # a repeated add is idempotent, not a failure
            working.append(content)
        return None, None
    if action not in ("remove", "patch"):
        return Refusal(f"{pos}: unknown action. Use add, patch, or remove.")
    if not old_text.strip():
        return Refusal(f"{pos}: old_text is required.")
    if action == "patch" and not content.strip():
        return Refusal(f"{pos}: content is required — set this operation object's own 'content' to the new text for "
                       f"the old_text span. {PATCH_DROP_HINT}")
    found = _find(working, old_text)
    if _ambiguous(working, found):
        return Refusal(f"{pos}: '{old_text}' matched multiple distinct entries -- be more specific.")
    if not found:
        error, closest = _no_match(working, old_text, action)
        return Refusal(f"{pos}: {error}", {"closest_entries": closest} if closest else {})
    at, previous = found[0], working[found[0]]
    if action == "remove":
        del working[at]
        return previous, None
    after = patched(previous, old_text, content)
    if isinstance(after, Refusal):
        return Refusal(f"{pos}: {after.error}")
    working[at] = after
    return previous, after


def batch(entries: list[str], limit: int, ops: Sequence[Mapping[str, Any]], filename: str) -> Change | Refusal:
    """All operations or none, with the char limit checked on the final entries only, so one call
    can free room and add. A refusal does not echo the entries: the model already has them, and
    echoing grew the context each consolidation retry was meant to shrink."""
    def failed(error: str, fields: Mapping[str, Any] | None = None, *, over_budget: bool = False) -> Refusal:
        return Refusal(error + _ALL_OR_NOTHING, {"usage": usage(entries, limit), **(fields or {})}, counted=True,
                       over_budget=over_budget)

    working: list[str] = list(entries)
    removed: dict[int, str] = {}
    patched_from: dict[int, str] = {}
    patched_to: dict[int, str] = {}
    for n, op in enumerate(ops, 1):
        action, content, old_text = _op_text(op)
        outcome = _apply_one(working, action, content, old_text, f"Operation {n} ({action or 'unknown'})")
        if isinstance(outcome, Refusal):
            return failed(outcome.error, outcome.fields)
        previous, after = outcome
        if after is not None and previous is not None:
            patched_from[n], patched_to[n] = previous, after
        elif previous is not None:
            removed[n] = previous
    actions = [op.get("action") for op in ops]
    if entries and not working and actions != ["remove"]:
        return failed(f"Refusing to empty {filename}: this batch would remove every entry from a previously "
                      "non-empty store. Keep at least one entry — merge overlapping entries into a shorter one "
                      "instead of removing the last one. To delete the final entry deliberately, remove it alone "
                      "in a one-item batch.")
    # A remove-only batch or a lone repeated add never grows the store; like the single remove, it
    # is not refused for excess a lowered limit left behind.
    grows = not (all(a == "remove" for a in actions) or (len(ops) == 1 and working == entries))
    if grows and (total := size(working)) > limit:
        if actions == ["add"]:
            return overflow(entries, limit, _op_text(ops[0])[1])
        return failed(f"Applying all {len(ops)} operations would put memory at {total:,}/{limit:,} chars: free at "
                      f"least {total - limit:,} chars more. Add removes or shortening patches of other stale "
                      "entries to the same batch, then retry.", over_budget=True)
    # Whatever an op overwrote is named, by its 1-based op number: a write must never lose text silently.
    report = ({"patched_entries": patched_from, "patched_entries_after": patched_to} if patched_from else {}) | (
        {"removed_entries": removed} if removed else {})
    return Change(working, f"Applied {len(ops)} operation(s).", report)
