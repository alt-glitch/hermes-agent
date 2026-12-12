"""The A2A v1.0 wire, as `main` wrote it: task states and roles in SCREAMING_SNAKE_CASE, Parts told
apart by which member they carry, JSON-RPC envelopes, the Agent Card, and server-sent events whose
stream closing marks the terminal state."""

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from hermes.tools.a2a.wire import INPUT_REQUIRED as INPUT_REQUIRED
from hermes.tools.a2a.wire import ROLE_AGENT as ROLE_AGENT
from hermes.tools.a2a.wire import (
    VERSION,
    PeerMessageId,
    message,
    part,
)
from hermes.tools.a2a.wire import context_id as context_id
from hermes.tools.a2a.wire import file_safe as file_safe
from hermes.tools.a2a.wire import task_id as task_id
from hermes.tools.a2a.wire import text_of as text_of

SUBMITTED, WORKING = "TASK_STATE_SUBMITTED", "TASK_STATE_WORKING"
COMPLETED, FAILED, CANCELED, REJECTED = ("TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED",
                                         "TASK_STATE_REJECTED")
TERMINAL = frozenset({COMPLETED, FAILED, CANCELED, REJECTED})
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


def message_id_of(params: dict[str, Any]) -> PeerMessageId:
    found = params.get("message") or {}
    return PeerMessageId(str(found.get("messageId") or "") if isinstance(found, dict) else "")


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
