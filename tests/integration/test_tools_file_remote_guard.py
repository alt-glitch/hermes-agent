"""write_file's read-before-write guard judges the file where the write lands.

The task's backend is a real ``sh -c`` running in its own directory (``remote/``), the way a
container or SSH host owns its own filesystem: the path the agent names is rewritten onto
``remote/`` inside every command, so the host's ``host/`` directory holds a same-named file
that is NOT the one the backend writes. Real files, real subprocesses, real tool handlers.
"""

import json
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import file_tools, terminal_tool


class RemoteShell:
    """A non-host backend: commands run through ``sh -c`` with the host view directory mapped onto
    the backend's own directory, and ``$HOME`` is the backend's."""

    env_type = "remote_sh"

    def __init__(self, view: Path, root: Path):
        self.cwd, self._view, self._root = str(view), str(view), str(root)

    def _map(self, text: str) -> str:
        return text.replace(self._view, self._root)

    def execute(self, command: str, cwd: str = "", timeout: int | None = None, stdin_data: str | None = None,
                **_kwargs) -> dict:
        command = self._map(command).replace("$HOME", self._root)
        done = subprocess.run(["sh", "-c", command], cwd=self._map(cwd or self.cwd), input=stdin_data,
                              capture_output=True, text=True, timeout=timeout or 30)
        return {"output": done.stdout + done.stderr, "returncode": done.returncode}


@pytest.fixture()
def task(tmp_path: Path, monkeypatch):
    host, remote = tmp_path / "host", tmp_path / "remote"
    host.mkdir()
    remote.mkdir()
    monkeypatch.setattr(terminal_tool, "_get_env_config", lambda *a, **k: {"env_type": "local", "cwd": None})
    task_id = f"remote-guard-{uuid.uuid4().hex}"
    terminal_tool.register_task_env_overrides(task_id, {"env_type": RemoteShell.env_type})
    with terminal_tool._env_lock:
        terminal_tool._active_environments[task_id] = RemoteShell(host, remote)
    try:
        yield SimpleNamespace(id=task_id, host=host, remote=remote)
    finally:
        file_tools.clear_file_ops_cache(task_id)
        with terminal_tool._env_lock:
            terminal_tool._active_environments.pop(task_id, None)
        terminal_tool._task_env_overrides.pop(task_id, None)
        terminal_tool._creation_locks.pop(task_id, None)
        terminal_tool._last_activity.pop(task_id, None)


def _write(task, name: str, content: str) -> dict:
    return json.loads(file_tools.write_file_tool(str(task.host / name), content, task_id=task.id))


def _read(task, name: str) -> dict:
    return json.loads(file_tools.read_file_tool(str(task.host / name), task_id=task.id))


def test_an_unseen_backend_file_is_not_overwritten_when_the_host_has_none(task):
    (task.remote / "a.txt").write_text("remote work\n")

    result = _write(task, "a.txt", "clobber\n")

    assert result.get("stale_write_blocked") is True, result
    assert (task.remote / "a.txt").read_text() == "remote work\n"
    assert not (task.host / "a.txt").exists()


def test_a_same_named_host_file_does_not_block_creating_the_backend_file(task):
    (task.host / "a.txt").write_text("host file\n")

    result = _write(task, "a.txt", "new remote file\n")

    assert not result.get("error"), result
    assert (task.remote / "a.txt").read_text() == "new remote file\n"
    assert (task.host / "a.txt").read_text() == "host file\n"


def test_a_full_read_on_the_backend_allows_the_overwrite_until_the_backend_file_changes(task):
    (task.remote / "a.txt").write_text("v1\n")
    (task.host / "a.txt").write_text("unrelated host file\n")

    assert _read(task, "a.txt")["content"] == "1|v1"
    (task.host / "a.txt").write_text("the host file changed, the backend one did not\n")
    first = _write(task, "a.txt", "v2\n")
    assert not first.get("error"), first
    assert (task.remote / "a.txt").read_text() == "v2\n"

    # The task's own write is a full view: a second overwrite needs no re-read.
    second = _write(task, "a.txt", "v3\n")
    assert not second.get("error"), second

    (task.remote / "a.txt").write_text("edited on the backend by someone else\n")
    third = _write(task, "a.txt", "v4\n")
    assert third.get("stale_write_blocked") is True, third
    assert (task.remote / "a.txt").read_text() == "edited on the backend by someone else\n"


def test_a_v4a_patch_editing_one_backend_file_through_two_spellings_applies_both_edits(task):
    (task.remote / "real").mkdir()
    (task.remote / "real" / "f.txt").write_text("alpha\n")
    (task.remote / "lnk").symlink_to(task.remote / "real", target_is_directory=True)
    patch = (f"*** Begin Patch\n*** Update File: {task.host}/real/f.txt\n@@\n-alpha\n+beta\n"
             f"*** Update File: {task.host}/lnk/f.txt\n@@\n-beta\n+gamma\n*** End Patch")

    result = json.loads(file_tools.patch_tool(patch=patch, task_id=task.id))

    assert not result.get("error"), result
    assert (task.remote / "real" / "f.txt").read_text() == "gamma\n"
