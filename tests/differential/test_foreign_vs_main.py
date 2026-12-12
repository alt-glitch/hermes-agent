"""The old and new importers share an on-disk identity and recognize each other's copies."""

import os
from contextlib import closing
from pathlib import Path

import pytest
from tests.differential.baseline import requires_baseline, run_baseline
from tests.integration.test_rpc_foreign import IMPORT, LIST, PREVIEW, claude, codex
from tests.integration.test_rpc_settings import Client

BASELINE = """
import json, os, sys
from pathlib import Path
from hermes_cli.foreign_sessions_browser import list_foreign_sessions, import_browser_session, preview_foreign_session
from persistence_assembly import open_persistence, profile_scope
root = Path(json.load(sys.stdin))
os.environ.update(CLAUDE_CONFIG_DIR=str(root/"claude-home"), CODEX_HOME=str(root/"codex-home"))
with open_persistence(profile_scope(home=root/".hermes")) as db:
    result={}
    for row in list_foreign_sessions()["sessions"]:
        existing = preview_foreign_session(row["id"], db, persistence=db)
        existing.pop("cwd")
        copy = import_browser_session(row["id"], db, "default", persistence=db)
        result[row["source"]] = [row["title"], existing, copy]
    print(json.dumps(result))
"""


@requires_baseline
def test_snapshot_interoperability(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-home"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    claude(tmp_path)
    codex(tmp_path, turns=32)
    with closing(Client(home)) as client:
        sessions = {row["source"]: row for row in client.ok(LIST)["sessions"]}
        refs = {source: {"handle": row["handle"]} for source, row in sessions.items()}
        before = {source: client.ok(PREVIEW, ref) for source, ref in refs.items()}
        first = client.ok(IMPORT, refs["claude"])
    seen = run_baseline(BASELINE, str(tmp_path), home=os.fspath(home))
    for source, (title, preview, copy) in seen.items():
        assert title == sessions[source]["title"]
        assert preview == {**before[source], "already_imported": first["session"] if source == "claude" else None}
        assert copy["already_imported"] == (source == "claude")
    with closing(Client(home)) as client:
        for source, ref in refs.items():
            sid = seen[source][2]["session_id"]
            assert client.ok(PREVIEW, ref)["already_imported"] == sid
            assert client.ok(IMPORT, ref) == {"session": sid, "already_imported": True}
        assert len(client.ok("sessions.list")["sessions"]) == 2
