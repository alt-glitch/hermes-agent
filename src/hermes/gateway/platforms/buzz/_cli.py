"""The `buzz` command-line client, which writes everything Hermes sends to a Buzz relay.

It is run by argv (never a shell) with JSON on stdout and a JSON error on stderr. Its environment is
small on purpose: the relay, the identity's key and owner tag, every other `BUZZ_*` variable, and the
basics a program needs (`PATH`, `HOME`, locale, temp dir); never the profile's other secrets.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes.core.secret import Secret

log = logging.getLogger("hermes.gateway.platforms.buzz")

TIMEOUT = 30.0
_BASICS = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT", "USERPROFILE", "SSL_CERT_FILE")


@dataclass(frozen=True, slots=True)
class Ran:
    code: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.code == 0

    def json(self, default: Any = None) -> Any:
        try:
            return json.loads(self.out) if self.out.strip() else default
        except ValueError:
            return default

    def rows(self) -> list[dict[str, Any]]:
        found = self.json([]) if self.ok else []
        return [row for row in found if isinstance(row, dict)] if isinstance(found, list) else []

    @property
    def error(self) -> str:
        """The CLI's error as `<category>: <message> (exit N)`, bounded."""
        text = self.err.strip()
        try:
            data = json.loads(text) if text else None
        except ValueError:
            data = None
        if isinstance(data, dict) and isinstance(data.get("message"), str) and data["message"].strip():
            category = data.get("error") if isinstance(data.get("error"), str) and data["error"].strip() else "error"
            text = f"{category.strip()}: {data['message'].strip()} (exit {self.code})"
        text = text or f"buzz CLI failed with exit code {self.code}"
        return text if len(text) <= 900 else text[:897] + "..."


@dataclass(frozen=True, slots=True)
class Cli:
    path: str
    relay: str
    key: Secret
    auth_tag: str
    environ: Mapping[str, str] = field(repr=False)

    def env(self) -> dict[str, str]:
        env = {name: self.environ[name] for name in _BASICS if self.environ.get(name)}
        env |= {name: value for name, value in self.environ.items() if name.startswith("BUZZ_")}
        env |= {"BUZZ_RELAY_URL": self.relay, "BUZZ_PRIVATE_KEY": self.key.reveal()}
        env.pop("BUZZ_AUTH_TAG", None)
        if self.auth_tag:
            env["BUZZ_AUTH_TAG"] = self.auth_tag
        return env

    async def run(self, *args: str, stdin: str | None = None, timeout: float = TIMEOUT) -> Ran:
        try:
            proc = await asyncio.create_subprocess_exec(
                self.path, *args, env=self.env(), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL)
        except OSError as error:
            return Ran(127, "", json.dumps({"error": "spawn", "message": str(error)}))
        try:
            out, err = await asyncio.wait_for(proc.communicate(stdin.encode() if stdin is not None else None), timeout)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            detail = {"error": "timeout", "message": f"buzz {args[0]} timed out after {timeout}s"}
            return Ran(124, "", json.dumps(detail))
        return Ran(proc.returncode if proc.returncode is not None else 4, out.decode("utf-8", "replace"),
                   err.decode("utf-8", "replace"))
