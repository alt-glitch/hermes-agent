"""The agent's five tools (`main`'s tools.py; schemas in `schemas/`, byte-equal with `main`'s).

  meet_join        — join a Meet URL (locally, or on a remote node via node=<name>)
  meet_status      — bot liveness + transcript progress
  meet_transcript  — read the transcript (optional last-N)
  meet_leave       — signal the bot to leave cleanly
  meet_say         — speak text through the realtime bridge (mode='realtime' only)

Results are JSON strings `{"success": bool(ok), ...}` as `main` returned them.
"""

import importlib.util
import json
import platform
from collections.abc import Callable
from typing import Any

from hermes_plugin import Plugin, ToolCall

from .meetings import Meetings, auth_state_path, root


def available(plugin: Plugin) -> bool:
    """The tools are offered where the bot can run here: Linux or macOS with `playwright` importable (`main`'s
    check). A remote node needs only `websockets`; a call that names one is not refused for a local gap."""
    return platform.system().lower() in {"linux", "darwin"} and importlib.util.find_spec("playwright") is not None


def resolve_node(plugin: Plugin, node: str) -> tuple[Any, str | None]:
    """`(NodeClient, node name)` for *node* (`auto`: the sole registered node), or `(None, None)`."""
    from .node.client import NodeClient
    from .node.registry import NodeRegistry

    entry = NodeRegistry(root(plugin) / "nodes.json").resolve(node if node != "auto" else None)
    if entry is None:
        return None, None
    return NodeClient(url=entry["url"], token=entry["token"]), entry.get("name")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _error(message: str, **extra: Any) -> str:
    return _json({"success": False, "error": message, **extra})


def _dispatch(plugin: Plugin, node: str | None, op: str, remote: Callable[[Any], dict[str, Any]],
              local: Callable[[], dict[str, Any]]) -> str:
    """Run *remote(client)* on the addressed node, else *local()*; wrapped as a tool result."""
    if not node:
        result = local()
        return _json({"success": bool(result.get("ok")), **result})
    client, name = resolve_node(plugin, node)
    if client is None:
        return _error(f"no registered meet node matches {node!r} — "
                      "run `hermes meet node approve <name> <url> <token>` first")
    try:
        result = remote(client)
    except Exception as failed:
        return _error(f"remote node {op} failed: {failed}", node=name)
    return _json({"success": bool(result.get("ok")), "node": name, **result})


def join(args: dict[str, Any], call: ToolCall) -> str:
    plugin = call.plugin
    url = (args.get("url") or "").strip()
    if not url:
        return _error("url is required")
    mode = (args.get("mode") or "transcribe").strip().lower()
    if mode not in {"transcribe", "realtime"}:
        return _error(f"mode must be 'transcribe' or 'realtime' (got {mode!r})")
    use_saved_auth = args.get("use_saved_auth", False)
    if not isinstance(use_saved_auth, bool):
        return _error("use_saved_auth must be a boolean")
    node = args.get("node")
    if use_saved_auth and node:
        return _error("use_saved_auth is not supported with remote nodes yet — omit `node` to join locally")
    common: dict[str, Any] = {"url": url, "guest_name": str(args.get("guest_name") or "Hermes Agent"),
                              "duration": str(args["duration"]) if args.get("duration") else None,
                              "headed": bool(args.get("headed", False)), "mode": mode}

    def local() -> dict[str, Any]:
        auth_state = None
        if use_saved_auth:
            path = auth_state_path(plugin)
            if not path.is_file():
                return {"ok": False, "error": (
                    "use_saved_auth is true, but no saved Google auth state exists — "
                    "run `hermes meet auth` first, or omit use_saved_auth to join as a guest.")}
            auth_state = str(path)
        if not available(plugin):
            return {"ok": False, "error": (
                "google_meet plugin prerequisites missing — install with "
                "`hermes meet install`. Plugin is supported on Linux and macOS only.")}
        return Meetings(plugin).start(**common, auth_state=auth_state, session_id=call.session_id or None)

    return _dispatch(plugin, node, "start_bot", lambda c: c.start_bot(**common), local)


def status(args: dict[str, Any], call: ToolCall) -> str:
    return _dispatch(call.plugin, args.get("node"), "status", lambda c: c.status(), Meetings(call.plugin).status)


def transcript(args: dict[str, Any], call: ToolCall) -> str:
    try:
        last = int(args["last"]) if args.get("last") is not None else None
    except (TypeError, ValueError):
        last = None
    if last is not None and last < 1:
        last = None
    return _dispatch(call.plugin, args.get("node"), "transcript", lambda c: c.transcript(last=last),
                     lambda: Meetings(call.plugin).transcript(last=last))


def leave(args: dict[str, Any], call: ToolCall) -> str:
    return _dispatch(call.plugin, args.get("node"), "stop", lambda c: c.stop(),
                     lambda: Meetings(call.plugin).stop(reason="agent called meet_leave"))


def say(args: dict[str, Any], call: ToolCall) -> str:
    text = (args.get("text") or "").strip()
    if not text:
        return _error("text is required")
    return _dispatch(call.plugin, args.get("node"), "say", lambda c: c.say(text),
                     lambda: Meetings(call.plugin).enqueue_say(text))
