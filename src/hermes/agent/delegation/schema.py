"""A task's `output_schema`: checked once at the call, stated to the child as an output contract,
its final answer validated with one bounded correction turn (`main`'s wording and error shape)."""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from hermes.agent.delegation._texts import text

_MAX_ERRORS = 10


def coerce(raw: Any) -> tuple[Mapping[str, Any] | None, str | None]:
    """`(schema, None)`, `(None, error)`, or `(None, None)` when no schema was asked for."""
    if raw is None:
        return None, None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None, text("schema_errors", "non_json_string")
        if not isinstance(raw, dict):
            return None, text("schema_errors", "not_object")
    if not isinstance(raw, dict):
        return None, text("schema_errors", "wrong_type").format(kind=type(raw).__name__)
    from jsonschema.validators import validator_for

    try:
        validator_for(raw).check_schema(raw)
    except Exception as error:  # jsonschema raises SchemaError, and others on odd shapes
        return None, text("schema_errors", "invalid").format(error=error)
    return raw, None


def with_contract(context: str | None, schema: Mapping[str, Any]) -> str:
    block = text("contract").format(schema=json.dumps(schema, indent=2, ensure_ascii=False))
    base = (context or "").rstrip()
    return f"{base}\n\n{block}" if base else block


def retry_message(errors: list[str], schema: Mapping[str, Any]) -> str:
    """The one correction turn: the errors verbatim, then the contract again (a compaction of a long
    first turn may have summarized the original away)."""
    return with_contract(text("retry").format(errors="\n".join(f"- {e}" for e in errors)), schema)


def _candidate(answer: str) -> str:
    raw = (answer or "").strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1]
        if raw.rstrip().endswith("```"):
            raw = raw.rstrip()[:-3]
        raw = raw.strip()
        if raw.lower().startswith("json\n"):
            raw = raw.split("\n", 1)[1]
    spans = []
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = raw.find(opener), raw.rfind(closer)
        if start >= 0 and end > start:
            spans.append((start, raw[start:end + 1]))
    for _start, candidate in sorted(spans):
        try:
            json.loads(candidate)
            return candidate
        except ValueError:
            continue
    return spans[0][1] if spans else raw


def validate(answer: str, schema: Mapping[str, Any]) -> list[str]:
    """The errors, `$.path: message`, at most ten; empty when the answer satisfies the schema."""
    candidate = _candidate(answer)
    if not candidate.strip():
        return [text("schema_errors", "empty")]
    try:
        parsed = json.loads(candidate)
    except ValueError as error:
        return [text("schema_errors", "not_json").format(error=error)]
    from jsonschema.validators import validator_for

    validator = validator_for(schema)(schema)
    found = sorted(validator.iter_errors(parsed), key=lambda e: list(e.absolute_path))
    return ["$" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in e.absolute_path) + f": {e.message}"
            for e in found[:_MAX_ERRORS]]
