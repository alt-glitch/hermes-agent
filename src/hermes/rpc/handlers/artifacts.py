"""One page of a conversation's outputs, including history archived by compaction."""

from typing import TYPE_CHECKING

from hermes.rpc import methods as m
from hermes.rpc.artifacts import ArtifactPage, collect
from hermes.rpc.handlers.sessions import messages
from hermes.rpc.server import Call, Handlers

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.SESSIONS_ARTIFACTS)(artifacts)


def artifacts(call: Call[Services], params: m.ReadMessages) -> ArtifactPage:
    page = messages(call, params)
    return ArtifactPage(items=collect(page.messages), before=page.messages[0].id if page.more else None)
