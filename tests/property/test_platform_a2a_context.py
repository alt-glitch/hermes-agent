"""GD-03 (one stored identity per conversation) for A2A: a contextId the server accepts is its own
conversation, with its own session key and its own log file; two different ids never share either.

`main`'s adapter once wrote each context's log under a lossy file name (non `[A-Za-z0-9_-]` characters
dropped), so `ctx/exact` and `ctx-exact`, even from different peers, shared one transcript and one
owner (`apps/docs/.../a2a.md`, "Forwarded agent sessions after the ownership cutover"); it then refused
such ids. The rewrite refuses them the same way (`_wire.file_safe`), and this checks that what it
accepts can never collide.
"""
from __future__ import annotations

from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.a2a.task_store import Logs
from hermes.gateway.platforms.a2a.wire import file_safe
from hermes.gateway.types import ChatRef, ChatType, Sender

IDS = st.text(alphabet="ab-_/.:%é0 ", min_size=1, max_size=8)


def _place(context: str) -> tuple[str, Path]:
    key = session_key(ChatRef("a2a", context, ChatType.DM), Sender("ip:127.0.0.1"), KeyPolicy(), "default")
    return key, Logs(Path("/home/x")).conversation(context)


@settings(max_examples=3000, deadline=None)
@given(IDS, IDS)
@example("ctx/exact", "ctxexact")
@example("ctx-exact", "ctx.exact")
def test_accepted_contexts_never_share_a_conversation(first: str, second: str) -> None:
    if not (file_safe(first) and file_safe(second)) or first == second:
        return
    (key_a, file_a), (key_b, file_b) = _place(first), _place(second)
    assert key_a != key_b and file_a != file_b
    assert file_a.stem == first and file_b.stem == second
