"""A real route store for the GD-03 properties: `state.db` in a temporary home and the gateway's
`Router` over it, so a property judges the conversation a chat resolves to (its session id and
label), not the key string the chat would ask for."""
from __future__ import annotations

import datetime
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from hermes.gateway.inbound.routing import Router, entry, new_session_id, origin
from hermes.gateway.keys import KeyPolicy, session_key
from hermes.gateway.types import ChatRef, Sender
from hermes.store.routes import Routes
from hermes.store.sessions import open_state


@contextmanager
def router(policy: KeyPolicy, profile: str = "default") -> Iterator[Router]:
    with tempfile.TemporaryDirectory(prefix="hermes-routes-") as tmp:
        db = open_state(Path(tmp))
        try:
            yield Router(Routes(db), str(Path(tmp) / "sessions"), profile, policy)
        finally:
            db.close()


def conversations(chats: Sequence[tuple[ChatRef, Sender]], policy: KeyPolicy, profile: str = "default"
                  ) -> list[tuple[str, str]]:
    """(label, session id) each chat resolves to, in order, through one route store."""
    with router(policy, profile) as routes:
        return [(r.key, r.session) for r in (routes.route(chat, sender, "1") for chat, sender in chats)]


def store_as_main(routes: Router, chat: ChatRef, sender: Sender) -> tuple[str, str]:
    """A route as `main` wrote it: its raw label, a session id, and the chat as its origin."""
    key = session_key(chat, sender, routes.policy, routes.profile)
    session = new_session_id()
    routes.routes.put(routes.scope, key, entry(key, session, chat, chat.name,
                                               origin(chat, sender, "1", routes.profile), fresh_reset=False),
                      datetime.datetime.now().timestamp())
    return key, session


def assert_told_apart(identities: Sequence[object], resolved: Sequence[tuple[str, str]]) -> None:
    """Two chats share a conversation (and a label) exactly when their identities are equal."""
    for i, (one, (label_one, session_one)) in enumerate(zip(identities, resolved, strict=True)):
        for other, (label_other, session_other) in zip(identities[i + 1:], resolved[i + 1:], strict=True):
            same = one == other
            assert (session_one == session_other) == same, (one, other, label_one, label_other)
            assert (label_one == label_other) == same, (one, other, label_one, label_other)
