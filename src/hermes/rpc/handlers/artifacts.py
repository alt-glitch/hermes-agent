"""One page of a conversation's outputs, including history archived by compaction."""

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from hermes.core.home import Home
from hermes.rpc import methods as m
from hermes.rpc.artifact_files import (
    Delivery,
    artifact_source,
    download,
    embedded,
    preview,
    preview_staged,
    reference,
    staged,
)
from hermes.rpc.artifacts import (
    ArtifactChunk,
    ArtifactFile,
    ArtifactPage,
    ArtifactSource,
    DownloadArtifact,
    ReadArtifact,
    TerminalSource,
    collect,
    linked_file,
    prompt_file,
)
from hermes.rpc.handlers.completion import terminal
from hermes.rpc.handlers.profiles import roster_history, roster_home
from hermes.rpc.handlers.records import message_of
from hermes.rpc.handlers.sessions import message_page
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.types import AttachmentPart, Message, ToolResultPart
from hermes.store.catalog import Catalog
from hermes.tools.files.routing import terminal_source

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.ATTACHMENTS_PREVIEW)(preview_attachment)
    handlers.add(m.SESSIONS_ARTIFACTS)(artifacts)
    handlers.add(m.SESSIONS_READ_ARTIFACT)(read_artifact)
    handlers.add(m.SESSIONS_DOWNLOAD_ARTIFACT)(download_artifact)


def _source(home: Home, cwd: str | None, path: str, guest: str | None, message: Message) -> ArtifactSource | None:
    # Re-listing after a terminal change must never promote a known guest
    # edit to a host path, including a path inside the profile output tree.
    if any(edit.path == path and not edit.host_path
           for part in message.parts if isinstance(part, ToolResultPart) for edit in part.edits):
        return TerminalSource(token=guest or "unavailable")
    return artifact_source(home, cwd, path, guest)


def artifacts(call: Call[Services], params: m.ReadArtifacts) -> ArtifactPage:
    home = roster_home(call, params.profile)
    with roster_history(call, home) as db:
        if db is None:
            raise Fail("not_found", "This conversation is unavailable.")
        catalog = Catalog(db)
        page = message_page(catalog, params)
        session = catalog.get(params.session)
    if not session:
        raise Fail("not_found", "This conversation is unavailable.")
    items = collect(page.messages)
    if items:
        guest = terminal_source(*terminal(call.services, session, home=home))
        records = {message.id: message for message in page.messages}
        items = tuple(replace(item, source=_source(home, session.cwd, item.value, guest,
                                                  records[item.message])) for item in items)
    return ArtifactPage(items=items, before=page.messages[0].id if page.more else None)


def preview_attachment(call: Call[Services], params: m.PreviewAttachment) -> ArtifactFile:
    try:
        return preview_staged(call.services.home, params.attachment, params.thumbnail)
    except (OSError, RuntimeError, ValueError):
        raise Fail("not_found", "This attachment is unavailable.") from None


def read_artifact(call: Call[Services], params: ReadArtifact) -> ArtifactFile:
    return _deliver(call, params, lambda file: preview(file, params.thumbnail))


def download_artifact(call: Call[Services], params: DownloadArtifact) -> ArtifactChunk:
    return _deliver(call, params.delivery, lambda file: download(file, params))


def _deliver[T](call: Call[Services], params: ReadArtifact, serve: Callable[[Delivery], T]) -> T:
    """The request names a delivery. Only the stored message supplies a path."""
    home = roster_home(call, params.profile)
    with roster_history(call, home) as db:
        if db is None:
            raise Fail("not_found", "This conversation is unavailable.")
        catalog = Catalog(db)
        session = catalog.get(params.session)
        message = catalog.visible_message(params.session, params.message)
    if session and message:
        record = message_of(message)
        try:
            if record.role == "user" and params.identity.startswith("upload:"):
                for part in record.parts:
                    if isinstance(part, AttachmentPart) and params.identity == "upload:" + part.attachment:
                        for index, value in enumerate(message.images):
                            if part.attachment == f"{message.uid}:{index}":
                                return serve(embedded(value))
                        return serve(staged(home, part))
            elif params.identity.startswith("prompt:"):
                if path := prompt_file(record, params.identity.removeprefix("prompt:")):
                    ctx, selected = terminal(call.services, session, home=home)
                    guest = terminal_source(ctx, selected)
                    source: ArtifactSource | None = TerminalSource(token=guest) if guest else "host"
                    if params.source is not None and params.source != source:
                        raise Fail("conflict", "The terminal changed. Refresh the library.")
                    return serve(reference(ctx, selected, session.cwd, path, source=source))
            else:
                if params.identity.startswith("reference:"):
                    path = linked_file(record, params.identity.removeprefix("reference:"))
                else:
                    path = next((item.value for item in collect((record,))
                                 if item.identity == params.identity and item.kind != "link"), None)
                if path:
                    ctx, selected = terminal(call.services, session, home=home)
                    source = _source(ctx.home, session.cwd, path, terminal_source(ctx, selected), record)
                    if params.source is not None and params.source != source:
                        raise Fail("conflict", "The terminal changed. Refresh the library.")
                    return serve(reference(ctx, selected, session.cwd, path, source=source))
        except (OSError, RuntimeError, ValueError):
            pass
    raise Fail("not_found", "This file is no longer available in this conversation.")
