"""Outputs from old and new chats through Desktop's RPC, on an isolated home."""

import json
from pathlib import Path

from tests.integration.test_rpc_settings import Client

from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state


def test_library_pages_survive_compaction_and_restart(tmp_path: Path) -> None:
    store = SessionStore(open_state(tmp_path))
    store.create(SessionRecord(id="trip", source="desktop", model="m", started_at=1.0, cwd="/work",
                               profile_name="default", user_id=None, system_prompt="p", tool_surface="[]",
                               billing_provider="custom", billing_base_url="http://x"),
                 MessageRecord(role="user", content="MEDIA:/work/private.txt", timestamp=1.0))
    store.append("trip", MessageRecord(role="assistant", content='Saved [a](#media:%2Fwork%2Fnew%20map.png)',
                                      timestamp=2.0))
    store.replace_active("trip", [MessageRecord(role="assistant", summary=True, timestamp=3.0,
                                                 content="MEDIA:/work/summary.txt")], "next", "[]")
    store.append("trip", MessageRecord(role="tool", timestamp=4.0, tool_name="write_file", tool_call_id="a",
                                      content=json.dumps({"files_modified": ["/work/notes.md"]})))
    store.append("trip", MessageRecord(role="assistant", content="Done", timestamp=5.0))
    store.db.close()

    for _ in range(2):
        client = Client(tmp_path)
        try:
            params = {"session": "trip", "limit": 1}
            page = client.ok("sessions.artifacts", params)
            assert page["items"] == [] and page["before"]
            found = []
            while page["before"]:
                page = client.ok("sessions.artifacts", {**params, "before": page["before"]})
                found.extend(page["items"])
            assert [(i["kind"], i["value"], i["label"], i["at"]) for i in found] == [
                ("file", "/work/notes.md", "notes.md", 4),
                ("image", "/work/new map.png", "new map.png", 2),
            ]
            assert client.fails("sessions.artifacts", {"session": "missing"}) == "not_found"
            assert client.fails("sessions.artifacts", {**params, "before": "gone"}) == "not_found"
        finally:
            client.close()
