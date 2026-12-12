"""One page of a conversation's outputs, including history archived by compaction."""

from dataclasses import replace
from typing import TYPE_CHECKING

from hermes.core.home import Home
from hermes.rpc import methods as m
from hermes.rpc.artifact_files import artifact_source, read, read_embedded, read_reference, read_upload
from hermes.rpc.artifacts import (
    ArtifactFile,
    ArtifactPage,
    ArtifactSource,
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
    handlers.add(m.SESSIONS_ARTIFACTS)(artifacts)
    handlers.add(m.SESSIONS_READ_ARTIFACT)(read_artifact)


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


def read_artifact(call: Call[Services], params: ReadArtifact) -> ArtifactFile:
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
                                return read_embedded(value, thumbnail=params.thumbnail)
                        return read_upload(home, part, thumbnail=params.thumbnail)
            elif params.identity.startswith("prompt:"):
                if path := prompt_file(record, params.identity.removeprefix("prompt:")):
                    ctx, selected = terminal(call.services, session, home=home)
                    return read_reference(ctx, selected, session.cwd, path, thumbnail=params.thumbnail)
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
                    if source == "profile":
                        return read(ctx.home, None, path, thumbnail=params.thumbnail)
                    return read_reference(ctx, selected, session.cwd, path, thumbnail=params.thumbnail,
                                          source=source.token if isinstance(source, TerminalSource) else None)
        except (OSError, RuntimeError, ValueError):
            pass
    raise Fail("not_found", "This file is no longer available in this conversation.")
