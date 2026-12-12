"""One page of a conversation's outputs, including history archived by compaction."""

from typing import TYPE_CHECKING

from hermes.rpc import methods as m
from hermes.rpc.artifacts import ArtifactFile, ArtifactPage, ReadArtifact, collect
from hermes.rpc.handlers.records import message_of
from hermes.rpc.handlers.sessions import messages
from hermes.rpc.server import Call, Fail, Handlers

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
    from hermes.rpc.artifact_files import read

    catalog = call.services.catalog
    session = catalog.get(params.session)
    message = catalog.visible_message(params.session, params.message)
    if session and message:
        for item in collect((message_of(message),)):
            if item.identity == params.identity and item.kind != "link":
                try:
                    return read(call.services.home, session.cwd, item.value, thumbnail=params.thumbnail)
                except (OSError, RuntimeError, ValueError):
                    break
    raise Fail("not_found", "This file is no longer available in this conversation.")
