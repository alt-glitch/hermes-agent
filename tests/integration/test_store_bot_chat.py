"""The chat in a profile's roster must survive independent writers, side chats and old reapers."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from hermes.gateway import bots
from hermes.store import bot_chat, open_state
from hermes.store.catalog import Catalog
from hermes.store.queries import SessionQuery, query


def test_desktop_and_cron_open_the_same_conversation(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as desktop, closing(open_state(tmp_path)) as cron:
        assert bots.find(cron) is None
        with ThreadPoolExecutor(max_workers=2) as pool:
            delivery = pool.submit(bots.ensure, cron)
            opened = bot_chat.ensure(desktop, source="desktop")
            assert opened.root == delivery.result()
        assert desktop.read(lambda conn: query(conn, SessionQuery()).rows) == ()
        desktop.write(lambda conn: conn.execute(
            "INSERT INTO sessions(id, source, started_at, title) VALUES ('side', 'desktop', 4200000000, 'Bot Chat 2')"))
    with closing(open_state(tmp_path)) as reopened:
        assert bots.find(reopened) == opened.root
        assert bot_chat.ensure(reopened, source="desktop") == bot_chat.Opened(opened.root, created=False)
        assert [row.session.id for row in reopened.read(lambda conn: query(conn, SessionQuery()).rows)] == ["side"]


@pytest.mark.parametrize(("automatic", "reason", "retired"), [
    (False, "ws_orphan_reap", False),
    (False, "agent_close", False),
    (False, "startup_orphan_reap", False),
    (True, None, False),
    (False, None, True),
])
def test_reopen_an_archived_legacy_lineage(tmp_path: Path, automatic: bool, reason: str | None, retired: bool) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(lambda conn: conn.executemany(
            "INSERT INTO sessions(id, source, parent_session_id, started_at, title, archived, auto_archived,"
            " hidden, end_reason, ended_at) VALUES (?, 'desktop', ?, ?, ?, 1, ?, 1, ?, 100)",
            [("first", None, 1, "Bot Chat", int(automatic), "compression"),
             ("last", "first", 2, None, int(automatic), reason)]))
        assert bots.find(db) == (None if retired else "first")
        opened = bot_chat.ensure(db, source="desktop")
        assert opened.created == retired
        assert (opened.root == "first") != retired
        original = Catalog(db).get("first")
        assert original is not None and original.tip == "last"
        assert original.archived == retired
        assert original.title == (None if retired else "Bot Chat")
        assert bots.ensure(db) == opened.root
