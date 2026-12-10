"""An ACP prompt (a list of content blocks) as the text of the user's message.

Text blocks are the message. A `resource_link` to a local file and an embedded `resource` are
inlined under the header the model has always seen (`[Attached file: NAME]`, `URI: ...`), capped
at 512 KiB. Images are refused: `initialize` does not advertise them, because `turn.send` carries
no image yet and a dropped image would be a silent loss.
"""
from __future__ import annotations

import base64
import binascii
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urlparse

MAX_RESOURCE_BYTES = 512 * 1024
_TEXT_MIMES = frozenset({"application/json", "application/javascript", "application/typescript", "application/xml",
                         "application/x-yaml", "application/yaml", "application/toml", "application/sql"})


class Unsupported(ValueError):
    """A block this build cannot pass to the model."""


def prompt_text(blocks: Any) -> str:
    if not isinstance(blocks, list):
        raise ValueError("prompt must be a list of content blocks")
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        match block.get("type"):
            case "text" if isinstance(block.get("text"), str) and block["text"]:
                parts.append(block["text"])
            case "resource_link":
                parts.extend(_linked(block))
            case "resource":
                parts.extend(_embedded(block.get("resource")))
            case "image" | "audio":
                raise Unsupported(f"{block['type']} prompts are not supported by this build yet")
            case _:
                pass
    return "\n".join(parts)


def _attached(uri: str, body: str, name: str | None = None, title: str | None = None, note: str | None = None) -> str:
    header = f"[Attached file: {_display_name(uri, name, title)}]" + (f" ({note})" if note else "")
    return f"{header}\nURI: {uri}\n\n{body}"


def _display_name(uri: str, name: str | None, title: str | None) -> str:
    name, title = (name or "").strip(), (title or "").strip()
    if name and title and name != title:
        return f"{title} ({name})"
    if name or title:
        return title or name
    parsed = urlparse(uri)
    return PurePosixPath(unquote(parsed.path if parsed.scheme else uri)).name or uri or "resource"


def _linked(block: dict[str, Any]) -> list[str]:
    uri = str(block.get("uri") or "").strip()
    if not uri:
        return []
    name, title, mime = block.get("name"), block.get("title"), block.get("mimeType")
    path = _local_path(uri)
    if path is None:
        return [_attached(uri, "[Resource link only; Hermes cannot read non-file ACP resource URIs directly.]",
                          name, title)]
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            data = handle.read(min(size, MAX_RESOURCE_BYTES))
    except OSError as error:
        return [_attached(uri, f"[Could not read attached file: {error}]", name, title)]
    text = _decoded(data, mime)
    if text is None:
        return [_attached(uri, f"[Binary file omitted: {size} bytes, mime={mime or 'unknown'}]", name, title)]
    note = f"truncated to {MAX_RESOURCE_BYTES} of {size} bytes" if size > MAX_RESOURCE_BYTES else None
    return [_attached(uri, text, name, title, note)]


def _embedded(resource: Any) -> list[str]:
    if not isinstance(resource, dict):
        return []
    uri, mime = str(resource.get("uri") or ""), resource.get("mimeType")
    if isinstance(resource.get("text"), str):
        return [_attached(uri, resource["text"])]
    if not isinstance(resource.get("blob"), str):
        return []
    try:
        data = base64.b64decode(resource["blob"], validate=True)
    except (binascii.Error, ValueError):
        data = resource["blob"].encode("utf-8", "replace")
    body = _decoded(data[:MAX_RESOURCE_BYTES], mime)
    if body is None:
        body = f"[Binary embedded file omitted: {len(data)} bytes, mime={mime or 'unknown'}]"
    elif len(data) > MAX_RESOURCE_BYTES:
        body += f"\n\n[Truncated to {MAX_RESOURCE_BYTES} of {len(data)} bytes]"
    return [_attached(uri, body)]


def _decoded(data: bytes, mime: Any) -> str | None:
    kind = str(mime or "").split(";", 1)[0].strip().lower()
    if b"\x00" in data and not (kind.startswith("text/") or kind in _TEXT_MIMES):
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _local_path(uri: str) -> Path | None:
    """A `file:` URI or bare path as a local path; a Windows drive path (an editor on Windows
    talking to Hermes in WSL) maps to `/mnt/<drive>/...`. None for any other scheme."""
    raw = uri.strip()
    if len(raw) >= 3 and raw[0].isalpha() and raw[1] == ":" and raw[2] in "/\\":
        raw = "file:///" + raw.replace("\\", "/")
    parsed = urlparse(raw)
    if parsed.scheme and parsed.scheme != "file":
        return None
    if parsed.scheme == "file" and parsed.netloc not in ("", "localhost"):
        return None
    text = unquote(parsed.path) if parsed.scheme else unquote(raw)
    if len(text) >= 3 and text[0] == "/" and text[1].isalpha() and text[2] == ":":
        return Path("/mnt") / text[1].lower() / text[3:].lstrip("/\\").replace("\\", "/")
    return Path(text)
