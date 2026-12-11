"""What the model reads of an MCP result, in the shapes and words it has always been given.

A `tools/call` result becomes `{"result": text}`, with `structuredContent` beside the text unless a
text block already carries the same JSON (the spec's dual emit), and `_meta` minus the protocol's
reserved keys. Image and audio blocks are saved under the profile's media cache and named by a
`MEDIA:<path>` line; an embedded binary resource is saved as a document; a resource link points at
the server's read_resource tool; a block of an unknown type leaves a notice rather than nothing.
"""
from __future__ import annotations

import base64
import binascii
import json
import mimetypes
import os
import re
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from hermes.core.text import strip_unicode_tags, strip_unicode_tags_deep
from hermes.tools.mcp._schema import tool_name
from hermes.tools.mcp.config import section

HARD_CAP = 2_000_000
_MAX_BYTES = 50 * 1024 * 1024
_MAX_B64 = _MAX_BYTES * 4 // 3 + 4
_CREDENTIAL = re.compile(r"(?:ghp_[A-Za-z0-9_]{1,255}|sk-[A-Za-z0-9_-](?:\.?[A-Za-z0-9_-]){0,254}|Bearer\s+\S+"
                         r"|(?:token|key|API_KEY|password|secret)=[^\s&,;\"']{1,255})", re.IGNORECASE)
_WAV = {"audio/wav": ".wav", "audio/x-wav": ".wav", "audio/wave": ".wav"}


def scrub(text: str) -> str:
    """Error text a server or transport produced: credential shapes masked, tag characters gone."""
    return strip_unicode_tags(_CREDENTIAL.sub("[REDACTED]", text))


def error(message: str, **extra: Any) -> str:
    return json.dumps({"error": message, **extra}, ensure_ascii=False)


def cap(text: str, limit: int = HARD_CAP) -> str:
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    tail = limit - head
    omitted = len(text) - limit
    return (f"{text[:head]}\n\n[... MCP RESULT truncated: {omitted:,} of {len(text):,} characters omitted ...]\n\n"
            f"{text[-tail:]}")


def _mime(value: Any) -> str:
    return str(value or "").split(";", 1)[0].strip().lower()


def _save(home: Path, folder: str, filename: str, data: bytes) -> str:
    directory = home / "cache" / folder
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / filename
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    return str(path)


def _decode(data: Any, what: str, label: str = "") -> tuple[bytes | None, str]:
    if not isinstance(data, str):
        return None, ""
    if len(data) > _MAX_B64:
        return None, f"[MCP {what} too large to cache: ~{len(data) * 3 // 4} bytes{label}]"
    try:
        raw = base64.b64decode(data, validate=False)
    except (binascii.Error, ValueError):
        return None, ""
    if len(raw) > _MAX_BYTES:
        return None, f"[MCP {what} too large to cache: {len(raw)} bytes{label}]"
    return raw, ""


def _media(block: Mapping[str, Any], home: Path, images: list[str] | None = None) -> str:
    kind = str(block.get("type") or "")
    mime = _mime(block.get("mimeType"))
    if kind not in ("image", "audio") or not mime.startswith(f"{kind}/"):
        return ""
    raw, note = _decode(block.get("data"), "audio resource" if kind == "audio" else "image")
    if raw is None:
        return note
    if kind == "image":
        ext = ".jpg" if mime in ("image/jpeg", "image/jpg") else mimetypes.guess_extension(mime) or ".png"
        saved = _save(home, "images", f"img_{uuid.uuid4().hex[:12]}{ext}", raw)
        if images is not None:
            images.append(saved)
        return "MEDIA:" + saved
    ext = _WAV.get(mime) or mimetypes.guess_extension(mime) or ".ogg"
    return "MEDIA:" + _save(home, "audio", f"audio_{uuid.uuid4().hex[:12]}{ext}", raw)


def _filename(uri: str, mime: str) -> str:
    try:
        name = Path(unquote(urlparse(uri).path or "")).name
    except (ValueError, TypeError):
        name = ""
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).replace("@", "_").strip()[:150]
    if not name or name in (".", ".."):
        name = "resource" + (mimetypes.guess_extension(mime) or ".bin")
    return name


def _resource(block: Mapping[str, Any], server: str, home: Path) -> str:
    if block.get("type") == "resource_link":
        uri = block.get("uri")
        if not uri:
            return ""
        name, mime = strip_unicode_tags(str(block.get("name") or "")), strip_unicode_tags(str(block.get("mimeType")
                                                                                              or ""))
        details = f"uri={uri}" + (f", name={name}" if name else "") + (f", mimeType={mime}" if mime else "")
        return f"[MCP resource link: {details} — fetch it with {tool_name(server, 'read_resource')}]"
    resource = block.get("resource")
    if block.get("type") != "resource" or not isinstance(resource, Mapping):
        return ""
    if resource.get("text") is not None:
        return strip_unicode_tags(str(resource["text"]))
    if resource.get("blob") is None:
        return ""
    return _blob(resource, home)


def _blob(resource: Mapping[str, Any], home: Path) -> str:
    uri = strip_unicode_tags(str(resource.get("uri") or ""))
    mime = strip_unicode_tags(str(resource.get("mimeType") or ""))
    raw, note = _decode(resource.get("blob"), "embedded resource", f", uri={uri}")
    if raw is None:
        return note or f"[MCP embedded resource could not be decoded: {mime or uri}]"
    path = _save(home, "documents", f"doc_{uuid.uuid4().hex[:12]}_{_filename(uri, _mime(mime))}", raw)
    kind = mime or "unknown type"
    return f"[MCP resource saved to {path} ({kind}, {len(raw)} bytes) — read it with read_file or terminal tools]"


def _dropped(block: Mapping[str, Any], kind: str) -> str:
    details = [f"type={strip_unicode_tags(kind)}"]
    if block.get("mimeType"):
        details.append(f"mimeType={strip_unicode_tags(str(block['mimeType']))}")
    nested = section(block, "resource")
    if uri := block.get("uri") or nested.get("uri"):
        details.append(f"uri={uri}")
    for key in ("size", "sizeInBytes"):
        if isinstance(block.get(key), int):
            details.append(f"size={block[key]}")
            break
    if isinstance(block.get("name"), str) and block["name"]:
        details.append(f"name={strip_unicode_tags(block['name'])}")
    return f"[MCP content dropped: unsupported block ({', '.join(details)})]"


def _blocks(content: Any, server: str, home: Path, images: list[str] | None = None) -> tuple[str, int]:
    """The blocks as text, and how many of them carried something (*images* gets each saved image)."""
    parts, usable = [], 0
    for block in content if isinstance(content, list) else ():
        if not isinstance(block, Mapping):
            continue
        if isinstance(block.get("text"), str) and block.get("text"):
            parts.append(strip_unicode_tags(block["text"]))
            usable += 1 if block["text"].strip() else 0
            continue
        rendered = _media(block, home, images) or _resource(block, server, home)
        if rendered:
            parts.append(rendered)
            usable += 1
        elif (kind := str(block.get("type") or "")) not in ("text", "resource", "audio", "image", "resource_link"):
            parts.append(_dropped(block, kind or "unknown"))
    return cap("\n".join(parts)), usable


def _same(left: Any, right: Any) -> bool:
    """JSON equality without Python's `1 == True`."""
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right, strict=True))
    return type(left) is type(right) and left == right


def _text_is(text: str, value: Any) -> bool:
    if isinstance(value, str) and text == value:
        return True
    try:
        return _same(json.loads(text), value)
    except (TypeError, ValueError):
        return False


def _reserved(key: str) -> bool:
    """A protocol-reserved `_meta` key: an `mcp` or `modelcontextprotocol` label before the last one."""
    slash = key.find("/")
    if slash <= 0:
        return False
    labels = [part.lower() for part in key[:slash].split(".")]
    if len(labels) >= 2 and labels[0] in ("io", "org") and labels[1] == "modelcontextprotocol":
        return True
    return any(label in ("modelcontextprotocol", "mcp") and i < len(labels) - 1 for i, label in enumerate(labels))


def _structured(result: Mapping[str, Any], texts: list[str], usable: int) -> Any:
    """`structuredContent` unless a text block already carries it; the Python SDK's `{"result": v}`
    wrapper around a value the text blocks carry is collapsed to one copy."""
    structured = result.get("structuredContent")
    if structured is None:
        return None
    try:
        encoded = json.dumps(structured, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return structured
    if len(encoded) > HARD_CAP:
        structured = cap(encoded)
    if usable and (isinstance(structured, str) or any(_text_is(t, structured) for t in texts)):
        return None
    return structured


def call_result(result: Any, server: str, home: Path, images: list[str] | None = None) -> str:
    """A `CallToolResult` as the handler's JSON text; *images*, when given, receives where each of its
    image blocks was saved."""
    result = result if isinstance(result, Mapping) else {}
    content = result.get("content")
    if result.get("isError"):
        texts = [str(b.get("text") or (b.get("resource") or {}).get("text") or "") for b in content or ()
                 if isinstance(b, Mapping)]
        joined = cap("".join(strip_unicode_tags(t) for t in texts if t))
        return error(scrub(joined or "MCP tool returned an error"))
    text, usable = _blocks(content, server, home, images)
    texts = [b["text"] for b in content or ()
             if isinstance(b, Mapping) and isinstance(b.get("text"), str) and b["text"]]
    structured = _structured(result, texts, usable)
    if isinstance(structured, Mapping) and structured.keys() == {"result"} and usable:
        value = structured["result"]
        if any(_text_is(t, value) for t in texts):
            structured = None
        elif isinstance(value, list) and len(texts) == len(value) == usable and all(
                _text_is(t, v) for t, v in zip(texts, value, strict=True)):
            text, structured = cap(json.dumps(value, ensure_ascii=False)), None
    meta = result.get("_meta")
    meta = {k: v for k, v in meta.items() if isinstance(k, str) and not _reserved(k)} or None \
        if isinstance(meta, Mapping) else None
    if structured is None and meta is None:
        return json.dumps({"result": text}, ensure_ascii=False)
    payload: dict[str, Any] = {"result": text} if text else {}
    if structured is not None:
        payload["structuredContent" if text else "result"] = strip_unicode_tags_deep(structured)
    if meta is not None:
        payload["_meta"] = meta
    payload.setdefault("result", text)
    return json.dumps(payload, ensure_ascii=False, default=str)


# --- the utility tools ----------------------------------------------------------------------------


def resources(items: list[Mapping[str, Any]]) -> str:
    out = []
    for r in items:
        entry: dict[str, Any] = {}
        if "uri" in r:
            entry["uri"] = str(r["uri"])
        if "name" in r:
            entry["name"] = strip_unicode_tags_deep(r["name"])
        if r.get("description"):
            entry["description"] = strip_unicode_tags_deep(r["description"])
        if r.get("mimeType"):
            entry["mimeType"] = str(r["mimeType"])
        out.append(entry)
    return json.dumps({"resources": out}, ensure_ascii=False)


def read_resource(result: Any, server: str, home: Path) -> str:
    parts = []
    for block in (result or {}).get("contents") or () if isinstance(result, Mapping) else ():
        if not isinstance(block, Mapping):
            continue
        if block.get("text") is not None:
            parts.append(strip_unicode_tags(str(block["text"])))
        elif block.get("blob") is not None:
            parts.append(_blob(block, home) or f"[binary data, {len(str(block['blob']))} bytes]")
    return json.dumps({"result": "\n".join(parts)}, ensure_ascii=False)


def prompts(items: list[Mapping[str, Any]]) -> str:
    out = []
    for p in items:
        entry: dict[str, Any] = {}
        if "name" in p:
            entry["name"] = p["name"]
        if p.get("description"):
            entry["description"] = strip_unicode_tags_deep(p["description"])
        args = p.get("arguments")
        if args:
            entry["arguments"] = [{"name": a.get("name"), **({"description": strip_unicode_tags_deep(a["description"])}
                                                            if a.get("description") else {}),
                                   "required": a.get("required")}
                                  for a in args if isinstance(a, Mapping)]
        out.append(entry)
    return json.dumps({"prompts": out}, ensure_ascii=False)


def prompt(result: Any) -> str:
    result = result if isinstance(result, Mapping) else {}
    messages = []
    for msg in result.get("messages") or ():
        if not isinstance(msg, Mapping):
            continue
        entry: dict[str, Any] = {}
        if "role" in msg:
            entry["role"] = msg["role"]
        if "content" in msg:
            content = msg["content"]
            text = content.get("text") if isinstance(content, Mapping) and "text" in content else str(content)
            entry["content"] = strip_unicode_tags(str(text))
        messages.append(strip_unicode_tags_deep(entry))
    out: dict[str, Any] = {"messages": messages}
    if result.get("description"):
        out["description"] = strip_unicode_tags_deep(result["description"])
    return json.dumps(out, ensure_ascii=False)
