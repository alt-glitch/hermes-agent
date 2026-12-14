"""What the Camofox tools check and shape before anything reaches the page or the model.

- Navigation: `plugin.check_url`, Hermes' browser floors (a URL carrying a secret, cloud metadata, the user's
  `security.website_blocklist`). Camofox counts as a local browser, so private and LAN addresses stay reachable;
  a redirect or an in-page navigation is not re-checked (as before).
- `browser.restrict_evaluate` / `browser.allow_unsafe_evaluate`: the opt-in denylist of sensitive JavaScript
  primitives for `browser_console(expression=...)`.
- A snapshot over `browser.snapshot_threshold` is cut at a line; the whole tree (secrets masked) is kept under
  Hermes' `cache/web` and the cut says how to page through it with `read_file`.
- Every result passes `ToolCall.redact` (secrets, and what browser_vault filled in this conversation), value by
  value, so a page that echoes a typed password or a filled card never shows it to the model.
"""

import hashlib
import logging
import os
import re
from collections.abc import Callable
from typing import Any

from hermes_plugin import Plugin

logger = logging.getLogger(__name__)

MIN_SNAPSHOT_THRESHOLD = 1000
MAX_STORED_SNAPSHOT_CHARS = 2_000_000
_WALK_MAX_DEPTH = 320
_DEPTH_MARKER = "[redacted: nesting limit]"


def walk(value: Any, mask: Callable[[str], str], depth: int = 0) -> Any:
    """*mask* over every string of nested browser data (keys too); a page-controlled tree deeper than the limit is
    replaced, never returned unmasked."""
    if depth >= _WALK_MAX_DEPTH:
        return _DEPTH_MARKER
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, list | tuple):
        return type(value)(walk(item, mask, depth + 1) for item in value)
    if isinstance(value, dict):
        return {walk(k, mask, depth + 1): walk(v, mask, depth + 1) for k, v in value.items()}
    return value


def mask_typed(value: Any, typed: str, plugin: Plugin) -> Any:
    """Every occurrence of a secret-looking typed value replaced by its masked form (servers echo the attempted
    input in errors and metadata)."""
    masked = plugin.redact(typed) if typed else typed
    if masked == typed:
        return value
    if isinstance(value, str):
        return value.replace(typed, masked)
    if isinstance(value, dict):
        return {key: mask_typed(item, typed, plugin) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return type(value)(mask_typed(item, typed, plugin) for item in value)
    return value


# ---- browser_console(expression=...) denylist (opt-in) ----

_RISKY: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bdocument\s*\.\s*cookie\b", re.IGNORECASE), "document.cookie"),
    (re.compile(r"\b(?:localStorage|sessionStorage)\b", re.IGNORECASE), "web storage"),
    (re.compile(r"\bindexedDB\b", re.IGNORECASE), "IndexedDB"),
    (re.compile(r"\bcaches\s*\.\s*(?:open|match|keys)\b", re.IGNORECASE), "Cache Storage"),
    (re.compile(r"\bnavigator\s*\.\s*(?:clipboard|credentials|serviceWorker)\b", re.IGNORECASE),
     "navigator sensitive API"),
    (re.compile(r"\b(?:fetch|XMLHttpRequest|WebSocket|EventSource)\s*\(", re.IGNORECASE), "network request"),
    (re.compile(r"\bnavigator\s*\.\s*sendBeacon\s*\(", re.IGNORECASE), "network beacon"),
    (re.compile(r"\bdocument\s*\.\s*forms\b.*\bvalue\b", re.IGNORECASE | re.DOTALL), "form value extraction"),
    (re.compile(r"\bquerySelector(?:All)?\s*\([^)]*(?:input|textarea|password)[^)]*\).*\bvalue\b",
                re.IGNORECASE | re.DOTALL), "form value extraction"),
)
_STRING_LITERAL = re.compile(r"""'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`""", re.DOTALL)
_TEMPLATE_HOLE = re.compile(r"\$\{[^}]*\}")
_SENSITIVE_TOKENS: tuple[tuple[str, str], ...] = (
    ("cookie", "document.cookie"),
    ("localStorage", "web storage"), ("sessionStorage", "web storage"),
    ("indexedDB", "IndexedDB"), ("caches", "Cache Storage"),
    ("clipboard", "navigator sensitive API"), ("credentials", "navigator sensitive API"),
    ("serviceWorker", "navigator sensitive API"),
    ("fetch", "network request"), ("XMLHttpRequest", "network request"),
    ("WebSocket", "network request"), ("EventSource", "network request"),
    ("sendBeacon", "network beacon"),
)


def _decode_literal(literal: str) -> str:
    """A JS string literal's text, escapes decoded where they can be (`"co\\x6fkie"` reads `cookie`)."""
    if len(literal) < 2:
        return literal
    try:
        return bytes(literal[1:-1], "utf-8").decode("unicode_escape")
    except Exception:
        return literal[1:-1]


def risky(expression: str) -> str | None:
    """Why an expression is risky (a direct spelling, or a token inside its decoded string literals, which catches
    `document["coo" + "kie"]`), else None. Template holes are dropped so `coo${x}kie` reads `cookie`: a false
    positive beats a bypass."""
    if not expression:
        return None
    hit = next((reason for pattern, reason in _RISKY if pattern.search(expression)), None)
    if hit:
        return hit
    literals = "".join(_TEMPLATE_HOLE.sub("", _decode_literal(m.group(0)))
                       for m in _STRING_LITERAL.finditer(expression)).lower()
    return next((reason for token, reason in _SENSITIVE_TOKENS
                 if re.search(rf"\b{re.escape(token)}\b", expression, re.IGNORECASE) or token.lower() in literals),
                None)


def eval_refusal(expression: str, plugin: Plugin) -> str | None:
    """The refusal when `browser.restrict_evaluate` is on (and `allow_unsafe_evaluate` off) and the expression
    reaches a sensitive primitive, else None."""
    if not plugin.settings["restrict_evaluate"] or plugin.settings["allow_unsafe_evaluate"]:
        return None
    reason = risky(expression)
    if not reason:
        return None
    return ("Blocked: browser_console(expression=...) tried to use sensitive browser "
            f"JavaScript primitive ({reason}) while browser.restrict_evaluate is "
            "enabled. Use browser_snapshot/browser_get_images/browser_console "
            "without expression for normal inspection, or set "
            "browser.restrict_evaluate: false in config.yaml to allow programmatic evaluation.")


# ---- snapshots ----

def threshold(plugin: Plugin) -> int:
    """`browser.snapshot_threshold`, at least `MIN_SNAPSHOT_THRESHOLD`."""
    return max(int(plugin.settings["snapshot_threshold"]), MIN_SNAPSHOT_THRESHOLD)


def _write(path: str, content: str) -> None:
    """Replace *path* with *content* without following a link someone planted there."""
    try:
        if os.path.islink(path) or os.path.exists(path):
            os.unlink(path)
    except FileNotFoundError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)


def _store(text: str, plugin: Plugin) -> str | None:
    """The whole snapshot, secrets masked, under `cache/web` (named by its content), or None when it cannot be
    written."""
    try:
        content = plugin.redact(text)
        if len(content) > MAX_STORED_SNAPSHOT_CHARS:
            note = f"\n\n[... stored copy truncated at {MAX_STORED_SNAPSHOT_CHARS:,} chars of {len(content):,} ...]"
            content = content[:MAX_STORED_SNAPSHOT_CHARS] + note
        folder = plugin.cache_dir("web")
        if folder.is_symlink():
            raise OSError(f"refusing to write through a symlinked {folder}")
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:10]
        path = str(folder / f"browser-snapshot-{digest}.txt")
        _write(path, content)
        return path
    except Exception as exc:
        logger.debug("Failed to store full browser snapshot: %s", exc)
        return None


def cut(text: str, max_chars: int, plugin: Plugin) -> str:
    """*text* cut at a line to *max_chars*; the note names the stored whole tree so refs past the cut are kept."""
    if len(text) <= max_chars:
        return text
    stored = _store(text, plugin)
    lines = text.split("\n")
    kept: list[str] = []
    chars = 0
    reserve = min(110 + len(stored or ""), max_chars // 2)
    for line in lines:
        if chars + len(line) + 1 > max_chars - reserve:
            break
        kept.append(line)
        chars += len(line) + 1
    remaining = len(lines) - len(kept)
    if remaining > 0:
        if stored:
            kept.append(f'\n[... {remaining} more lines truncated — full snapshot: '
                        f'read_file path="{stored}" offset={len(kept) + 1} limit=200]')
        else:
            kept.append(f"\n[... {remaining} more lines truncated, use browser_snapshot for full content]")
    return "\n".join(kept)
