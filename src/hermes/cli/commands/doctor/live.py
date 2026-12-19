"""`hermes doctor --live`: one bounded, read-only real call per configured tool backend, after the static checks
(`main`'s `doctor_live.py`).

Opt-in only: the probes make real network calls (metadata endpoints that spend no generation credit), launch the
local Chromium once and connect to each MCP server. They run in `main`'s order, one after another, each under
`doctor.live_probe_timeout` seconds (default 10, at least 1). A failed probe adds a manual issue; a skipped one
prints why and adds nothing; a probe that raises fails with the error's text and never stops the doctor.
"""

import dataclasses
import os
from collections.abc import Callable, Mapping
from typing import Any

import httpx

from hermes.cli.commands.config import effective
from hermes.cli.commands.doctor.facts import Facts
from hermes.cli.commands.doctor.report import Kind, Line, Probed, Report
from hermes.core import tls, units
from hermes.core.endpoint import Endpoint
from hermes.model.client import proxy_for
from hermes.tools import browser
from hermes.tools.mcp import commands
from hermes.tools.registry.types import ConversationState, ToolContext

DEFAULT_TIMEOUT = 10.0
TITLE = "Live Backend Probes (opt-in, real calls)"
# Metadata-only endpoints (none spends generation credits): name -> (url, key variable, auth scheme).
KEYED = {
    "Firecrawl": ("https://api.firecrawl.dev/v2/team/credit-usage", "FIRECRAWL_API_KEY", "Bearer"),
    "FAL": ("https://fal.ai/api/models?page=1", "FAL_KEY", "Key"),
}
# TTS/STT providers that never touch the network (nothing to probe).
LOCAL_AUDIO = frozenset({"", "local", "edge", "neutts", "kittentts", "piper"})
AUDIO = {
    "openai": ("https://api.openai.com/v1/models", "OPENAI_API_KEY", "Bearer"),
    "groq": ("https://api.groq.com/openai/v1/models", "GROQ_API_KEY", "Bearer"),
    "elevenlabs": ("https://api.elevenlabs.io/v1/voices", "ELEVENLABS_API_KEY", "xi"),
}
_KINDS = {"pass": Kind.OK, "warn": Kind.WARN, "fail": Kind.FAIL}


@dataclasses.dataclass(frozen=True, slots=True)
class Result:
    name: str
    status: str  # "pass" | "warn" | "fail" | "skip"
    detail: str = ""


def section(r: Report, f: Facts) -> None:
    """The live section, its probes run while it prints (after every static row)."""
    r.section(TITLE)
    r.defer("", lambda: [_probed(result) for result in run(f)])


def timeout_of(f: Facts) -> units.Seconds:
    try:   # an infinite timeout is refused, as a value that is no number is: the default holds
        return units.seconds(max(1.0, float(f.section("doctor").get("live_probe_timeout", DEFAULT_TIMEOUT))))
    except (TypeError, ValueError):
        return units.seconds(DEFAULT_TIMEOUT)


def run(f: Facts) -> list[Result]:
    timeout = timeout_of(f)
    results = [_one(name, lambda spec=spec, name=name: _keyed(f, name, *spec, timeout)) for name, spec in KEYED.items()]
    results.append(_one("Browser", lambda: _browser(f, timeout)))
    servers = f.config.get("mcp_servers") or {}
    if isinstance(servers, Mapping) and servers:
        for name in sorted(servers, key=str):
            results.append(_one(f"MCP: {name}", lambda name=name: _mcp(f, str(name), servers[name], timeout)))
    else:
        results.append(Result("MCP", "skip", "(no servers configured)"))
    for kind in ("tts", "stt"):
        results.append(_one(kind.upper(), lambda kind=kind: _audio(f, kind, timeout)))
    return results


def _one(name: str, probe: Callable[[], Result]) -> Result:
    """One probe; a network, file or value error it meets is its failure, never the doctor's."""
    try:
        return probe()
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, RuntimeError) as error:
        message = str(error) or type(error).__name__
        return Result(name, "fail", f"(timed out: {message})" if isinstance(error, TimeoutError)
                      or "time" in message.lower() else f"({message})")


def _probed(result: Result) -> Probed:
    if result.status == "skip":
        return Probed((Line(Kind.INFO, f"{result.name} {result.detail} — skipped"),))
    line = Line(_KINDS[result.status], result.name, result.detail)
    issue = (f"Live probe failed: {result.name} {result.detail}",) if result.status == "fail" else ()
    return Probed((line,), manual=issue)


def _get(f: Facts, url: str, headers: Mapping[str, str], timeout: units.Seconds) -> int:
    proxy = proxy_for(Endpoint.parse(url), f.env)
    with httpx.Client(timeout=timeout, verify=tls.context(f.env), trust_env=False,
                      proxy=proxy.request_url if proxy else None) as client:
        return client.get(url, headers=dict(headers)).status_code


def _classify(name: str, code: int, key_hint: str) -> Result:
    if 200 <= code < 300:
        return Result(name, "pass", f"(HTTP {code})")
    return Result(name, "fail", f"(HTTP {code} — check {key_hint})" if code in (401, 403) else f"(HTTP {code})")


def _keyed(f: Facts, name: str, url: str, variable: str, scheme: str, timeout: units.Seconds) -> Result:
    key = f.env_value(variable)
    if not key:
        return Result(name, "skip", "(not configured)")
    return _classify(name, _get(f, url, {"Authorization": f"{scheme} {key}"}, timeout), variable)


def _browser(f: Facts, timeout: units.Seconds) -> Result:
    """Launch Chromium the way the browser tool does (a throwaway profile), wait for its DevTools endpoint, stop."""
    assert f.context is not None
    config = effective.config(f.context, "hermes doctor", dict(f.env))
    tools = ToolContext(f.home, f.path, f.env, config, "doctor-live-probe", "cli", ConversationState())
    try:
        launched = browser.launch_check(tools, browser.read_settings(tools), timeout)
    except browser.LaunchError as error:
        return Result("Browser", "fail", f"({error})")
    if not launched:
        return Result("Browser", "skip", "(not configured)")
    return Result("Browser", "pass", "(launched + CDP ready + stopped)")


def _mcp(f: Facts, name: str, entry: Any, timeout: units.Seconds) -> Result:
    """initialize + tools/list against one configured server."""
    if not isinstance(entry, Mapping):
        return Result(f"MCP: {name}", "skip", "(malformed config entry)")
    cfg = commands.parse(f.home, name, entry, dict(f.env), os.getcwd())
    found = commands.probe(f.home, cfg, dict(f.env), os.getcwd(), timeout)
    if not found.ok:
        # main's probe reports the spawn's own error here, not `hermes mcp test`'s wording.
        error = (f"[Errno 2] No such file or directory: '{cfg.command}'"
                 if found.error.startswith("missing executable '") else found.error)
        return Result(f"MCP: {name}", "fail", f"({error})")
    return Result(f"MCP: {name}", "pass", f"({len(found.tools)} tool(s))")


def _audio(f: Facts, kind: str, timeout: units.Seconds) -> Result:
    """The TTS/STT provider's voices or models list (a GET only)."""
    name = kind.upper()
    provider = str(f.section(kind).get("provider") or "").strip().lower()
    if provider in LOCAL_AUDIO:
        return Result(name, "skip", f"(provider '{provider or 'local'}' — no remote backend to probe)")
    if provider not in AUDIO:
        return Result(name, "skip", f"(provider '{provider}' — no live probe implemented)")
    url, variable, scheme = AUDIO[provider]
    key = f.env_value(variable)
    if not key:
        return Result(name, "warn", f"(provider '{provider}' configured but {variable} is not set)")
    headers = {"xi-api-key": key} if scheme == "xi" else {"Authorization": f"Bearer {key}"}
    result = _classify(name, _get(f, url, headers, timeout), variable)
    return dataclasses.replace(result, detail=f"({provider}) {result.detail}")
