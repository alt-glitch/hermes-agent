"""Cron's targets that are not chats (`bot-chat`, `bot-chat:<profile>`, `inbox`, `room:<id>`, a missing
profile), `main`'s gateway against this tree's, over the same home and jobs with
`tests/e2e/fake_provider.py` as the model of both: what each stored, compared as data.

Ids and clocks differ between two runs, so each side's rows are reduced to what a user sees and what
the next reader of the files relies on: the Bot Chat (its title, flags and rows), the Inbox marker
and the unread mark, the room's log event (its id and thread recomputed from the run's execution id),
and each run's delivery outcome. Known, intended differences are named in `NORMALIZED` and listed in
`contracts/intended/REASONS.md`. Skipped unless `HERMES_BASELINE` is set.
"""
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from baseline import requires_baseline

sys.path.insert(0, str(Path(__file__).resolve().parent))
import main_bots

DELIVERS = ["bot-chat", "bot-chat:work", "inbox", "room", "bot-chat:ghost"]
REPLIES = ["Report: all quiet."] * 8
NORMALIZED = {
    "room.activity": "main's room driver settles the post's round with its own event; the driver is not this slice",
    "sessions.source": "main keeps a minted Bot Chat as source `local`, created_source `cli`; the rewrite as "
                       "`cli`/`cli`",
    "last_delivery_error": "the reason a missing profile fails is worded by each (both: delivery failed)",
}


def _settled(data: dict[str, Any]) -> bool:
    if not main_bots._all_ran(data):
        return False
    profiles = [data.get("default"), data.get("work")]
    answered = [p for p in profiles if p and any(s["title"] == "Bot Chat" and [m["role"] for m in s["messages"]]
                                                 == ["user", "assistant"] for s in p["sessions"])]
    return len(answered) == 2


def _reduce(data: dict[str, Any], home: Path) -> dict[str, Any]:
    jobs = {job["id"]: job for job in data["jobs"]}
    runs = {row["job_id"]: row for row in data["executions"]}
    out: dict[str, Any] = {"runs": {jobs[j]["deliver"]: (runs[j]["status"], runs[j]["delivery_outcome"],
                                                         jobs[j]["last_status"], bool(jobs[j]["last_delivery_error"]))
                                    for j in jobs}}
    for name in ("default", "work"):
        profile = data[name]
        chats = [s for s in profile["sessions"] if s["title"] == "Bot Chat"]
        out[f"{name}.bot_chat"] = [
            {"created_source": s["created_source"], "title_source": s["title_source"], "hidden": s["hidden"],
             "archived": s["archived"], "cwd_is_home": s["cwd"] == str(home.parent / "sandbox" / "home"),
             "rows": [(m["role"], m["content"], m["display_kind"]) for m in s["messages"]]} for s in chats]
        filed = [s for s in profile["sessions"] if "cron_inbox" in json.loads(s["model_config"] or "{}")]
        out[f"{name}.inbox"] = [
            {"source": s["source"], "last_read_at": s["last_read_at"],
             **{k: v for k, v in json.loads(s["model_config"])["cron_inbox"].items() if k != "delivered_at"}}
            for s in filed]
        # The post only: `main`'s room driver answers it with a `room.activity` event (not this slice).
        out[f"{name}.room_events"] = [_event(e, runs) for e in profile["room_events"] if e["kind"] == "message.user"]
    return out


def _event(event: dict[str, Any], runs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    actor = json.loads(event["actor_json"])
    job = actor["id"].split(":", 1)[1]
    digest = hashlib.sha256("\0".join((event["room_id"], job, runs[job]["id"], "False")).encode()).hexdigest()
    payload = json.loads(event["payload_json"])
    return {"seq": event["seq"], "kind": event["kind"], "actor_json": event["actor_json"],
            "authority_epoch": event["authority_epoch"],
            "id_is_the_runs": event["event_id"] == f"cron-post:{digest[:40]}",
            "payload": {**payload, "thread_id": None},
            "thread_is_the_runs": payload["thread_id"] == f"cron-{digest[:24]}"}


def _run(out: Path, *, rewrite: bool) -> dict[str, Any]:
    wanted = [f"room:{main_bots.ROOM_ID}" if d == "room" else d for d in DELIVERS]
    data = main_bots.run(out, wanted, REPLIES, _settled, rewrite=rewrite)
    return _reduce(data, out / "home")


@requires_baseline
def test_non_chat_targets_store_what_main_stores(tmp_path: Path) -> None:
    ours, theirs = _run(tmp_path / "rewrite", rewrite=True), _run(tmp_path / "main", rewrite=False)
    (tmp_path / "reduced.json").write_text(json.dumps({"main": theirs, "rewrite": ours}, indent=2))
    assert ours == theirs


_PUBLISH = r"""
import json, sys
from persistence_assembly import open_persistence, profile_scope
room, authority = json.load(sys.stdin)
with open_persistence(profile_scope()) as store:
    files = store.hosted_room_attachments
    target = dict(placement="profile", room_id=room)
    meta = files.put(**target, upload_id="upload", kind="file", name="weekly.txt",
                     mime="text/plain", data=b"review notes", now=100.0)
    entry = {key: meta[key] for key in ("attachment_id", "kind", "name", "size", "mime")}
    files.commit_message_with_receipt(**target, event_id="memo", manifest=[entry],
                                      recipient_member_ids=["host"], viewer_access=True, hold_until_event=True,
                                      now=110.0)
    origin = dict(**target, event_id="memo", authority_gateway_id=authority, authority_epoch=1)
    store.hosted_rooms.append_event(**origin, kind="message.user", actor={"kind":"user","id":"uid:1000"},
                                   payload={"text":"", "thread_id":"memo", "attachments":[entry]}, now=120.0)
    receipt = files.read_viewer(**origin, attachment_id=entry["attachment_id"], now=140.0)
    print(json.dumps([entry, receipt.data.decode()]))
"""


@requires_baseline
def test_viewer_recovers_file_only_group_post_written_by_main(tmp_path: Path) -> None:
    import base64
    from contextlib import closing
    from dataclasses import asdict

    import pytest

    from hermes.rpc.artifact_files import download_verified
    from hermes.rpc.server import Fail
    from hermes.store import open_state
    from hermes.store.rooms import Refused, RoomBook, RoomId

    home = tmp_path / "group"
    home.mkdir()
    main_bots.rewrite_room(home)
    room = RoomId(main_bots.ROOM_ID)
    authority = "install:" + (home / "install_id").read_text().strip()
    entry, expected = main_bots.main_python(main_bots.env_for(home, tmp_path / "sandbox"), _PUBLISH,
                                            [room, authority])
    with closing(open_state(home)) as db:
        book = RoomBook(db, "uid:1000", authority)
        group, (post,), _ = book.history(room, 0, 0)
        assert post.text == ""
        assert [asdict(item) for item in post.attachments] == [entry]
        ident = entry["attachment_id"]
        blob = book.attachment(room, group.epoch, post.event_id, ident)
        assert blob.path.read_bytes() == expected.encode() == b"review notes"
        chunk = download_verified(blob.path, blob.entry.size, blob.sha256, 0)
        assert base64.b64decode(chunk.data) == expected.encode()
        with pytest.raises(Refused):
            RoomBook(db, "uid:1001", authority).attachment(room, group.epoch, post.event_id, ident)
        with pytest.raises(Refused):
            book.attachment(room, group.epoch + 1, post.event_id, ident)
        with pytest.raises(Refused):
            book.attachment(room, group.epoch, "unrelated", ident)
        db.write(lambda conn: conn.execute("UPDATE hosted_room_events SET payload_json='{}' WHERE event_id='memo'"))
        with pytest.raises(Refused):
            book.attachment(room, group.epoch, post.event_id, ident)
        blob.path.write_bytes(b"x" * blob.entry.size)
        with pytest.raises(Fail, match="changed"):
            download_verified(blob.path, blob.entry.size, blob.sha256, 0)
