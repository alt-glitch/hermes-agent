"""One page of a conversation's outputs, including history archived by compaction."""

from typing import TYPE_CHECKING

from hermes.rpc import methods as m
from hermes.rpc.artifact_files import read, read_embedded, read_reference, read_upload
from hermes.rpc.artifacts import ArtifactFile, ArtifactPage, ReadArtifact, collect, linked_file, prompt_file
from hermes.rpc.handlers.completion import terminal
from hermes.rpc.handlers.records import message_of
from hermes.rpc.handlers.sessions import messages
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.types import AttachmentPart

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.SESSIONS_ARTIFACTS)(artifacts)
    handlers.add(m.SESSIONS_READ_ARTIFACT)(read_artifact)


def artifacts(call: Call[Services], params: m.ReadMessages) -> ArtifactPage:
    page = messages(call, params)
    return ArtifactPage(items=collect(page.messages), before=page.messages[0].id if page.more else None)


def read_artifact(call: Call[Services], params: ReadArtifact) -> ArtifactFile:
    """The request names a delivery. Only the stored message supplies a path."""
    catalog = call.services.catalog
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
                        return read_upload(call.services.home, part, thumbnail=params.thumbnail)
            elif params.identity.startswith("prompt:"):
                if path := prompt_file(record, params.identity.removeprefix("prompt:")):
                    ctx, selected = terminal(call.services, params.session, session.cwd)
                    return read_reference(ctx, selected, session.cwd, path, thumbnail=params.thumbnail)
            elif params.identity.startswith("reference:"):
                if path := linked_file(record, params.identity.removeprefix("reference:")):
                    ctx, selected = terminal(call.services, params.session, session.cwd)
                    return read_reference(ctx, selected, session.cwd, path, thumbnail=params.thumbnail)
            else:
                for item in collect((record,)):
                    if item.identity == params.identity and item.kind != "link":
                        return read(call.services.home, session.cwd, item.value, thumbnail=params.thumbnail)
        except (OSError, RuntimeError, ValueError):
            pass
    raise Fail("not_found", "This file is no longer available in this conversation.")
