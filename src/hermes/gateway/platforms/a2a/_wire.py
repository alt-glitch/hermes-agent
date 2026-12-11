"""The A2A v1.0 wire, as `main` wrote it: task states and roles in SCREAMING_SNAKE_CASE, Parts told
apart by which member they carry, JSON-RPC envelopes, the Agent Card, and server-sent events whose
stream closing marks the terminal state."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

VERSION = "1.0"
SUBMITTED, WORKING, INPUT_REQUIRED = "TASK_STATE_SUBMITTED", "TASK_STATE_WORKING", "TASK_STATE_INPUT_REQUIRED"
COMPLETED, FAILED, CANCELED, REJECTED = ("TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED",
                                         "TASK_STATE_REJECTED")
TERMINAL = frozenset({COMPLETED, FAILED, CANCELED, REJECTED})
ROLE_AGENT = "ROLE_AGENT"
INPUT_MARKER = "[INPUT_REQUIRED]"
PARSE, INVALID, NO_METHOD = -32700, -32602, -32601
NOT_FOUND, NOT_CANCELABLE = -32001, -32002
UNAUTHORIZED, RATE_LIMITED, UNTRUSTED = -32050, -32051, -32052


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def ok(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def task_id() -> str:
    return "task-" + uuid.uuid4().hex[:16]


def context_id(scope: str = "", message_id: str = "") -> str:
    """A new conversation's id; named by the first message when it has an id, so a retry of that
    send reopens the same conversation."""
    if message_id:
        return "ctx-" + hashlib.sha256(f"{scope}\0{message_id}".encode()).hexdigest()[:16]
    return "ctx-" + uuid.uuid4().hex[:16]


def file_safe(value: str) -> bool:
    return bool(value) and value.isascii() and all(c.isalnum() or c in "-_" for c in value)


def part(text: str) -> dict[str, str]:
    return {"text": text, "mediaType": "text/plain"}


def message(text: str, context: str) -> dict[str, Any]:
    found: dict[str, Any] = {"role": ROLE_AGENT, "parts": [part(text)], "messageId": uuid.uuid4().hex}
    if context:
        found["contextId"] = context
    return found


def task(task_id: str, context: str, state: str, text: str = "", *, artifacts: bool = True) -> dict[str, Any]:
    """A v1.0 Task (no `createdAt`: strict ProtoJSON readers refuse unknown fields)."""
    status: dict[str, Any] = {"state": state, "timestamp": now_iso()}
    found: dict[str, Any] = {"id": task_id, "contextId": context, "status": status}
    if text:
        status["message"] = message(text, context)
        if state == COMPLETED and artifacts:
            found["artifacts"] = [{"artifactId": uuid.uuid4().hex, "parts": [part(text)]}]
    return found


def status_update(task_id: str, context: str, state: str, text: str = "") -> dict[str, Any]:
    status: dict[str, Any] = {"state": state, "timestamp": now_iso()}
    if text:
        status["message"] = message(text, context)
    return {"statusUpdate": {"taskId": task_id, "contextId": context, "status": status}}


def artifact_update(task_id: str, context: str, text: str) -> dict[str, Any]:
    return {"artifactUpdate": {"taskId": task_id, "contextId": context,
                               "artifact": {"artifactId": uuid.uuid4().hex, "parts": [part(text)]}}}


def sse(payload: dict[str, Any], req_id: Any) -> bytes:
    """One event, wrapped in a JSON-RPC envelope (a2a-sdk reads nothing else) unless *req_id* is None."""
    body = ok(req_id, payload) if req_id is not None else payload
    return f"data: {json.dumps(body, ensure_ascii=False)}\n\n".encode()


def terminal_events(task_id: str, context: str, state: str, text: str, req_id: Any) -> bytes:
    done = bool(text) and state == COMPLETED
    events = ([artifact_update(task_id, context, text)] if done else []) + [
        status_update(task_id, context, state, "" if done else text)]
    return b"".join(sse(e, req_id) for e in events) + b": done\n\n"


def _note(name: str, body: str, kind: str) -> str:
    return (f"[file: {name}]" if name else "[file]") + f" {body}" + (f" ({kind})" if kind else "")


def text_of(params: dict[str, Any]) -> str:
    """The text of a Message (v1.0 Parts, v0.3 `kind` and older `type` Parts all carry `text`); a
    file Part as its URL and name, raw bytes as their size, a data Part as its JSON."""
    found = params.get("message", params)
    chunks: list[str] = []
    for item in found.get("parts", []) if isinstance(found, dict) else []:
        if not isinstance(item, dict):
            continue
        kind = item.get("mediaType") or item.get("mimeType") or ""
        legacy = item.get("file") if isinstance(item.get("file"), dict) else {}
        if isinstance(item.get("text"), str):
            chunks.append(item["text"])
        elif isinstance(item.get("url"), str) and item["url"]:
            chunks.append(_note(item.get("filename") or item.get("name") or "", item["url"], kind))
        elif isinstance(legacy.get("fileWithUri"), str):
            chunks.append(_note(legacy.get("name") or "", legacy["fileWithUri"], legacy.get("mimeType") or ""))
        elif isinstance(item.get("raw"), str):
            chunks.append(_note(item.get("filename") or "", f"{len(item['raw'])} bytes base64-encoded", kind))
        elif item.get("data") is not None:
            try:
                data = json.dumps(item["data"], ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                data = str(item["data"])
            chunks.append(f"[data ({kind or 'application/json'})]\n{data}")
    return "\n".join(chunks).strip()


def message_id_of(params: dict[str, Any]) -> str:
    found = params.get("message") or {}
    return str(found.get("messageId") or "") if isinstance(found, dict) else ""


def context_of(params: dict[str, Any]) -> str:
    found = params.get("message") or {}
    inner = str(found.get("contextId") or "") if isinstance(found, dict) else ""
    return inner or str(params.get("contextId") or "")


def card(*, name: str, url: str, description: str, skills: list[dict[str, Any]], auth: bool,
         organization: str, provider_url: str) -> dict[str, Any]:
    found: dict[str, Any] = {
        "name": name, "description": description, "url": url, "version": "1.0.0",
        "provider": {"organization": organization, "url": provider_url or url},
        "supportedInterfaces": [{"url": url, "protocolBinding": "JSONRPC", "protocolVersion": VERSION}],
        "capabilities": {"streaming": True, "pushNotifications": True, "stateTransitionHistory": False,
                         "extendedAgentCard": False},
        "defaultInputModes": ["text/plain"], "defaultOutputModes": ["text/plain"], "skills": skills,
    }
    if auth:
        found["securitySchemes"] = {"bearer": {"type": "http", "scheme": "bearer"}}
        found["security"] = [{"bearer": []}]
    return found


def skills(toolsets: list[str]) -> list[dict[str, Any]]:
    found = [{"id": f"toolset.{name}", "name": name, "description": f"Hermes '{name}' capabilities", "tags": [name]}
             for name in sorted(set(toolsets))]
    return found or [{"id": "general", "name": "general", "description": "General-purpose conversational agent",
                      "tags": ["general"]}]
