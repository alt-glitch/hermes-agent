"""The macOS login Keychain, where Claude Code keeps its login (`Claude Code-credentials`), read and updated
through Apple's `security` program as `main` does (`agent/anthropic_credentials.py`).

Not checkable on Linux: the tests drive a stand-in `security` program on PATH that answers as Apple's does.
On a Mac a person can check it with `security find-generic-password -s "Claude Code-credentials" -g`
(attributes on stdout, `password: ...` on stderr) before and after `hermes auth status anthropic`.

`find` is one `find-generic-password -g` call; an item that exists but cannot be read or parsed raises
`Unreadable`, never "no item", so a refresh never takes a broken read for absence. `update` writes the
whole payload with `add-generic-password -U` through `security -i` on stdin, the secret hex-encoded
(`-X`): on argv it would be visible to every process, and `-w` prompts on the terminal.
"""
from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

CLAUDE_CODE = "Claude Code-credentials"
NOT_FOUND = 44                 # errSecItemNotFound, as `security` exits
_ATTR = r'(?:0x(?P<hex>[0-9A-Fa-f]+)\b.*|"(?P<text>.*)")'

Run = Callable[..., subprocess.CompletedProcess[str]]


class Unreadable(OSError):
    """The item exists (or may) but could not be read, parsed or written."""


@dataclass(frozen=True, slots=True)
class Item:
    account: str
    payload: Mapping[str, Any] = field(repr=False)


def _decode(match: re.Match[str] | None) -> str:
    """`security` prints plain ASCII as `"text"` (unescaped: run to the last quote) and anything else as `0x<hex>`."""
    if match is None:
        return ""
    if match.group("hex"):
        try:
            return bytes.fromhex(match.group("hex")).decode("utf-8")
        except ValueError:
            return ""
    return match.group("text") or ""


@dataclass(frozen=True, slots=True)
class Keychain:
    program: str = "security"
    run: Run = subprocess.run

    def find(self, service: str = CLAUDE_CODE) -> Item | None:
        try:
            done = self.run([self.program, "find-generic-password", "-s", service, "-g"], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=5, stdin=subprocess.DEVNULL,
                            check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Unreadable(f"security find-generic-password failed: {error}") from error
        if done.returncode == NOT_FOUND:
            return None
        if done.returncode != 0:
            raise Unreadable(f"security find-generic-password exited {done.returncode}")
        account = _decode(re.search(r'^\s*"acct"<blob>=' + _ATTR + r"\s*$", done.stdout, re.MULTILINE))
        raw = _decode(re.search(r"^password: " + _ATTR + r"\s*$", done.stderr, re.MULTILINE))
        try:
            payload = json.loads(raw) if account and raw else None
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise Unreadable("the Keychain item's account or JSON payload could not be parsed")
        return Item(account, payload)

    def update(self, item: Item, payload: Mapping[str, Any], service: str = CLAUDE_CODE) -> None:
        line = command_line(item.account, payload, service)
        if len(line.rstrip("\n").encode("utf-8")) > 4096:
            raise Unreadable("the Keychain item is too large for one `security -i` line")
        try:
            done = self.run([self.program, "-i"], input=line, capture_output=True, text=True, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Unreadable(f"security -i failed: {error}") from error
        if done.returncode != 0:
            raise Unreadable(f"security -i exited {done.returncode}")


def command_line(account: str, payload: Mapping[str, Any], service: str = CLAUDE_CODE) -> str:
    """The `security -i` line that replaces the item's secret with *payload* (`add-generic-password -U`)."""
    def quoted(value: str) -> str:
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    encoded = json.dumps(dict(payload), separators=(",", ":"), ensure_ascii=True).encode("utf-8").hex()
    return f"add-generic-password -U -a {quoted(account)} -s {quoted(service)} -X {encoded}\n"
