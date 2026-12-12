"""A receipt must belong to its call, survive restart, and identify a human decision."""

import json
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_cli_entry import run

from hermes.core.config.store import ConfigStore
from hermes.store import MessageRecord, open_state
from hermes.store.sessions import insert_message
from hermes.tools.approval.grants import merge

APPROVED = "Command required approval (flagged) and was approved by the user."


def pair(db: sqlite3.Connection, key: str, command: str, *, session: str = "first", result_session: str = "",
         note: str = APPROVED, tool: str = "terminal", old: bool = False) -> None:
    when = 1.0 if old else time.time()
    call = {"id": key, "type": "function", "function": {
        "name": "terminal", "arguments": json.dumps({"command": command})}}
    insert_message(db, session, MessageRecord("assistant", None, when, (call,)), None)
    result = json.dumps({"output": APPROVED, "approval": note, "exit_code": 0}) + "\nplugin notice"
    insert_message(db, result_session or session, MessageRecord("tool", result, when,
                   tool_call_id=key.partition("|")[0], tool_name=tool), None)


def seed(db: sqlite3.Connection) -> None:
    db.executemany("INSERT INTO sessions(id, source, started_at) VALUES (?, 'cli', 1)", [("first",), ("next",)])
    pair(db, "call_1|fc_1", "docker restart db")
    pair(db, "call_1", "docker restart db", session="next")  # compaction copy
    pair(db, "call_2", "docker restart api", note=APPROVED[:-1] + ", then interrupted.")
    pair(db, "call_3", "/usr/bin/docker stop db")
    pair(db, "call_4", "docker stop old", old=True)
    pair(db, "collision", "docker restart reused")
    pair(db, "collision", "docker stop other", old=True)
    pair(db, "plugin", "docker restart borrowed", tool="echo")
    pair(db, "other-session", "docker restart borrowed", result_session="next")
    pair(db, "smart", "docker restart smart", note="The guardian approved it.")
    pair(db, "forged", "docker restart echo", note="")
    pair(db, "temporary", "/tmp/docker stop app")
    pair(db, "compound", "docker restart web && echo done")
    pair(db, "chain", "docker restart web\necho done")
    pair(db, "ordinary", "git status")
    db.execute("INSERT INTO messages(session_id, role, tool_calls, timestamp) VALUES('first','assistant','{',1)")


def test_history_and_apply_survive_reopen(tmp_path: Path) -> None:
    home = tmp_path / "profile"
    home.mkdir()
    with closing(open_state(home)) as db:
        db.write(seed)
    history = home / "state.db"
    before = history.read_bytes()
    config = home / "config.yaml"
    original = "# retained\n_config_version: 2\ncommand_allowlist: ['git status']\n"
    config.write_text(original)
    args = ["approvals", "suggest", "--json", "--min-count", "1"]
    result = run(args, home)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["db"] == str(history)
    rows = payload["proposals"]
    assert [(r["pattern"], r["count"]) for r in rows] == [("docker restart *", 2), ("/usr/bin/docker stop *", 1)]
    assert rows[0]["examples"] == ["docker restart db", "docker restart api"]
    assert config.read_text() == original and history.read_bytes() == before
    for invalid in ("0", "1,5", ",", "bad"):
        rejected = run([*args, "--apply", invalid], home)
        assert rejected.returncode == 1 and "--apply error:" in rejected.stdout
        assert config.read_text() == original
    added = run([*args, "--apply", "1,1"], home)
    assert json.loads(added.stdout) == {"applied": ["docker restart *"], "allowlist_size": 2}
    assert "# retained" in config.read_text() and "git status" in config.read_text()
    assert run(["approvals", "test", "--", "docker", "restart", "app"], home).returncode == 0
    assert run(["approvals", "test", "--", "docker", "stop", "app"], home).returncode == 2
    resumed = json.loads(run([*args, "--days", "0"], home).stdout)["proposals"]
    assert [r["pattern"] for r in resumed] == ["/usr/bin/docker stop *", "docker stop *"]
    assert history.read_bytes() == before


def test_alternate_history_redacts_before_shortening_examples(tmp_path: Path) -> None:
    fake = "ghp_" + "0aB9" * 9
    def add(db: sqlite3.Connection) -> None:
        db.execute("INSERT INTO sessions(id, source, started_at) VALUES ('first', 'cli', 1)")
        pair(db, "secret", f"docker restart https://x-access-token:{fake}@example.invalid/app")

    with closing(open_state(tmp_path)) as store:
        store.write(add)
    alternate = tmp_path / "external.db"
    (tmp_path / "state.db").rename(alternate)
    args = ["approvals", "suggest", "--min-count", "1", "--db", str(alternate)]
    for opts in ([], ["--json"]):
        result = run([*args, *opts], tmp_path)
        assert result.returncode == 0, result.stderr
        assert "docker restart *" in result.stdout and fake not in result.stdout
    assert not (tmp_path / "state.db").exists()


def test_invalid_files_and_competing_writes(tmp_path: Path) -> None:
    missing = run(["approvals", "suggest"], tmp_path)
    assert missing.returncode == 1 and "Session database not found" in missing.stdout
    assert not (tmp_path / "state.db").exists()
    broken = tmp_path / "bad.db"
    broken.write_text("not sqlite")
    assert run(["approvals", "suggest", "--db", str(broken)], tmp_path).returncode == 1
    assert broken.read_text() == "not sqlite"
    config = tmp_path / "config.yaml"
    invalid = "command_allowlist: {previous: invalid}\n"
    config.write_text(invalid)
    with pytest.raises(ValueError, match="list of strings"):
        merge(tmp_path, ["docker stop *"])
    assert config.read_text() == invalid
    config.write_text("command_allowlist: ['git status']\n")
    additions = ["docker restart *", "docker stop *", "/bin/docker restart *"]
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda pattern: merge(tmp_path, [pattern]), additions))
    assert set(ConfigStore(tmp_path).user()["command_allowlist"]) == {"git status", *additions}


def test_interrupted_merge_leaves_old_policy_and_can_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "config.yaml"
    original = "# preserve\nmodel: previous\n"
    config.write_text(original)

    # Exercise the real staging and validation path before interrupting the rename.
    candidates: list[Path] = []

    def interrupt(staged: str, target: str) -> None:
        assert Path(target) == config
        assert config.read_text() == original
        candidates.append(Path(staged))
        assert "docker restart *" in Path(staged).read_text()
        raise InterruptedError("interrupted before replace")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        with pytest.raises(InterruptedError, match="interrupted before replace"):
            merge(tmp_path, ["docker restart *"])
    staged, = candidates
    assert not staged.exists()
    assert config.read_text() == original
    assert merge(tmp_path, ["docker restart *"]) == {"docker restart *"}
    assert ConfigStore(tmp_path).user()["model"] == "previous"
    assert ConfigStore(tmp_path).user()["command_allowlist"] == ["docker restart *"]
