"""A scripted phone for the mobile connector, the same steps for `main` (main_mobile.py) and this tree.

`STEPS` pairs, re-pairs, registers a device, has the agent ask it for its location (a device tool), lets the phone
claim and answer that request, reads the answer back, and tries the refusals the app can hit on the way. `play`
runs them through two callables (an HTTP client on the connector's routes, a device-tool call) and records every
answer with what differs from run to run (minted keys, ids, leases, times) replaced by a stable name, so `main`'s
transcript and this tree's can be compared whole. Standard library only: it runs in `main`'s environment too.
"""

import json
import re
from collections.abc import Callable
from typing import Any

TOKEN = "t" * 40
OTHER_KEY = "K" * 43
REGISTRATION = {"name": "Ada's phone", "grants": ["location.read", "alarms.manage"], "token": TOKEN,
                "scope": {"calendar_ids": [], "health_metrics": []}, "features": ["reminders.update", "future.thing"]}
JSON = {"Content-Type": "application/json"}
DEVICE = {"X-Hermes-Mobile-Device-Token": TOKEN}

STEPS: list[dict[str, Any]] = [
    {"http": "GET", "path": "/setup"},
    {"http": "GET", "path": "/pair"},
    {"http": "POST", "path": "/pair", "headers": {"Content-Type": "text/plain"}, "raw": "relay_url=x"},
    {"http": "POST", "path": "/pair", "headers": JSON, "raw": "[1, 2]"},
    {"http": "POST", "path": "/pair", "headers": JSON, "body": {"relay_url": "ftp://relay.example"}},
    {"http": "POST", "path": "/pair", "headers": JSON, "body": {"relay_url": "https://u:p@relay.example"}},
    {"http": "POST", "path": "/pair", "headers": JSON, "body": {"relay_url": "https://relay.example",
                                                                 "install_key": "short"}},
    {"http": "POST", "path": "/pair", "headers": JSON, "body": {"relay_url": "https://relay.example/"}},
    {"http": "POST", "path": "/pair", "headers": JSON, "body": {"relay_url": "https://relay.example",
                                                                 "install_key": OTHER_KEY}},
    {"http": "POST", "path": "/pair", "headers": JSON, "body": {"relay_url": "https://relay.example",
                                                                 "install_key": None}},
    {"http": "GET", "path": "/pair"},
    {"http": "PUT", "path": "/devices/phone-1", "headers": JSON, "body": {}},
    {"http": "PUT", "path": "/devices/phone-1", "headers": JSON, "raw": "{not json"},
    {"http": "PUT", "path": "/devices/phone-1", "headers": JSON,
     "body": {"name": "", "grants": [1, "x"], "token": "short", "scope": []}},
    {"http": "PUT", "path": "/devices/phone-1", "headers": JSON, "body": {**REGISTRATION, "grants": ["root"]}},
    {"http": "PUT", "path": "/devices/phone-1", "headers": JSON, "body": REGISTRATION},
    {"http": "POST", "path": "/devices/phone-1/pending"},
    {"http": "POST", "path": "/devices/phone-1/pending", "headers": {"X-Hermes-Mobile-Device-Token": "w" * 40}},
    {"http": "POST", "path": "/devices/phone-1/pending", "headers": DEVICE},
    {"tool": "mobile_devices", "args": {}},
    {"tool": "mobile_location", "args": {"wait_seconds": 0}},
    {"tool": "mobile_calendar_events", "args": {"start": "2026-12-01T00:00:00Z", "end": "2026-12-02T00:00:00Z",
                                                "wait_seconds": 0}},
    {"http": "POST", "path": "/devices/phone-1/pending", "headers": DEVICE},
    {"http": "POST", "path": "/devices/phone-1/results/${request_id}", "headers": {**JSON, **DEVICE},
     "body": {"lease": "short", "result": {"status": "succeeded"}}},
    {"http": "POST", "path": "/devices/phone-1/results/${request_id}", "headers": {**JSON, **DEVICE},
     "body": {"lease": "0" * 32, "result": {"status": "succeeded"}}},
    {"http": "POST", "path": "/devices/phone-1/results/${request_id}", "headers": {**JSON, **DEVICE},
     "body": {"lease": "${lease}", "result": {"status": "weird"}}},
    {"http": "POST", "path": "/devices/phone-1/results/${request_id}", "headers": {**JSON, **DEVICE},
     "body": {"lease": "${lease}", "result": {"status": "succeeded", "latitude": 51.5, "longitude": -0.12,
                                              "accuracy": 12, "observed_at": "2026-12-13T10:00:00Z"}}},
    {"http": "POST", "path": "/devices/phone-1/results/${request_id}", "headers": {**JSON, **DEVICE},
     "body": {"lease": "${lease}", "result": {"status": "succeeded", "latitude": 51.5, "longitude": -0.12,
                                              "accuracy": 12, "observed_at": "2026-12-13T10:00:00Z"}}},
    {"http": "GET", "path": "/requests/${request_id}"},
    {"http": "GET", "path": "/requests/nope"},
    {"tool": "mobile_request_result", "args": {"request_id": "${request_id}"}},
    {"http": "DELETE", "path": "/pair"},
    {"http": "GET", "path": "/pair"},
    {"http": "GET", "path": "/sessions/silent"},
]

TASK = "Ask the phone."  # the person's message of the turn whose tool calls the phone (main's `user_task`)
# What a scheduled follow-up reply is, compared whole (main's cron.plugin_api.ensure_named_job record).
JOB_FIELDS = ("name", "prompt", "schedule_display", "repeat", "deliver", "enabled_toolsets", "enabled", "state",
              "skills", "script", "no_agent", "model", "provider")

Http = Callable[[str, str, dict[str, str], bytes | None], tuple[int, Any]]
Tool = Callable[[str, dict[str, Any]], Any]
_HEX = re.compile(r"^[0-9a-f]{32}$")
_STABLE = ("install_key", "install_id", "preview_key", "lease")
_TIMES = ("created_at", "expires_at", "last_seen", "issued_at", "seen")


def play(steps: list[dict[str, Any]], http: Http, tool: Tool, names: dict[str, str] | None = None
         ) -> list[dict[str, Any]]:
    state: dict[str, str] = {}
    names = {} if names is None else names
    out = []
    for step in steps:
        step = json.loads(_fill(json.dumps(step), state))
        if "tool" in step:
            answer = tool(step["tool"], step["args"])
            out.append({"tool": step["tool"], "answer": _stable(answer, names)})
            continue
        body = step["raw"].encode() if "raw" in step else (
            json.dumps(step["body"]).encode() if "body" in step else None)
        status, answer = http(step["http"], step["path"], step.get("headers", {}), body)
        claimed = answer.get("requests") if isinstance(answer, dict) else None
        if claimed:
            state.update(request_id=claimed[0]["id"], lease=claimed[0]["lease"])
        out.append({"step": f"{step['http']} {_stable(step['path'], names)}", "status": status,
                    "answer": _stable(answer, names)})
    return out


def jobs(path: Any, names: dict[str, str]) -> list[dict[str, Any]]:
    """The scheduled jobs in a profile's `cron/jobs.json` (*path*), as `play` names run-specific values."""
    try:
        with open(path, encoding="utf-8") as handle:
            records = json.load(handle).get("jobs", [])
    except FileNotFoundError:
        records = []
    return [_stable({key: record.get(key) for key in JOB_FIELDS}, names) for record in records]


def _fill(text: str, state: dict[str, str]) -> str:
    return re.sub(r"\$\{(\w+)\}", lambda m: state.get(m.group(1), m.group(0)), text)


def _stable(value: Any, names: dict[str, str], key: str = "") -> Any:
    """*value* with run-specific values named in order of first sight (the same value keeps its name)."""
    if isinstance(value, dict):
        return {k: _stable(v, names, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_stable(v, names, key) for v in value]
    if isinstance(value, (int, float)) and not isinstance(value, bool) and key in _TIMES:
        return "<time>"
    if isinstance(value, str) and (key in _STABLE or key == "id" or _HEX.match(value)):
        return names.setdefault(value, f"<{key or 'value'}-{len(names)}>")
    if isinstance(value, str):
        for seen, name in names.items():
            value = value.replace(seen, name)
    return value
