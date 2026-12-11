"""What the user is told after a review: one line per write the fork made, in `main`'s words.

A line is a `Phrase`: a `display.review.*` locale key with its fields (a field may be a phrase of
its own, a label or a verb), or the tool's own message as written. The host renders it through its
catalog of the user's language (`Lookup`, e.g. the CLI's `Strings.get`); the default is English.

Which results become lines follows `main`'s summary (`summarize_background_review_actions`): only
successful results of the fork's own `memory` and `skill_manage` calls; `on` names what changed
(the tool's message, or "Memory updated"), `verbose` quotes it, `off` says nothing.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.agent.review._texts import english

Lookup = Callable[[str], str | None]
_NOTIFY = frozenset({"memory", "skill_manage"})
_VERBS = {"create": "created", "patch": "patched", "edit": "rewritten", "write_file": "written",
          "remove_file": "removed", "delete": "deleted"}
_MEMORY_OPS = {"add": ("\u2795", "content", 120), "replace": ("\u270f\ufe0f", "content", 120),
               "patch": ("\u270f\ufe0f", "content", 120), "remove": ("\u2796", "old_text", 60)}  # main's glyphs
_DETAIL = (("action", "?"), ("target", "memory"), ("content", ""), ("old_text", ""), ("name", ""),
           ("old_string", ""), ("new_string", ""))
MODES = frozenset({"off", "on", "verbose"})


@dataclass(frozen=True, slots=True)
class Phrase:
    """A locale *key* (under `display.review`) formatted with *fields*; with no key, *text* as is."""

    key: str = ""
    fields: tuple[tuple[str, str | Phrase], ...] = ()
    text: str = ""

    def render(self, lookup: Lookup = english) -> str:
        if not self.key:
            return self.text
        template = lookup(self.key) or english(self.key) or self.key
        values = {name: value.render(lookup) if isinstance(value, Phrase) else value for name, value in self.fields}
        try:
            return template.format(**values)
        except (KeyError, IndexError, ValueError):
            return template


def _say(key: str, **fields: str | Phrase) -> Phrase:
    return Phrase(f"display.review.{key}", tuple(fields.items()))


@dataclass(frozen=True, slots=True)
class ReviewSaved:
    """Event: a background review wrote memory or skills. `summary()` is the one line `main` shows
    (`💾 Self-improvement review: a · b`; the CLI indents it two spaces)."""

    phrases: tuple[Phrase, ...]

    def lines(self, lookup: Lookup = english) -> tuple[str, ...]:
        return tuple(dict.fromkeys(phrase.render(lookup) for phrase in self.phrases))

    def summary(self, lookup: Lookup = english) -> str:
        return _say("summary_callback", summary=" · ".join(self.lines(lookup))).render(lookup)


def mode(config_value: object) -> str:
    """`display.memory_notifications`: off, on (default) or verbose; a YAML bool means on or off."""
    if isinstance(config_value, bool):
        return "on" if config_value else "off"
    return str(config_value).lower() if config_value else "on"


def summarize(rows: Sequence[Mapping[str, Any]], inherited: Iterable[Mapping[str, Any]],
              notify: str) -> tuple[Phrase, ...]:
    """The lines for the fork's *rows* (its messages after the review prompt); a result whose call id
    is in the *inherited* snapshot is old news. A malformed row ends the scan with what it found."""
    if notify == "off":
        return ()
    seen = {row.get("tool_call_id") for row in inherited if row.get("role") == "tool"}
    ids, details = _calls(rows)
    found: list[Phrase] = []
    try:
        for row in rows:
            call_id = row.get("tool_call_id")
            if row.get("role") != "tool" or call_id in seen or (ids and call_id not in details):
                continue
            try:
                data = json.loads(str(row.get("content") or "{}"))
            except ValueError:
                continue
            if isinstance(data, dict) and data.get("success"):
                found += _lines(data, details.get(call_id, {}), notify == "verbose")
    except (AttributeError, TypeError):
        pass
    return tuple(found)


def _calls(rows: Sequence[Mapping[str, Any]]) -> tuple[set[str], dict[str, dict[str, Any]]]:
    """Every call id the fork made, and the arguments of its notify-tool calls (a result only says
    "Entry added"; the call carries the action, the target and the text)."""
    ids: set[str] = set()
    details: dict[str, dict[str, Any]] = {}
    for row in rows:
        for call in row.get("tool_calls") or () if row.get("role") == "assistant" else ():
            function, call_id = call.get("function") or {}, call.get("id")
            if call_id:
                ids.add(call_id)
            if function.get("name") not in _NOTIFY or not call_id:
                continue
            try:
                args = json.loads(function.get("arguments") or "{}")
            except (ValueError, TypeError):
                args = {}
            args = args if isinstance(args, dict) else {}
            details[call_id] = {"tool": function["name"], "operations": args.get("operations") or [],
                                **{key: args.get(key, default) for key, default in _DETAIL}}
    return ids, details


def _lines(data: Mapping[str, Any], detail: Mapping[str, Any], verbose: bool) -> list[Phrase]:
    if data.get("staged"):
        # a consolidation the review may not apply unattended waits for the user; say so
        return [Phrase(text=str(data["message"]))] if data.get("proposal_staged") and data.get("message") else []
    message = str(data.get("message") or "")
    target = str(data.get("target") or detail.get("target") or "")
    skill = detail.get("tool") == "skill_manage"
    if skill and "results" in data:
        return _skill_results(data)
    lower = message.lower()
    if not verbose and ("created" in lower or "updated" in lower
                        or (skill and any(word in lower for word in ("patched", "deleted", "written")))):
        return [Phrase(text=message)]
    if not skill and not target:
        return []
    label_key = "skill" if skill else {"memory": "memory", "user": "user"}.get(target)
    label = _say(f"label.{label_key}") if label_key else Phrase(text=target)
    if verbose:
        return [_verbose_skill(data, detail, message)] if skill else _verbose_memory(label, detail)
    hit = any(word in lower for word in ("added", "replaced", "removed", "applied")) or (target and "add" in lower)
    return [_say("label_updated", label=label)] if hit else []


def _skill_results(data: Mapping[str, Any]) -> list[Phrase]:
    """A batch says what it applied per operation; the request alone proves nothing."""
    results = data.get("results")
    if not data.get("operations_applied") or not isinstance(results, list):
        return []
    lines = []
    for result in results:
        if not isinstance(result, dict) or result.get("success") is not True:
            continue
        action = result.get("action")
        verb = _VERBS.get(action) if isinstance(action, str) else None
        if verb and result.get("name"):
            path = f" ({result['file_path']})" if result.get("file_path") else ""
            lines.append(_say("skill_result", name=str(result["name"]), verb=_say(f"skill_verb.{verb}"), path=path))
    return lines


def _preview(text: str, limit: int) -> str:
    return text[:limit] + ("…" if len(text) > limit else "")


def _memory_op(label: Phrase, action: str, fields: Mapping[str, Any]) -> Phrase | None:
    glyph, field, limit = _MEMORY_OPS.get(action) or ("", "", 0)
    text = str(fields.get(field) or "") if glyph else ""
    return _say("memory_op_line", label=label, glyph=glyph, preview=_preview(text, limit)) if text else None


def _verbose_memory(label: Phrase, detail: Mapping[str, Any]) -> list[Phrase]:
    ops = detail.get("operations")
    if isinstance(ops, list) and ops:
        lines = [_memory_op(label, str(op.get("action", "")), op) for op in ops if isinstance(op, dict)]
        return [line for line in lines if line]
    return [_memory_op(label, str(detail.get("action", "")), detail) or _say("label_updated", label=label)]


def _verbose_skill(data: Mapping[str, Any], detail: Mapping[str, Any], message: str) -> Phrase:
    action, name = str(detail.get("action", "")), str(detail.get("name", ""))
    raw = data.get("_change")
    change: Mapping[str, Any] = raw if isinstance(raw, dict) else {}
    old = str(change.get("old", "") or detail.get("old_string", ""))
    new = str(change.get("new", "") or detail.get("new_string", ""))
    if action == "patch" and (old or new):
        return _say("skill_patched_verbose", name=name, old=_preview(old, 80).replace("\n", " "),
                    new=_preview(new, 80).replace("\n", " "))
    verb = {"create": "created", "edit": "rewritten"}.get(action)
    if verb and change.get("description"):
        return _say("skill_changed_verbose", name=name, verb=_say(f"skill_verb.{verb}"),
                    description=str(change["description"]))
    return _say("skill_message_verbose", message=message) if message else _say("skill_action", action=action)
