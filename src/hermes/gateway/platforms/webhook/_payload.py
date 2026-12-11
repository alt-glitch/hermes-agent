"""What a webhook route does with a payload before it becomes a prompt: its declarative filters, its
script, and its templates.

Filters (`filters`: one spec or a list, all must match) read dotted fields: `payload.x` reads a
top-level `payload` object when there is one (else the body), `event`/`event_type` the event,
`headers.<Name>` a request header; list items by index. Operators, first present wins: `exists`,
`equals`, `not_equals`, `contains` (strings, lists, dict keys), `in`, `in_file` (a JSON list, a JSON
object's keys, or lines), `regex`; `missing: true`; groups `all`, `any`, `not`.

A script lives under `<home>/scripts/` (`.sh`/`.bash` run with bash, others with this Python), gets
the payload as JSON on stdin and a scrubbed environment; a JSON object on stdout replaces the payload,
other text is added as `script_output`; empty output, `[SILENT]`, a `__hermes_ignore__`/`[SILENT]`
flag, a timeout or a nonzero exit ignore the event.

Templates: `{a.b}` is the payload's field (objects and lists as indented JSON, cut at 2,000
characters; a missing field stays `{a.b}`), `{__raw__}` the whole payload as JSON cut at 4,000,
`{event_type}` the event; no template at all dumps the payload in a fenced JSON block.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

log = logging.getLogger("hermes.gateway.platforms.webhook")

_MISSING: Any = object()
_KEY = re.compile(r"\{([a-zA-Z0-9_.]+)\}")
_CHILD_ENV = frozenset({"PATH", "HOME", "LANG", "LC_ALL", "TZ", "TMPDIR", "SYSTEMROOT", "USER"})


def render(template: str, payload: Mapping[str, Any], event_type: str, route: str) -> str:
    if not template:
        dumped = json.dumps(payload, indent=2)[:4000]
        return f"Webhook event '{event_type}' on route '{route}':\n\n```json\n{dumped}\n```"

    def field(match: re.Match[str]) -> str:
        key = match.group(1)
        if key == "__raw__":
            return json.dumps(payload, indent=2)[:4000]
        if key == "event_type":
            return event_type
        value: Any = payload
        for part in key.split("."):
            if not isinstance(value, dict):
                return f"{{{key}}}"
            value = value.get(part, f"{{{key}}}")
        return json.dumps(value, indent=2)[:2000] if isinstance(value, dict | list) else str(value)

    return _KEY.sub(field, template)


def render_extra(extra: Mapping[str, Any], payload: Mapping[str, Any]) -> dict[str, Any]:
    return {key: render(value, payload, "", "") if isinstance(value, str) else value for key, value in extra.items()}


def _text(value: object) -> str:
    if value is _MISSING:
        return ""
    return json.dumps(value, sort_keys=True) if isinstance(value, dict | list) else str(value)


def _profile_path(raw: Any, home: Path) -> Path | None:
    """A user path, `~/.hermes/...` meaning this profile's home, relative paths under it."""
    if not isinstance(raw, str) or not (text := os.path.expandvars(raw.strip())):
        return None
    if text == "~/.hermes" or text.startswith("~/.hermes/"):
        return home / text[len("~/.hermes/"):]
    path = Path(text).expanduser()
    return path if path.is_absolute() else home / path


def _file_values(raw: Any, home: Path) -> list[Any]:
    path = _profile_path(raw, home)
    if path is None:
        return []
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as error:
        log.warning("[webhook] filter in_file read failed for %s: %s", path, error)
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return [line.strip() for line in text.splitlines() if line.strip()]
    return data if isinstance(data, list) else list(data) if isinstance(data, dict) else [data]


class Filters:
    def __init__(self, home: Path) -> None:
        self.home = home

    def match(self, filters: Any, payload: Mapping[str, Any], event_type: str, headers: Mapping[str, str]) -> bool:
        if not filters:
            return True
        if isinstance(filters, Mapping):
            return self._spec(filters, payload, event_type, headers)
        if not isinstance(filters, list):
            log.warning("[webhook] filters must be a list or object")
            return False
        return all(self._spec(spec, payload, event_type, headers) for spec in filters)

    def _field(self, name: Any, payload: Mapping[str, Any], event_type: str, headers: Mapping[str, str]) -> Any:
        if not isinstance(name, str) or not (parts := [p for p in name.strip().split(".") if p]):
            return _MISSING
        context: dict[str, Any] = {"payload": payload.get("payload", payload), "event": event_type,
                                   "event_type": event_type, "headers": {k.lower(): v for k, v in headers.items()}}
        if parts[0] == "headers":   # header names are case-insensitive
            parts = parts[:1] + [p.lower() for p in parts[1:]]
        value: Any = context[parts.pop(0)] if parts[0] in context else payload
        for part in parts:
            if isinstance(value, Mapping):
                value = value.get(part, _MISSING)
            elif isinstance(value, list) and part.isdigit():
                value = value[int(part)] if int(part) < len(value) else _MISSING
            else:
                return _MISSING
            if value is _MISSING:
                return _MISSING
        return value

    def _spec(self, spec: Any, payload: Mapping[str, Any], event_type: str, headers: Mapping[str, str]) -> bool:
        if not isinstance(spec, Mapping):
            log.warning("[webhook] Ignoring invalid filter spec: %r", spec)
            return False
        for key, combine in (("all", all), ("any", any)):
            if key in spec:
                items = spec.get(key)
                return isinstance(items, list) and combine(self._spec(i, payload, event_type, headers) for i in items)
        if "not" in spec:
            return not self._spec(spec.get("not"), payload, event_type, headers)
        value = self._field(spec.get("field"), payload, event_type, headers)
        if "exists" not in spec and spec.get("missing") is True:
            return value is _MISSING
        return self._operator(spec, value)

    def _operator(self, spec: Mapping[str, Any], value: Any) -> bool:
        if "exists" in spec:
            return (value is not _MISSING) is bool(spec["exists"])
        if "equals" in spec:
            return value is not _MISSING and value == spec["equals"]
        if "not_equals" in spec:
            return value is _MISSING or value != spec["not_equals"]
        if "contains" in spec:
            needle = spec["contains"]
            if value is _MISSING:
                return False
            return needle in value if isinstance(value, list | tuple | set | dict) else str(needle) in _text(value)
        if "in" in spec:
            return isinstance(spec["in"], list) and value in spec["in"]
        if "in_file" in spec:
            return value in _file_values(spec["in_file"], self.home)
        if "regex" in spec:
            if value is _MISSING:
                return False
            try:
                return re.search(str(spec["regex"]), _text(value)) is not None
            except re.error as error:
                log.warning("[webhook] Invalid webhook filter regex: %s", error)
                return False
        log.warning("[webhook] Filter spec has no supported operator: %r", dict(spec))
        return False


def child_env(secrets: Mapping[str, str], home: Path) -> dict[str, str]:
    """A script's environment: the profile's locale, path and home, none of its secrets."""
    return {k: v for k, v in secrets.items() if k in _CHILD_ENV} | {"HERMES_HOME": str(home)}


def run_script(script: str, payload: Mapping[str, Any], home: Path, timeout: float, env: Mapping[str, str],
               redact: Callable[[str], str] | None = None) -> dict[str, Any] | None:
    """The payload the route's script leaves (None: ignore the event). Blocking: call in a thread."""
    path, error = _script_path(script, home)
    if path is None:
        log.warning("[webhook] script ignored webhook: %s", error)
        return None
    shell = path.suffix.lower() in {".sh", ".bash"}
    interpreter = shutil.which("bash", path=env.get("PATH")) if shell else sys.executable
    if not interpreter:
        log.warning("[webhook] script ignored webhook: bash not found")
        return None
    try:
        done = subprocess.run([interpreter, str(path)], input=json.dumps(payload), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout, cwd=str(path.parent), env=dict(env),
                              check=False)
    except subprocess.TimeoutExpired:
        log.warning("[webhook] script timed out: %s", path)
        return None
    except OSError as failure:
        log.warning("[webhook] script execution failed: %s", failure)
        return None
    out, err = (done.stdout or "").strip(), (done.stderr or "").strip()
    if redact is not None:
        out, err = redact(out), redact(err)
    if done.returncode != 0:
        log.log(logging.WARNING if not out and not err else logging.INFO,
                "[webhook] script ignored webhook path=%s code=%s stderr=%s", path.name, done.returncode, err[:200])
    if done.returncode != 0 or not out or out == "[SILENT]":
        return None
    try:
        result = json.loads(out)
    except ValueError:
        result = {**payload, "script_output": out}
    if not isinstance(result, dict):
        log.warning("[webhook] script stdout must be a JSON object or text")
        return None
    return None if result.get("[SILENT]") is True or result.get("__hermes_ignore__") is True else result


def _script_path(raw: str, home: Path) -> tuple[Path | None, str]:
    root = (home / "scripts").resolve()
    text = os.path.expandvars(raw.strip())
    if not text:
        return None, "script path is empty"
    if text == "~/.hermes" or text.startswith("~/.hermes/"):
        mapped = _profile_path(text, home)
        candidate = mapped.resolve() if mapped is not None else root
    else:
        given = Path(text).expanduser()
        candidate = given.resolve() if given.is_absolute() else (root / given).resolve()
    if not candidate.is_relative_to(root):
        return None, f"script path resolves outside {root}"
    if not candidate.exists():
        return None, f"script not found: {candidate}"
    return (candidate, "") if candidate.is_file() else (None, f"script path is not a file: {candidate}")
