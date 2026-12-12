"""Message parts shared by outgoing and incoming A2A requests (including older v0.3 messages)."""

import hashlib
import json
import re
import uuid
from collections.abc import Mapping
from typing import NewType

from hermes.core.json import JsonObject
from hermes.core.redact import Mode, Redactor

A2ATaskId = NewType("A2ATaskId", str)
PeerMessageId = NewType("PeerMessageId", str)

VERSION = "1.0"
ROLE_AGENT, ROLE_USER = "ROLE_AGENT", "ROLE_USER"
INPUT_REQUIRED = "TASK_STATE_INPUT_REQUIRED"
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def scrub(text: str, *, secrets: tuple[str, ...] = ()) -> str:
    if not text:
        return text
    masked = Redactor(exact_secrets=secrets).redact(text, Mode(force=True, egress=True))
    return _EMAIL.sub("[redacted-email]", str(masked))


def task_id() -> A2ATaskId:
    return A2ATaskId("task-" + uuid.uuid4().hex[:16])


def context_id(scope: str = "", message_id: PeerMessageId | None = None) -> str:
    """A new conversation's id; named by the first message when it has an id, so a retry of that
    send reopens the same conversation."""
    if message_id:
        return "ctx-" + hashlib.sha256(f"{scope}\0{message_id}".encode()).hexdigest()[:16]
    return "ctx-" + uuid.uuid4().hex[:16]


def file_safe(value: str) -> bool:
    return bool(value) and value.isascii() and all(c.isalnum() or c in "-_" for c in value)


def part(text: str) -> JsonObject:
    return {"text": text, "mediaType": "text/plain"}


def message(text: str, context: str, *, role: str = ROLE_AGENT) -> JsonObject:
    found: JsonObject = {"role": role, "parts": [part(text)], "messageId": uuid.uuid4().hex}
    if context:
        found["contextId"] = context
    return found


def _note(name: str, body: str, kind: str) -> str:
    return (f"[file: {name}]" if name else "[file]") + f" {body}" + (f" ({kind})" if kind else "")


def text_of(params: Mapping[str, object]) -> str:
    """The text of a Message (v1.0 Parts, v0.3 `kind` and older `type` Parts all carry `text`); a
    file Part as its URL and name, raw bytes as their size, a data Part as its JSON."""
    found = params.get("message", params)
    chunks: list[str] = []
    parts = found.get("parts") if isinstance(found, dict) else None
    for item in parts if isinstance(parts, list) else []:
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
