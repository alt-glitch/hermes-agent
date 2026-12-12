"""Connector attachments. File parameters are paths locally and descriptors only on the wire.
A presigned transfer uses a separate public-address client without the gateway credential.
"""

import mimetypes
import os
import re
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import unquote

from hermes.core import layout
from hermes.core.home import binding
from hermes.core.json import JsonObject, JsonValue, as_object, as_str
from hermes.core.media_delivery import Policy
from hermes.core.paths import expand_user
from hermes.tools.connectors.gateway import Client, Failure, link
from hermes.tools.exec import TerminalPolicy, policy
from hermes.tools.net import Http, HttpError, TooLarge, UrlPolicy

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext

UPLOAD_LIMIT = 20 * 1024 * 1024
DOWNLOAD_LIMIT = 50 * 1024 * 1024
_UNSAFE = re.compile(r'[\x00-\x1f\x7f<>:"|?*\\/]')
_HEADER = re.compile(r"(?:content-type|content-md5|x-(?:amz|goog|ms)-[a-z0-9-]+)", re.I | re.ASCII)
_DENIED = "The file-sending policy does not allow this file to leave the machine."
_MISSING = "The attachment must be an existing, readable, nonempty local file."
type Location = tuple[str | None, ...]  # None denotes each item of an array, including arrays below other items.


def _schema(node: JsonValue) -> JsonValue:
    if isinstance(node, list):
        return [_schema(child) for child in node]
    if not isinstance(node, dict):
        return node
    if node.get("file_uploadable") is True:
        desc = as_str(node.get("description")) or ""
        return {"type": "string", "description": f"{desc} Pass a local file path.".strip()}
    return {key: _schema(child) for key, child in node.items()}


def _pointer(root: JsonObject, ref: str) -> JsonValue:
    target: JsonValue = root
    for segment in unquote(ref[2:]).split("/"):
        key = segment.replace("~1", "/").replace("~0", "~")
        if isinstance(target, dict):
            target = target.get(key)
        elif isinstance(target, list) and key.isdecimal() and len(key) < 8 and int(key) < len(target):
            target = target[int(key)]
        else:
            return None
    return target


def _locations(root: JsonObject, node: JsonValue, at: Location, seen: frozenset[str]) -> Iterator[Location]:
    if not isinstance(node, dict):
        return
    if node.get("file_uploadable") is True:
        yield at
        return
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/") and ref not in seen:
        yield from _locations(root, _pointer(root, ref), at, seen | {ref})
    for field in ("anyOf", "oneOf", "allOf"):
        if isinstance(branches := node.get(field), list):
            for branch in branches:
                yield from _locations(root, branch, at, seen)
    for key, child in (as_object(node.get("properties")) or {}).items():
        yield from _locations(root, child, (*at, key), seen)
    yield from _locations(root, node.get("items"), (*at, None), seen)


def parameters(schema: JsonObject) -> tuple[JsonObject, tuple[Location, ...]]:
    shown = as_object(_schema(schema))
    if shown == schema:
        return schema, ()
    return shown or {}, tuple(dict.fromkeys(_locations(schema, schema, (), frozenset())))


def _docker(raw: str, ctx: ToolContext, terminal: TerminalPolicy) -> Path | None:
    """Only explicit binds and Hermes' own persistent mounts have a host representation."""
    mounts: dict[PurePosixPath, Path | None] = {}
    workspace = PurePosixPath("/workspace")
    if terminal.container_persistent and not terminal.docker_run_as_host_user:
        base = ctx.home / "sandboxes/docker/default"
        mounts[PurePosixPath("/root")] = base / "home"
        mounts[workspace] = base / "workspace"
    if terminal.docker_mount_cwd_to_workspace:
        mounts[workspace] = ctx.cwd
    for spec in terminal.docker_volumes:
        source, _, rest = spec.partition(":")
        if not rest:
            continue
        target = PurePosixPath(rest.partition(":")[0])
        local = Path(expand_user(source, ctx.environ))
        if target.is_absolute():
            mounts[target] = local if local.is_absolute() else None
    cwd = workspace if terminal.docker_mount_cwd_to_workspace else PurePosixPath(terminal.cwd or "/root")
    path = PurePosixPath("/root", raw[2:]) if raw.startswith("~/") else cwd / raw
    if ".." in path.parts:
        return None
    for target in sorted(mounts, key=lambda p: len(p.parts), reverse=True):
        if path.is_relative_to(target):
            if (root := mounts[target]) is None:
                return None
            candidate = root.joinpath(*path.relative_to(target).parts)
            return candidate if candidate.resolve().is_relative_to(root.resolve()) else None
    return None


@dataclass(frozen=True, slots=True)
class _File:
    path: Path
    identity: os.stat_result

    @classmethod
    def inspect(cls, raw: str, ctx: ToolContext, rule: Policy) -> _File:
        try:
            terminal = policy(ctx.config, ctx.environ)
            if terminal.backend == "docker":
                candidate = _docker(raw, ctx, terminal)
            elif terminal.backend == "local":
                candidate = ctx.cwd / expand_user(raw, ctx.environ)
            else:
                candidate = None
            if candidate is None or raw.startswith(("\\\\", "//", "\\??\\")) or "GLOBALROOT" in raw.upper():
                raise Failure(_DENIED, code="FILE_NOT_ALLOWED")
            path = rule.resolve(str(candidate), ctx.home)
            if path is None:
                if not candidate.is_file():
                    raise Failure(_MISSING, code="FILE_NOT_FOUND")
                raise Failure(_DENIED, code="FILE_NOT_ALLOWED")
            info = path.stat()
        except (OSError, RuntimeError, ValueError) as exc:
            raise Failure(_MISSING, code="FILE_NOT_FOUND") from exc
        if info.st_size > UPLOAD_LIMIT:
            raise Failure("Connector file inputs are limited to 20 MiB.", code="FILE_TOO_LARGE")
        if not info.st_size:
            raise Failure(_MISSING, code="FILE_NOT_FOUND")
        return cls(path, info)

    def _check(self, current: os.stat_result) -> None:
        before = self.identity
        if (not os.path.samestat(before, current) or before.st_size != current.st_size
                or before.st_mtime_ns != current.st_mtime_ns or before.st_ctime_ns != current.st_ctime_ns):
            raise Failure("The attachment changed before upload.", code="FILE_NOT_ALLOWED")

    def read(self) -> bytes:
        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(self.path, flags), "rb") as stream:
                self._check(os.fstat(stream.fileno()))
                data = stream.read(UPLOAD_LIMIT + 1)
                self._check(os.fstat(stream.fileno()))
        except OSError as exc:
            raise Failure(_MISSING, code="FILE_NOT_FOUND") from exc
        if len(data) != self.identity.st_size:
            raise Failure("The attachment changed before upload.", code="FILE_NOT_ALLOWED")
        return data


def _files(value: JsonValue, at: Location) -> Iterator[str]:
    if not at:
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict) and "s3key" in value:
            raise Failure("File inputs require a local path.", code="FILE_NOT_ALLOWED")
    elif at[0] is None and isinstance(value, list):
        for item in value:
            yield from _files(item, at[1:])
    elif at[0] is not None and isinstance(value, dict):
        yield from _files(value.get(at[0]), at[1:])


def _replace(value: JsonValue, at: Location, staged: dict[str, JsonObject]) -> JsonValue:
    if not at:
        return staged[value] if isinstance(value, str) else value
    key = at[0]
    if key is None and isinstance(value, list):
        return [_replace(item, at[1:], staged) for item in value]
    if key is not None and isinstance(value, dict) and key in value:
        value[key] = _replace(value[key], at[1:], staged)
    return value


def _storage(ctx: ToolContext) -> Http:
    return Http(ctx.environ, policy=UrlPolicy(), cancel=ctx.cancel, timeout=90)


def _upload(client: Client, ctx: ToolContext, app: str, tool: str, file: _File) -> JsonObject:
    data = file.read()
    name = file.path.name[-255:]
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    reply = client.request("POST", "/files/upload", {"toolkit": app, "tool": tool, "filename": name,
                                                     "mimetype": mime, "size": len(data)})
    url = link(reply.get("uploadUrl"))
    descriptor = as_object(reply.get("descriptor"))
    fields = as_object(reply.get("headers", {}))
    invalid = Failure("The connector gateway did not supply a valid upload.", code="FILE_UPLOAD_FAILED")
    if (not url or not descriptor or fields is None or descriptor.get("name") != name
            or descriptor.get("mimetype") != mime or not as_str(descriptor.get("s3key"))):
        raise invalid
    headers: dict[str, str] = {}
    for key, value in fields.items():
        if not _HEADER.fullmatch(key) or not isinstance(value, str) or not value.isascii() or not value.isprintable():
            raise invalid
        headers[key] = value
    ctx.cancel.check()
    try:
        _storage(ctx).request("PUT", url, body=data, headers=headers, redirects=0, max_bytes=65536)
    except (HTTPException, HttpError, TooLarge, OSError, ValueError) as exc:
        raise Failure("The connector file upload failed.", code="FILE_UPLOAD_FAILED") from exc
    return {key: descriptor[key] for key in ("name", "mimetype", "s3key")}


def stage(client: Client, ctx: ToolContext, app: str, tool: str, arguments: JsonValue,
          locations: tuple[Location, ...]) -> JsonValue:
    """Validate the entire set locally before staging anything. Work on the dispatch's own JSON copy."""
    if not locations:
        return arguments
    scope = binding().scope
    if scope is not None and not scope.is_local:
        raise Failure(_DENIED, code="FILE_NOT_ALLOWED")
    rule = Policy.parse(ctx.config.data.get("gateway"), ctx.environ)
    pending = {raw: _File.inspect(raw, ctx, rule) for at in locations for raw in _files(arguments, at)}
    staged = {}
    for raw, file in pending.items():
        ctx.cancel.check()
        staged[raw] = _upload(client, ctx, app, tool, file)
    for at in locations:
        arguments = _replace(arguments, at, staged)
    return arguments


def _publish(ctx: ToolContext, name: str, data: bytes) -> Path:
    """A closed, owner-only temporary file becomes visible at a new name. Never replace a user's file."""
    ctx.cancel.check()
    folder = ctx.home / layout.CONNECTOR_DOWNLOADS
    if folder.resolve() != ctx.home.path.resolve() / layout.CONNECTOR_DOWNLOADS:
        raise ValueError("download directory is a link")
    ctx.home.mkdir(layout.CONNECTOR_DOWNLOADS)
    base = re.split(r"[\\/]", name)[-1]
    safe = _UNSAFE.sub("_", base).strip().strip(".").encode()[-150:].decode("utf-8", errors="ignore") or "file"
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    with tempfile.NamedTemporaryFile(dir=folder, prefix=".partial-", delete_on_close=False) as tmp:
        tmp.write(data)
        tmp.close()
        for index in range(1000):
            ctx.cancel.check()
            suffix = f"-{index}" if index else ""
            target = folder / f"{stamp}{suffix}-{safe}"
            try:
                os.link(tmp.name, target)
            except FileExistsError:
                continue
            return target
        raise FileExistsError


def save(ctx: ToolContext, data: JsonValue) -> JsonValue:
    """Presigned URLs, their expiry and internal storage keys stay out of the transcript."""
    if isinstance(data, list):
        return [save(ctx, item) for item in data]
    if not isinstance(data, dict):
        return data
    name, mime = as_str(data.get("name")), as_str(data.get("mimetype"))
    if name is None or mime is None or "url" not in data:
        return {k: save(ctx, item) for k, item in data.items() if k != "s3key"}
    file: JsonObject = {"name": name, "mimetype": mime}
    scope = binding().scope
    url = link(data.get("url"))
    try:
        if not url or (scope is not None and not scope.is_local):
            raise ValueError("download unavailable")
        ctx.cancel.check()
        reply = _storage(ctx).request("GET", url, redirects=0, max_bytes=DOWNLOAD_LIMIT)
        declared = reply.headers.get("content-length")
        if declared is not None and int(declared) != len(reply.body):
            raise ValueError("incomplete download")
        file["path"] = str(_publish(ctx, name, reply.body))
    except (HTTPException, HttpError, TooLarge, OSError, ValueError):
        file["error"] = "The connector file could not be downloaded."
    return file
