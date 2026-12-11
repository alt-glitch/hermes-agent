"""GD-04 (inbound dedupe across redeliveries) for Raft, and the wake channel's content-free rule.

GD-04: the bridge delivers wakes at least once; a wake it delivers again carries the same id
(`eventId`, else `attemptId`, `messageId`, `delivery_id`, `wake_id`, `id`, as `main` looked them up in
`plugins/platforms/raft/adapter.py:463`) and must reach the gateway's ledger under the same key, so the
agent is woken once. `main` deduplicated nothing itself and relied on the bridge.

Content-free: a payload holding a content-shaped field at any depth (`text`, `body`, `content`,
`message`, `messages`, `preview`, `snippet`, any case) is refused, so no message body or sender ever
reaches the agent through the wake channel.
"""
from __future__ import annotations

from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway.platforms.raft import has_content, wake

IDS = st.text(alphabet="abc123-:", min_size=1, max_size=10)
KEYS = st.sampled_from(["eventId", "attemptId", "messageId", "delivery_id", "wake_id", "id", "at", "kind"])
CONTENT = ["text", "Body", "CONTENT", "message", "messages", "preview", "snippet", " text "]
LEAVES = st.one_of(st.none(), st.integers(), IDS)
PAYLOADS = st.recursive(st.dictionaries(st.sampled_from(["at", "kind", "meta", *CONTENT]), LEAVES, max_size=3),
                        lambda inner: st.one_of(st.lists(inner, max_size=3),
                                                st.dictionaries(st.sampled_from(["meta", "list", *CONTENT]), inner,
                                                                max_size=3)), max_leaves=8)


@settings(max_examples=1500, deadline=None)
@given(st.dictionaries(KEYS, IDS, min_size=1).filter(lambda d: any(k != "at" and k != "kind" for k in d)))
@example({"eventId": "e1", "messageId": "m1"})
def test_a_wake_delivered_again_has_the_same_key(payload: dict[str, Any]) -> None:
    assert wake(payload, "default").dedupe_key == wake(dict(payload), "default").dedupe_key


def _holds_content(value: Any) -> bool:
    if isinstance(value, dict):
        return any(k.strip().lower() in {"text", "body", "content", "message", "messages", "preview", "snippet"}
                   or _holds_content(v) for k, v in value.items())
    return isinstance(value, list) and any(_holds_content(v) for v in value)


@settings(max_examples=1500, deadline=None)
@given(PAYLOADS)
@example({"meta": [{"deep": {"Body": None}}]})
def test_content_anywhere_is_refused(payload: Any) -> None:
    assert has_content(payload) == _holds_content(payload)
