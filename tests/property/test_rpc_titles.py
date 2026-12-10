"""A conversation's title has an author, and a weaker author never overwrites a stronger one:
derived (from the user's message) < llm (the title model) < user (a rename). `main` keeps this
in `title_source`; its auto-title thread racing a `/title` must never undo the user's name.

The model: after any sequence of derived and model titles and user renames, the stored title is
the newest write whose author was at least as strong as every author before it (a cleared title
lets any author write again). Broken variant (no authority check in `Catalog.auto_title`: the
title model's late answer replaces the user's rename) fails at once: `_refs/tmp/rpc/broken-titles/`.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.store import MessageRecord, SessionRecord, SessionStore, open_state
from hermes.store.catalog import Catalog

RANK = {"derived": 1, "llm": 2, "user": 3}
writes = st.lists(st.tuples(st.sampled_from(("derived", "llm", "user")), st.sampled_from(("", "Alpha", "Beta",
                                                                                           "Gamma"))), max_size=12)


@settings(max_examples=150, deadline=None)
@example([("user", "Mine"), ("llm", "Fake title")])
@given(writes)
def test_a_title_is_never_overwritten_by_a_weaker_author(steps: list[tuple[str, str]]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = SessionStore(open_state(Path(tmp)))
        store.create(SessionRecord(id="s1", source="tui", model="m", started_at=1.0, cwd="/", profile_name="default",
                                   user_id=None, system_prompt="p", tool_surface="[]", billing_provider="custom",
                                   billing_base_url="http://x"),
                     MessageRecord(role="user", content="hello", timestamp=1.0))
        catalog = Catalog(store.db)
        title: str | None = None
        author: str | None = None
        for source, text in steps:
            if source == "user":
                catalog.update("s1", title=text)
                title, author = (text, "user") if text else (None, None)
            elif text:
                catalog.auto_title("s1", text, source)  # type: ignore[arg-type]
                if title is None or RANK[author or "user"] < RANK[source]:
                    title, author = text, source
            row = catalog.get("s1")
            assert row is not None and (row.title, row.title_source) == (title, author)
        store.db.close()
