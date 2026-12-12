"""A current main store can be inspected without installing the gateway's lazy tables."""

from pathlib import Path

from tests.differential.baseline import requires_baseline, run_baseline
from tests.integration.test_cli_session_reads import run

from hermes.store.sessions import inspect_history

MAIN = """
import json, os
from pathlib import Path
from persistence_assembly import open_persistence, profile_scope
from persistence.conversation.messages import NewMessage
from persistence.conversation.sessions import NewSession
with open_persistence(profile_scope(home=Path(os.environ["HERMES_HOME"]))) as store:
    store.sessions.create(NewSession(session_id="sampleone", source="cli"))
    store.messages.append("sampleone", NewMessage("user", "Original prompt", 1780000001))
    store.messages.append("sampleone", NewMessage("assistant", "A first answer", 1780000002))
    print(json.dumps(store.sessions.summary("sampleone").preview))
"""


@requires_baseline
def test_status_and_list_read_main_in_place_without_migration_or_backup(tmp_path: Path) -> None:
    preview = run_baseline(MAIN, {}, home=str(tmp_path))
    path = tmp_path / "state.db"
    before = path.read_bytes()
    with inspect_history(tmp_path) as reader:
        assert reader is not None and reader.db.path == path
        assert reader.message_total() == 2
    status = run(tmp_path, "status")
    assert status.returncode == 0, status.stderr
    listed = run(tmp_path, "sessions", "list")
    assert listed.returncode == 0, listed.stderr
    assert preview == "Original prompt" and preview in listed.stdout
    assert path.read_bytes() == before
    assert not (tmp_path / "backups").exists()
    assert not (tmp_path / "state.db.upgrade.lock").exists()
