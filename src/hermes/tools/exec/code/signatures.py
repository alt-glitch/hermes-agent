"""What a code-mode program sees of a tool: a Python function generated from the tool's JSON Schema.

`stub(name, schema)` reads the registered schema once: required parameters come first and have no default,
optional ones default to the schema's `default` (else None, which the host drops so the tool's own default
applies), JSON types become annotations (`enum` -> `Literal[...]`, `array` -> `list[...]`, a type list or
`anyOf` -> a union). The model reads one line per tool (`line`); the full description is the function's
docstring, which a program reads with `help()`. A tool whose name or parameters are not Python identifiers, or
whose name would shadow a builtin or a helper, gets no function: `call_tool(name, **arguments)` reaches it.
"""

import builtins
import json
import keyword
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# Never callable from a program: no nested programs; the person's answers and child agents stay the model's.
EXCLUDED = frozenset({"execute_code", "clarify", "delegate_task", "tool_search", "tool_describe", "tool_call"})
HELPERS = frozenset({"json_parse", "shell_quote", "retry", "call_tool", "ToolError"})
_SUMMARY_CHARS = 160
_SHOWN_CHARS = 110                     # a longer signature is shown cut after its last whole parameter, then "..."
_SCALARS = {"string": "str", "integer": "int", "number": "float", "boolean": "bool", "object": "dict",
            "array": "list", "null": "None"}


@dataclass(frozen=True, slots=True)
class Stub:
    name: str
    signature: str                     # "path: str, offset: int = 1"
    parts: tuple[str, ...]             # one entry per parameter, as in the signature
    params: tuple[str, ...]            # the parameter names, in signature order
    summary: str                       # the description's first sentence
    doc: str                           # the whole description


def _annotation(schema: object) -> str:
    if not isinstance(schema, Mapping):
        return "object"
    if isinstance(choices := schema.get("enum"), list) and choices:
        return "Literal[" + ", ".join(json.dumps(c) for c in choices) + "]"
    union = schema.get("anyOf") or schema.get("oneOf")
    if isinstance(union, list) and union:
        return " | ".join(dict.fromkeys(_annotation(part) for part in union))
    kind = schema.get("type")
    if isinstance(kind, list):
        return " | ".join(dict.fromkeys(_SCALARS.get(k, "object") for k in kind if isinstance(k, str))) or "object"
    if kind == "array" and isinstance(schema.get("items"), Mapping):
        return f"list[{_annotation(schema['items'])}]"
    return _SCALARS.get(kind, "object") if isinstance(kind, str) else "object"


def _default(schema: object) -> str:
    value = schema.get("default") if isinstance(schema, Mapping) else None
    if isinstance(value, bool | int | float | str) or value is None:
        return repr(value)
    return "None"


def _summary(description: str) -> str:
    text = " ".join(description.split())
    for end in (". ", ".\n"):
        if (at := text.find(end)) > 0:
            text = text[:at + 1]
            break
    return text if len(text) <= _SUMMARY_CHARS else text[:_SUMMARY_CHARS - 1] + "…"


def callable_name(name: str) -> bool:
    return name.isidentifier() and not keyword.iskeyword(name) and name not in HELPERS and not hasattr(builtins, name)


def stub(name: str, schema: Mapping[str, Any]) -> Stub | None:
    """The function for tool *name*, or None when only `call_tool` can reach it."""
    if not callable_name(name):
        return None
    params = schema.get("parameters")
    properties = params.get("properties") if isinstance(params, Mapping) else None
    properties = properties if isinstance(properties, Mapping) else {}
    required = params.get("required") if isinstance(params, Mapping) else None
    required = [r for r in required or () if r in properties] if isinstance(required, list) else []
    names = [*required, *(p for p in properties if p not in required)]
    if not all(isinstance(p, str) and p.isidentifier() and not keyword.iskeyword(p) for p in names):
        return None
    parts = [f"{p}: {_annotation(properties[p])}" + ("" if p in required else f" = {_default(properties[p])}")
             for p in names]
    description = str(schema.get("description") or "")
    return Stub(name, ", ".join(parts), tuple(parts), tuple(names), _summary(description), description.strip())


def line(stub: Stub, *, returns: str | None, parallel: bool) -> str:
    """The tool's entry in execute_code's description."""
    mark = "  [parallel]" if parallel else ""
    return f"  {stub.name}({_shown(stub)}){mark}\n    {returns or stub.summary}"


def _shown(stub: Stub) -> str:
    """The signature as the description shows it: whole, or its first parameters and "..." (`help()` has the rest)."""
    if len(stub.signature) <= _SHOWN_CHARS:
        return stub.signature
    shown: list[str] = []
    for part in stub.parts:
        if shown and len(", ".join([*shown, part])) > _SHOWN_CHARS:
            return ", ".join([*shown, "..."])
        shown.append(part)
    return ", ".join(shown)


def function(stub: Stub) -> str:
    """The function's source in the generated `hermes_tools` module (which has `from __future__ import
    annotations`, so the annotations are never evaluated)."""
    arguments = "{" + ", ".join(f"{p!r}: {p}" for p in stub.params) + "}"
    body = f"    {stub.doc!r}\n    return _call({stub.name!r}, {arguments})\n"
    return f"\n\ndef {stub.name}({stub.signature}):\n{body}"
