"""A group submission publishes all selected files and the discussion in one transaction."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from hermes.store import open_state
from hermes.store import room_files
from hermes.store.rooms import Discussion, GroupMember, Refused, RoomBook, RoomId

ROOM = RoomId("design")
SEATS = (GroupMember("default", "dawn", "Dawn"), GroupMember("eve", "dusk", "Eve"))
AUTHORITY = "install:" + "a" * 32


def test_file_only_retry_starts_one_discussion_and_freezes_member_access(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        group = book.create(ROOM, "Design", SEATS)
        args = (ROOM, group.epoch, group.revision, "receipt", "")
        draft = room_files.RoomFile("1" * 32, "draft.txt", "text/plain", b"hello")

        def post(_: int) -> tuple[int, bool]:
            with closing(open_state(tmp_path)) as peer:
                return RoomBook(peer, "uid:8", AUTHORITY).post(*args, files=(draft,))

        with ThreadPoolExecutor(max_workers=4) as pool:
            assert sorted(pool.map(post, range(4))) == [(1, False)] + [(1, True)] * 3
        _, (event,), pending = book.history(ROOM, 0, 0)
        assert pending == (event.event_id,)
        assert event.text == ""
        entry, = event.attachments
        file = book.attachment(ROOM, group.epoch, event.event_id, entry.attachment_id)
        assert file.entry.name == draft.name and file.path.read_bytes() == draft.data
        with pytest.raises(Refused):
            book.post(*args, files=(replace(draft, data=b"HELLO"),))
        with pytest.raises(Refused):
            book.post(*args, files=(replace(draft, id="2" * 32),))
        turn = book.next_turn(ROOM)
        assert isinstance(turn, Discussion)
        book.post(ROOM, group.epoch, group.revision, "next", "New question")
        assert book.member_attachment(turn, event, entry) == file
        db.write(lambda conn: conn.execute("UPDATE hosted_room_attachments SET recipient_member_ids_json='[]'"))
        with pytest.raises(Refused):
            book.member_attachment(turn, event, entry)
        assert book.attachment(ROOM, group.epoch, event.event_id, entry.attachment_id) == file
        db.write(lambda conn: conn.execute("UPDATE hosted_room_attachments SET viewer_access=0,"
                                           """recipient_member_ids_json='["default","eve"]'"""))
        with pytest.raises(Refused):
            book.attachment(ROOM, group.epoch, event.event_id, entry.attachment_id)
        assert book.member_attachment(turn, event, entry) == file
        assert book.finish(turn, cancelled=True)
        with pytest.raises(Refused):
            book.member_attachment(turn, event, entry)


def test_failed_second_write_publishes_nothing_and_retry_reuses_identical_bytes(tmp_path: Path, monkeypatch) -> None:
    from hermes.core import fs

    with closing(open_state(tmp_path)) as db:
        book = RoomBook(db, "uid:8", AUTHORITY)
        group = book.create(ROOM, "Design", SEATS)
        args = (ROOM, group.epoch, group.revision, "receipt", "Both please")
        first = room_files.RoomFile("1" * 32, "one.txt", "text/plain", b"one")
        second = room_files.RoomFile("2" * 32, "two.txt", "text/plain", b"two")
        original = fs.atomic_write

        def interrupt(path, data, **options):
            if data == second.data:
                raise OSError("disk full")
            return original(path, data, **options)

        with monkeypatch.context() as patch:
            patch.setattr(fs, "atomic_write", interrupt)
            with pytest.raises(Refused):
                book.post(*args, files=(first, second))
        assert book.history(ROOM, 0, 0)[1:] == ((), ())
        blobs = tmp_path / "hosted-room-attachments" / "blobs"
        assert list(blobs.iterdir()) == []
        assert book.post(*args, files=(first, second)) == (1, False)
        assert book.post(ROOM, group.epoch, group.revision, "new", "", files=(first,)) == (2, False)
        assert len(list(blobs.iterdir())) == 2
        counts = db.read(lambda conn: conn.execute("SELECT ref_count FROM hosted_room_attachment_blobs"))
        assert sorted(row[0] for row in counts) == [1, 2]
