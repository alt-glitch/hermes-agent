"""On Windows, ``~\\`` and ``~/`` in a file-tool path name the same file in the profile home: the
write lands there, the guards judged that path, and a read through the other separator sees it."""

import json
import uuid

import pytest

from tools import file_tools


@pytest.mark.platforms("windows")
def test_backslash_and_slash_tilde_name_one_profile_home_file(tmp_path, monkeypatch):
    hermes_home = tmp_path / "hermes"
    profile_home = hermes_home / "home"
    profile_home.mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    monkeypatch.setenv("TERMINAL_HOME_MODE", "profile")
    task_id = f"tilde-{uuid.uuid4().hex}"
    try:
        written = json.loads(file_tools.write_file_tool("~\\notes.txt", "one home\n", task_id=task_id))
        assert not written.get("error"), written
        assert (profile_home / "notes.txt").read_text() == "one home\n"
        read = json.loads(file_tools.read_file_tool("~/notes.txt", task_id=task_id))
        assert "one home" in read.get("content", ""), read
    finally:
        file_tools.clear_file_ops_cache(task_id)
