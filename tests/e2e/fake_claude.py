"""A stand-in for the Claude Code CLI as the claude-subscription-directsdk provider drives it.

    FAKE_CLAUDE_LOG=<file.jsonl> [FAKE_CLAUDE_SCRIPT=<replies.json>] python fake_claude.py <claude argv>

`--version` and `auth status` answer as a logged-in CLI of a supported version. A `-p` run records what it
was handed, one JSON line per run in FAKE_CLAUDE_LOG: the argv with its temporary paths named by role, the
files those paths point at (system prompt, settings with the request body, the tool manifest), the
environment the provider chose for it (the names, and the values of the variables that steer the CLI), and
every stdin frame. Then it answers the way the CLI does on stdout in stream-json: a zero-turn
acknowledgment for each replayed history frame, then the next scripted reply (`{"text": ...}` or
`{"tool": {"name": ..., "input": {...}}}`, default a greeting) as stream events, the assistant message
and one result. It never makes a network request, so the provider's relay sees none and the reply comes
from these events alone.

This is the wire of that provider: `main` running the original plugin and this build running its port
hand the same files, frames and steering variables to the CLI for the same conversation.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

STEERING = ("CLAUDE_", "ANTHROPIC_", "DISABLE_", "ENABLE_", "DO_NOT_TRACK", "USER", "LOGNAME")
VERSION = "2.1.330 (Claude Code)"


def _flag(argv: list[str], name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None


def _read(path: str | None) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8") if path else None
    except OSError:
        return None


def _normalized_argv(argv: list[str]) -> tuple[list[str], dict[str, object]]:
    files: dict[str, object] = {}
    out = list(argv)
    for flag, role in (("--system-prompt-file", "<system.md>"), ("--settings", "<settings.json>")):
        if flag in out:
            i = out.index(flag) + 1
            files[role] = _read(out[i])
            out[i] = role
    if "--mcp-config" in out:
        i = out.index("--mcp-config") + 1
        config = json.loads(out[i])
        for server in config.get("mcpServers", {}).values():
            args = server.get("args", [])
            if len(args) == 2:
                files["<tools.json>"] = json.loads(_read(args[1]) or "null")
                server["args"] = ["<inert_mcp.py>", "<tools.json>"]
            server["command"] = "<python>"
        out[i] = json.dumps(config, sort_keys=True)
    if files.get("<settings.json>"):
        settings = json.loads(str(files["<settings.json>"]))
        body = settings.get("env", {}).get("CLAUDE_CODE_EXTRA_BODY")
        if isinstance(body, str):
            settings["env"]["CLAUDE_CODE_EXTRA_BODY"] = json.loads(body)
        files["<settings.json>"] = settings
    return out, files


def _environment() -> dict[str, object]:
    steering = {}
    for name, value in sorted(os.environ.items()):
        if name.startswith(STEERING) and not name.startswith("FAKE_CLAUDE"):
            steering[name] = "<relay>" if name == "ANTHROPIC_BASE_URL" else value
    return {"names": sorted(os.environ), "steering": steering}


def _emit(event: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def _reply(index: int) -> dict[str, object]:
    script = os.environ.get("FAKE_CLAUDE_SCRIPT")
    replies = json.loads(Path(script).read_text()) if script else []
    return replies[index] if index < len(replies) else {"text": "Hello from the fake Claude Code."}


def _answer(reply: dict[str, object]) -> int:
    usage = {"input_tokens": 12, "output_tokens": 7, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    content: list[dict[str, object]] = []
    text = reply.get("text")
    if isinstance(text, str) and text:
        _emit({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                                 "delta": {"type": "text_delta", "text": text}}})
        content.append({"type": "text", "text": text})
    tool = reply.get("tool")
    if isinstance(tool, dict):
        content.append({"type": "tool_use", "id": "toolu_fake_1", "name": "mcp__hermes__" + str(tool["name"]),
                        "input": tool.get("input", {})})
    stop = "tool_use" if isinstance(tool, dict) else "end_turn"
    _emit({"type": "assistant", "message": {"id": "msg_fake", "type": "message", "role": "assistant",
                                            "content": content, "stop_reason": stop, "usage": usage}})
    _emit({"type": "stream_event", "event": {"type": "message_stop"}})
    subtype = "error_max_turns" if isinstance(tool, dict) else "success"
    _emit({"type": "result", "subtype": subtype, "is_error": False, "num_turns": 1, "usage": usage,
           "total_cost_usd": 0.0, "modelUsage": {}})
    return 1 if isinstance(tool, dict) else 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--version"]:
        print(VERSION)
        return 0
    if argv[:2] == ["auth", "status"]:
        print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty",
                          "subscriptionType": "max"}))
        return 0
    if "-p" not in argv:
        print(f"fake claude: unsupported invocation {argv[:3]}", file=sys.stderr)
        return 2
    log = Path(os.environ["FAKE_CLAUDE_LOG"])
    runs = len(log.read_text().splitlines()) if log.exists() else 0
    frames = []
    for line in sys.stdin:
        if not line.strip():
            continue
        frame = json.loads(line)
        frames.append(frame)
        if frame.get("shouldQuery") is False:
            _emit({"type": "result", "subtype": "success", "is_error": False, "num_turns": 0})
    normalized, files = _normalized_argv(argv)
    with log.open("a", encoding="utf-8") as out:
        out.write(json.dumps({"argv": normalized, "files": files, "env": _environment(), "frames": frames,
                              "cwd_name": Path.cwd().name}, sort_keys=True) + "\n")
    return _answer(_reply(runs))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
