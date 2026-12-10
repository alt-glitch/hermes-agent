"""Load ``model_error_corpus.json`` and rebuild each case as the exception a provider SDK raised.

A case stores what the classifier can observe, not how a test faked it: the exception's class name
and builtin base, its ``str()``, the HTTP status it carries, its ``body`` attribute, the response's
JSON body and headers, and the call's keyword arguments. ``build_error`` rebuilds an exception with
exactly those observables, so the same case drives the old and the new classifier.
"""

from __future__ import annotations

import builtins
import json
import re
from pathlib import Path
from typing import Any

CORPUS_PATH = Path(__file__).with_name("model_error_corpus.json")

# Classes the classifier recognises by identity rather than by name: rebuilt as real subclasses.
_HERMES_BASES = ("MoAPresetNotFoundError", "InvalidProviderResponseError")


class _Response:
    """The parts of an ``httpx.Response`` the classifier reads: headers and ``json()``."""

    def __init__(self, headers: dict[str, str] | None, body: Any) -> None:
        self.headers = headers or {}
        self._body = body

    def json(self) -> Any:
        if self._body is None:
            raise ValueError("response has no JSON body")
        return self._body


_FILLER = re.compile(r"<<A\*(\d+)>>")


def _expand(value: Any) -> Any:
    """Restore base64 filler runs, stored as ``<<A*N>>`` to keep the file small."""
    if isinstance(value, str):
        return _FILLER.sub(lambda m: "A" * int(m.group(1)), value)
    if isinstance(value, list):
        return [_expand(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    return value


def load_cases(path: Path = CORPUS_PATH) -> list[dict[str, Any]]:
    return [dict(case, error=_expand(case["error"])) for case in json.loads(path.read_text(encoding="utf-8"))["cases"]]


def _base_class(names: list[str]) -> type[BaseException]:
    for name in names:
        if name in _HERMES_BASES:
            import agent.errors

            return getattr(agent.errors, name)
        builtin = getattr(builtins, name, None)
        if isinstance(builtin, type) and issubclass(builtin, Exception):
            return builtin
    return Exception


def build_error(case: dict[str, Any]) -> BaseException:
    spec = case["error"]
    cls = type(spec["type"], (_base_class(spec.get("bases", [])),), {})
    error = cls(spec.get("message", ""))
    if spec.get("status") is not None:
        error.status_code = spec["status"]
    if "body" in spec:
        error.body = spec["body"]
    if spec.get("headers") or "response_body" in spec:
        error.response = _Response(spec.get("headers"), spec.get("response_body"))
    if "details" in spec:
        error.details = spec["details"]
    if "code" in spec:
        error.code = spec["code"]
    return error


def call_kwargs(case: dict[str, Any]) -> dict[str, Any]:
    call = {"provider": "", "model": "", "approx_tokens": 0, "context_length": 200000, "num_messages": 0,
            "base_url": "", "api_key": None}
    call.update(case.get("call", {}))
    return call
