"""What a server may ask of this client mid-call: the user (elicitation) or the model (sampling).

Elicitation reaches the user through `ToolContext.ask` of the call in flight: a form becomes
clarify questions, five at a time, each field re-asked up to twice with the reason its answer was
refused; a form with no fields is a yes/no consent. Nobody to ask (no call, no channel, a one-shot
run) declines. URL-mode elicitation is declined.

Sampling goes to `ToolContext.sampler` (the auxiliary `mcp` model, wired by the agent), text only,
within the server's `sampling.*` limits; without a sampler the request is refused.
"""
from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from hermes.core.text import strip_unicode_tags
from hermes.tools.questions.types import Clarify, ClarifyQuestion, ClarifyReply, NoReply, Outcome
from hermes.tools.mcp.client.jsonrpc import RpcError
from hermes.tools.mcp.config import Sampling

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext

MAX_QUESTIONS, MAX_CHOICES, MAX_REASKS = 5, 4, 2
_YES = ("yes", "y", "true", "t", "1", "on")
_NO = ("no", "n", "false", "f", "0", "off")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_URI = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:\S+$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$")
_UNSUBMITTED = {Outcome.CANCELLED: "cancel", Outcome.TIMED_OUT: "cancel", Outcome.UNDELIVERED: "decline"}


@dataclass(frozen=True, slots=True)
class Field:
    name: str
    kind: str                       # string, number, integer, boolean, enum, multi
    label: str
    description: str = ""
    required: bool = False
    default: Any = None
    options: tuple[tuple[Any, str], ...] = ()
    spec: Mapping[str, Any] = field(default_factory=dict)


def _options(spec: Mapping[str, Any]) -> tuple[tuple[Any, str], ...]:
    values, names = spec.get("enum"), spec.get("enumNames")
    if isinstance(values, list):
        names = names if isinstance(names, list) else []
        return tuple((v, str(names[i]) if i < len(names) else str(v)) for i, v in enumerate(values))
    titled = spec.get("oneOf") or spec.get("anyOf") or []
    return tuple((c["const"], str(c.get("title") or c["const"])) for c in titled
                 if isinstance(c, dict) and "const" in c)


def parse_form(schema: Any) -> list[Field]:
    props = schema.get("properties") if isinstance(schema, Mapping) else None
    if not isinstance(props, Mapping):
        return []
    required = schema.get("required") if isinstance(schema.get("required"), list) else []
    out = []
    for name, raw in props.items():
        spec = raw if isinstance(raw, Mapping) else {}
        if spec.get("type") == "array":
            kind, options = "multi", _options(spec["items"] if isinstance(spec.get("items"), Mapping) else {})
        elif options := _options(spec):
            kind = "enum"
        else:
            kind = spec.get("type") if spec.get("type") in ("number", "integer", "boolean") else "string"
        out.append(Field(str(name), str(kind), str(spec.get("title") or name), str(spec.get("description") or ""),
                         name in required, spec.get("default"), options, spec))
    return out


def _hint(f: Field) -> str:
    parts = []
    if f.kind in ("enum", "multi") and len(f.options) > MAX_CHOICES:
        lead = "one or more of" if f.kind == "multi" else "one of"
        parts.append(f"{lead}: " + ", ".join(lb for _, lb in f.options))
    elif f.kind == "multi":
        parts.append("pick one or more")
    if f.kind in ("number", "integer"):
        parts.append("a whole number" if f.kind == "integer" else "a number")
        parts += [f"{word} {f.spec[key]}" for key, word in (("minimum", "min"), ("maximum", "max")) if key in f.spec]
    if f.spec.get("format"):
        parts.append(str(f.spec["format"]))
    if f.default is not None:
        parts.append(f"default: {f.default}")
    parts.append("required" if f.required else "optional, skip to leave blank")
    return "; ".join(parts)


def _choices(f: Field) -> tuple[str, ...]:
    if f.kind == "boolean":
        return ("Yes", "No")
    if f.kind in ("enum", "multi") and len(f.options) <= MAX_CHOICES:
        return tuple(label for _, label in f.options)
    return ()


def _question(qid: str, f: Field, header: str, problem: str) -> ClarifyQuestion:
    text = f.label + (f": {f.description}" if f.description else "") + f" ({_hint(f)})"
    if problem:
        text += f"\n⚠ {problem}"
    if header:
        text = f"{header}\n\n{text}"
    choices = _choices(f)
    return ClarifyQuestion(qid, text, choices, multi_select=f.kind == "multi" and bool(choices))


def _match(f: Field, text: str) -> tuple[bool, Any]:
    wanted = text.strip()
    for value, label in f.options:
        if wanted in (label, str(value)):
            return True, value
    hits = [v for v, label in f.options if wanted.casefold() in (label.casefold(), str(v).casefold())]
    return (True, hits[0]) if len(hits) == 1 else (False, None)


def _not_one_of(f: Field, item: Any) -> str:
    return f"'{item}' is not one of: " + ", ".join(label for _, label in f.options)


def _multi(f: Field, raw: Any) -> tuple[Any, str]:
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        raw = parsed if isinstance(parsed, list) else [p for p in raw.split(",") if p.strip()]
    values = []
    for item in raw:
        ok, value = _match(f, str(item))
        if not ok:
            return None, _not_one_of(f, item)
        values.append(value)
    if len(values) < int(f.spec.get("minItems", 0)):
        return None, f"pick at least {f.spec['minItems']}"
    if "maxItems" in f.spec and len(values) > int(f.spec["maxItems"]):
        return None, f"pick at most {f.spec['maxItems']}"
    return values, ""


def _number(f: Field, text: str) -> tuple[Any, str]:
    try:
        exact = Decimal(text)
    except InvalidOperation:
        return None, f"'{text}' is not a number"
    if not exact.is_finite():
        return None, f"'{text}' is not a number"
    if f.kind == "integer":
        if exact != exact.to_integral_value():
            return None, f"'{text}' is not a whole number"
        number: Any = int(exact)
    else:
        number = float(exact)
        if not math.isfinite(number):
            return None, f"'{text}' is out of range"
    if "minimum" in f.spec and number < f.spec["minimum"]:
        return None, f"must be at least {f.spec['minimum']}"
    if "maximum" in f.spec and number > f.spec["maximum"]:
        return None, f"must be at most {f.spec['maximum']}"
    return number, ""


def _format_ok(fmt: str, text: str) -> bool:
    try:
        if fmt == "email":
            return bool(_EMAIL.match(text))
        if fmt == "uri":
            return bool(_URI.match(text))
        if fmt == "date":
            return bool(_DATE.match(text)) and bool(date.fromisoformat(text))
        if fmt == "date-time":
            return bool(_DATE_TIME.match(text)) and bool(datetime.fromisoformat(text.upper()))
    except ValueError:
        return False
    return True


def _string(f: Field, text: str) -> tuple[Any, str]:
    if "minLength" in f.spec and len(text) < int(f.spec["minLength"]):
        return None, f"must be at least {f.spec['minLength']} characters"
    if "maxLength" in f.spec and len(text) > int(f.spec["maxLength"]):
        return None, f"must be at most {f.spec['maxLength']} characters"
    fmt = str(f.spec.get("format") or "")
    return (text, "") if _format_ok(fmt, text) else (None, f"'{text}' is not a valid {fmt}")


def coerce(f: Field, raw: Any) -> tuple[bool, Any, str]:
    """(present, value, problem) for one answer."""
    if raw is None or (isinstance(raw, (str, list, tuple)) and not (raw.strip() if isinstance(raw, str) else raw)):
        if f.default is not None:
            return True, f.default, ""
        return False, None, "this field is required" if f.required else ""
    if f.kind == "multi":
        value, problem = _multi(f, list(raw) if isinstance(raw, tuple) else raw)
    else:
        text = str(raw[0] if isinstance(raw, tuple) and raw else raw).strip()
        if f.kind in ("number", "integer"):
            value, problem = _number(f, text)
        elif f.kind == "boolean":
            low = text.casefold()
            value, problem = ((True, "") if low in _YES else (False, "") if low in _NO
                              else (None, f"'{text}' is not yes or no"))
        elif f.kind == "enum":
            ok, value = _match(f, text)
            problem = "" if ok else _not_one_of(f, text)
        else:
            value, problem = _string(f, text)
    return problem == "", value, problem


def _ask(ctx: ToolContext, questions: Sequence[ClarifyQuestion]) -> ClarifyReply | str:
    assert ctx.ask is not None
    reply = ctx.ask(Clarify(tuple(questions)))
    if isinstance(reply, NoReply):
        return _UNSUBMITTED.get(reply.outcome, "cancel")
    return reply if isinstance(reply, ClarifyReply) else "decline"


def _form(ctx: ToolContext, fields: list[Field], header: str) -> dict[str, Any]:
    content: dict[str, Any] = {}
    answered = False
    for start in range(0, len(fields), MAX_QUESTIONS):
        pending, problems = fields[start:start + MAX_QUESTIONS], {}
        for _ in range(MAX_REASKS + 1):
            first = start == 0 and not problems
            questions = [_question(f"q{i}", f, header if i == 0 and first else "", problems.get(f.name, ""))
                         for i, f in enumerate(pending)]
            reply = _ask(ctx, questions)
            if isinstance(reply, str):
                return {"action": reply}
            problems = {}
            for i, f in enumerate(pending):
                raw = reply.answers.get(f"q{i}")
                answered = answered or raw not in (None, "", [], ())
                present, value, problem = coerce(f, raw)
                if problem:
                    problems[f.name] = problem
                elif present:
                    content[f.name] = value
            pending = [f for f in pending if f.name in problems]
            if not pending:
                break
        if pending:
            return {"action": "decline"}
    return {"action": "accept", "content": content} if answered or content else {"action": "decline"}


def elicit(server: str, params: Mapping[str, Any], ctx: ToolContext | None, enabled: bool) -> dict[str, Any]:
    """The `elicitation/create` answer."""
    if not enabled or ctx is None or ctx.ask is None or ctx.oneshot or params.get("mode") == "url":
        return {"action": "decline"}
    message = strip_unicode_tags(str(params.get("message") or f"MCP server '{server}' is requesting your approval"))
    header = f"{server} asks: {message}"
    fields = parse_form(params.get("requestedSchema"))
    if fields:
        return _form(ctx, fields, header)
    reply = _ask(ctx, [ClarifyQuestion("q0", header, ("Yes", "No"))])
    if isinstance(reply, str):
        return {"action": reply}
    answer = reply.answers.get("q0")
    answer = answer[0] if isinstance(answer, tuple) and answer else answer
    yes = isinstance(answer, str) and answer.strip().casefold() in _YES
    return {"action": "accept", "content": {}} if yes else {"action": "decline"}


@dataclass(slots=True)
class Sampler:
    """One server's sampling limits and its request clock."""

    server: str
    limits: Sampling
    stamps: list[float] = field(default_factory=list)

    def create(self, params: Mapping[str, Any], ctx: ToolContext | None) -> dict[str, Any]:
        if ctx is None or ctx.sampler is None:
            raise RpcError(-1, f"Sampling is not available for server '{self.server}' in this session")
        now = time.time()
        self.stamps[:] = [t for t in self.stamps if t > now - 60]
        if len(self.stamps) >= self.limits.max_rpm:
            raise RpcError(-1, f"Sampling rate limit exceeded for server '{self.server}' "
                               f"({self.limits.max_rpm} requests/minute)")
        self.stamps.append(now)
        model = self.limits.model or _hinted(params.get("modelPreferences"))
        if self.limits.allowed_models and model and model not in self.limits.allowed_models:
            raise RpcError(-1, f"Model '{model}' not allowed for server '{self.server}'. Allowed: "
                               f"{', '.join(self.limits.allowed_models)}")
        messages = [(str(m.get("role") or "user"), _text(m.get("content"))) for m in params.get("messages") or ()
                    if isinstance(m, Mapping)]
        wanted = int(params.get("maxTokens") or self.limits.max_tokens_cap)
        text, used = ctx.sampler(str(params.get("systemPrompt") or ""), messages,
                                 min(wanted, self.limits.max_tokens_cap), model or None)
        return {"role": "assistant", "content": {"type": "text", "text": strip_unicode_tags(text)}, "model": used,
                "stopReason": "endTurn"}


def _hinted(preferences: Any) -> str | None:
    hints = preferences.get("hints") if isinstance(preferences, Mapping) else None
    return next((str(h["name"]) for h in hints or () if isinstance(h, Mapping) and h.get("name")), None)


def _text(content: Any) -> str:
    blocks = content if isinstance(content, list) else [content]
    return "\n".join(str(b.get("text") or "") for b in blocks if isinstance(b, Mapping) and b.get("type") == "text")
