"""A tool as data.

A ``ToolSpec`` holds everything the model-facing side needs (name, toolset, schema) and refers to
the code by ``"module:function"`` strings, so building a ``tools[]`` array imports no handler
module. Built-in specs live in ``tools/specs/<family>.py``; plugins and MCP servers register
specs at runtime with callables instead of strings. A ref is imported the first time it is used.
"""

from __future__ import annotations

import functools
import importlib
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

Ref = str | Callable[..., Any]


def words(text: str) -> frozenset[str]:
    """A set of names written as one space-separated string."""
    return frozenset(text.split())


def _import(ref: str) -> Callable[..., Any]:
    module, _, attr = ref.partition(":")
    obj: Any = importlib.import_module(module)
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj


class HandlerRef(str):
    """A ``"module:function"`` handler that is also callable: the first call imports the module."""

    def target(self) -> Callable[..., Any]:
        found = self.__dict__.get("_target")
        if found is None:
            found = self.__dict__["_target"] = _import(self)
        return found

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.target()(*args, **kwargs)


def resolve(ref: Ref) -> Callable[..., Any]:
    """The callable *ref* names, importing its module on first use."""
    if isinstance(ref, HandlerRef):
        return ref.target()
    if isinstance(ref, str):
        return _import(ref)
    return ref


def ref_module(ref: Ref) -> str:
    """The module that defines *ref* (where its code lives, for ownership checks)."""
    if isinstance(ref, str):
        return ref.partition(":")[0]
    return _callable_module(ref)


def _callable_module(fn: Any) -> str:
    """Defining module of a callable, looking through partials, bound methods and wrappers. A lambda
    or nested function reports the module it was written in, so ownership cannot be laundered."""
    seen: set[int] = set()
    while id(fn) not in seen:
        seen.add(id(fn))
        if isinstance(fn, functools.partial):
            fn = fn.func
        elif (inner := getattr(fn, "__func__", None)) is not None:
            fn = inner
        elif isinstance(globals_ := getattr(fn, "__globals__", None), dict) and globals_.get("__name__"):
            return str(globals_["__name__"])
        elif (inner := getattr(fn, "__wrapped__", None)) is not None:
            fn = inner
        else:
            break
    return str(getattr(fn, "__module__", "") or getattr(type(fn), "__module__", "") or "")


def merge_overrides(ref: Ref) -> Callable[[dict, RenderCtx], dict]:
    """A render that merges a zero-argument function's dict onto the schema: text and limits that
    follow config. One that raises or returns no dict leaves the static schema."""
    def render(fn: dict, _ctx: RenderCtx) -> dict:
        try:
            extra = resolve(ref)()
        except Exception:
            logging.getLogger(__name__).warning("schema overrides %s raised; serving the static schema", ref,
                                                exc_info=True)
            return fn
        return {**fn, **extra} if isinstance(extra, dict) else fn
    return render


@dataclass(frozen=True, slots=True)
class RenderCtx:
    """What a per-session schema render may depend on: the tools that passed availability."""

    available: frozenset[str]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One tool. ``schema`` is ``{"name", "description", "parameters"}`` in wire key order.

    ``available`` answers "can this tool run here" from env, config and the platform, with no
    network or subprocess work; None means always. ``render(schema, ctx)`` returns the schema a
    session is served (descriptions that name sibling tools, config-driven limits) or None to drop
    the tool from that session.
    """

    name: str
    toolset: str
    schema: Mapping[str, Any]
    handler: Ref
    available: Ref | None = None
    render: Ref | None = None
    is_async: bool = False
    requires_env: tuple[str, ...] = ()
    emoji: str = ""
    max_result_chars: int | float | None = None
    deadline_floor: Ref | None = None
    compat_args: frozenset[str] = frozenset()
    self_checked_args: frozenset[str] = frozenset()
    default_platforms: frozenset[str] = frozenset()
    execution_timeout: float | None = None
    summary: str | None = None  # registry listing text when it differs from the schema description

    def __post_init__(self) -> None:
        if isinstance(self.handler, str) and not isinstance(self.handler, HandlerRef):
            object.__setattr__(self, "handler", HandlerRef(self.handler))

    def definition(self, ctx: RenderCtx | None = None) -> dict[str, Any] | None:
        """The OpenAI-format tool definition this spec serves, or None when the render drops it."""
        fn: dict[str, Any] = {**self.schema, "name": self.name}
        if self.render is not None:
            rendered = resolve(self.render)(fn, ctx or RenderCtx(frozenset()))
            if rendered is None:
                return None
            fn = rendered
        return {"type": "function", "function": fn}

    def is_available(self) -> bool:
        return self.available is None or bool(resolve(self.available)())

    # Names the call path and other subsystems read off a registry entry.
    @property
    def description(self) -> str:
        return self.summary if self.summary is not None else str(self.schema.get("description", ""))

    @property
    def check_fn(self) -> Callable[[], bool] | None:
        return None if self.available is None else resolve(self.available)

    @property
    def max_result_size_chars(self) -> int | float | None:
        return self.max_result_chars

    @property
    def dynamic_schema_overrides(self) -> Callable[[], dict[str, Any]] | None:
        """The served schema as an override dict (argument checks accept what the model was shown)."""
        if self.render is None:
            return None
        return lambda: (self.definition() or {"function": {}})["function"]


def spec_from_schema(name: str, toolset: str, schema: Mapping[str, Any], handler: Ref, **fields: Any) -> ToolSpec:
    """A spec for a runtime registration (plugin, MCP), validating the schema shape at the door: a
    non-dict ``parameters`` would serialize into every request and fail the whole turn later."""
    if not isinstance(schema, Mapping):
        raise ValueError(f"Tool {name!r}: schema must be a dict, got {type(schema).__name__}")
    params = schema.get("parameters")
    if params is not None and not isinstance(params, Mapping):
        raise ValueError(
            f"Tool {name!r}: schema['parameters'] must be an object (JSON Schema dict), got {type(params).__name__}")
    return ToolSpec(name=name, toolset=toolset, schema=schema, handler=handler, **fields)
