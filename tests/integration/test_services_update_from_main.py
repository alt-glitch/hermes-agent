"""The first update of a `main` install, from this tree's side: `main`'s updater has fast-forwarded the
checkout and runs `hermes_cli/update_completion.py REQUEST RESULT`; its launcher may also start this tree
after an interrupted move (`hermes_bootstrap.py`). Offline, on a real git checkout.

The result must pass `main`'s own acceptance (`hermes_cli/update_completion.py run_completion`: schema 1, the
request's update id, exit code agreeing with the process, a receipt that attests the outcome), and the
checkout must end on the new tree answering or on `main`'s commit with `main`'s launcher and pm records
byte for byte. The full `main` install doing this for real is the users bridge suite
(tests/differential/test_services_update_bridge.py, needs its sandbox); this one runs everywhere.

The new tree's `pm` is a stand-in: its `install` writes a launcher whose `config path` answers or fails as
the commit's `MODE` file says.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from hermes.services.update import bridge_main
from hermes.services.update.safety_net import arguments, hand_over
from pm import Layout

pytestmark = pytest.mark.platforms("posix")

_PM = """
import pathlib, sys
def main(argv):
    root = pathlib.Path(__file__).resolve().parents[2]
    mode = (root / "MODE").read_text().strip()
    if mode == "fail-install":
        print("error: the environment could not be built")
        return 1
    launcher = root / ".hermes" / "bin" / "hermes"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    mark = "" if mode == "no-mark" else "# pm.environments.boot"
    code = 1 if mode == "fail-verify" else 0
    launcher.write_text(f"#!/bin/sh\\n{mark}\\necho new \\"$@\\"\\nexit {code}\\n")
    launcher.chmod(0o755)
    print("✓ venv")
    return 0
"""
#: `main`'s launcher as far as this side sees it: answers, and is not this tree's (no pm.environments mark).
_MAIN_LAUNCHER = "#!/bin/sh\n# main's store launcher\necho main \"$@\"\n"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


class Moved(NamedTuple):
    """A `main` install whose checkout `main`'s updater has just fast-forwarded to the new tree."""

    root: Path
    home: Path
    environ: dict[str, str]
    previous: str
    records: dict[Path, bytes]  # main's launcher and pm records, as they were


def _moved(tmp_path: Path, mode: str) -> Moved:
    root, home, store = tmp_path / "home" / "hermes-agent", tmp_path / "home", tmp_path / "store"
    root.mkdir(parents=True)
    (root / ".gitignore").write_text("/.hermes/\n__pycache__/\n")
    (root / "MODE").write_text("main\n")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "main")
    previous = _git(root, "rev-parse", "HEAD")
    environ = {"PATH": "/usr/bin:/bin", "HERMES_HOME": str(home), "HERMES_RUNTIME_DIR": str(store)}
    launcher = root / ".hermes" / "bin" / "hermes"
    launcher.parent.mkdir(parents=True)
    launcher.write_text(_MAIN_LAUNCHER)
    launcher.chmod(0o755)
    layout = Layout.resolve(environ, checkout=root)
    records = {launcher: launcher.read_bytes()}
    for path, text in ((layout.store / "facts.json", '{"python": "main"}\n'),
                       (layout.state / "installed.json", '{"by": "main"}\n'),
                       (layout.state / "locks" / "venv.lock", "main\n"),
                       (layout.state / "pm-runtime" / "python.json", '{"pin": "main"}\n')):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        records[path] = path.read_bytes()
    _git(root, "checkout", "-q", "-b", "next")
    (root / "src" / "pm").mkdir(parents=True)
    (root / "src" / "pm" / "__init__.py").write_text("")
    (root / "src" / "pm" / "cli.py").write_text(_PM)
    (root / "MODE").write_text(mode + "\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "the new tree")
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--ff-only", "next")  # main's updater moves the checkout (ORIG_HEAD = previous)
    return Moved(root, home, environ, previous, records)


def _complete(moved: Moved, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **request: Any) -> tuple[int, dict]:
    """Run the completion as `main`'s updater does (REQUEST, RESULT) and apply `main`'s acceptance."""
    for key, value in moved.environ.items():
        monkeypatch.setenv(key, value)
    data = {"source": str(moved.root), "home": str(moved.home), "pre_update_version": "Hermes Agent v0.9.0",
            "receipt": {"update_id": "u-1", "steps": [{"name": "fetch", "ok": True}]},
            "plan": {"expected_sha": moved.previous}, "gateway_mode": False, "no_gateway_restart": True, **request}
    request_path, result_path = tmp_path / "request.json", tmp_path / "result.json"
    request_path.write_text(json.dumps(data))
    code = bridge_main([str(request_path), str(result_path)])
    result = json.loads(result_path.read_text(encoding="utf-8-sig"))
    # main's run_completion: anything else is "no correlated terminal result".
    assert result["schema"] == 1 and result["update_id"] == "u-1" and result["exit_code"] == code
    receipt = result["receipt"]
    assert receipt["update_id"] == "u-1" and receipt["finished_at"]
    assert (code == 0) == (receipt["outcome"] == "success")
    assert receipt["steps"][0] == {"name": "fetch", "ok": True} and receipt["steps"][-1]["name"] == "bridge"
    return code, result


def _gateway_running(home: Path) -> None:
    """A gateway `main` started for this home, as its state file says (this process stands in for it)."""
    (home / "gateway_state.json").write_text(json.dumps({"gateway_state": "running", "pid": os.getpid()}))


def _on_main(moved: Moved) -> None:
    assert _git(moved.root, "rev-parse", "HEAD") == moved.previous
    for path, content in moved.records.items():
        assert path.read_bytes() == content, path
    answered = subprocess.run([str(moved.root / ".hermes" / "bin" / "hermes"), "config", "path"],
                              capture_output=True, text=True, check=True)
    assert answered.stdout.startswith("main ")
    assert not list((moved.home / "cache" / "update-bridge").glob("*"))  # the saved copies are cleaned up


def test_the_new_tree_installs_and_answers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    moved = _moved(tmp_path, "ok")
    _gateway_running(moved.home)
    code, _result = _complete(moved, tmp_path, monkeypatch, no_gateway_restart=False)
    out = capsys.readouterr().out
    assert code == 0, out
    assert "Hermes now runs the new codebase" in out and "Your chats, memories and settings are kept." in out
    assert "✓ Gateway restarted on the new version" in out  # by the new launcher, `main`'s gateway included
    assert "pm.environments.boot" in (moved.root / ".hermes" / "bin" / "hermes").read_text()
    assert not (moved.home / ".update_exit_code").exists()  # only a chat `/update` reads it


def test_the_new_code_completes_what_mains_completion_did_against_mains_snapshots(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """`main`'s completion runs, once its code moved, the state.db guard, every profile's config migration and the
    safety nets against the pre-update snapshots its updater took (request `snapshot_id`, `sibling_snapshots`).
    The bridge replaces that completion, so the new launcher does it, with those snapshots, before it prepares
    plugins and the gateway restarts."""
    moved = _moved(tmp_path, "ok")
    code, _result = _complete(moved, tmp_path, monkeypatch, snapshot_id="20261219-101500-pre-update",
                              sibling_snapshots={"alpha": "20261219-101501-pre-update"})
    out = capsys.readouterr().out
    assert code == 0, out
    said = [line.strip() for line in out.splitlines() if line.strip().startswith("new update")]
    snapshots = '{"snapshot": "20261219-101500-pre-update", "siblings": {"alpha": "20261219-101501-pre-update"}}'
    assert said == [f"new update --complete-from-main {snapshots}", "new update --prepare-plugins"], out

    moved = _moved(tmp_path / "none", "ok")  # main's backup was off: no snapshot, and the nets have nothing
    code, _result = _complete(moved, tmp_path / "none", monkeypatch, snapshot_id=None, sibling_snapshots={})
    assert code == 0
    assert 'new update --complete-from-main {"snapshot": null, "siblings": {}}' in capsys.readouterr().out


def test_a_chat_update_leaves_the_exit_code_for_mains_gateway(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    """`main` _publish_gateway_success: the gateway that ran `/update` reads `.update_exit_code` after it
    restarts itself; the bridge never restarts it (gateway_mode)."""
    moved = _moved(tmp_path, "ok")
    _gateway_running(moved.home)
    code, _result = _complete(moved, tmp_path, monkeypatch, gateway_mode=True, no_gateway_restart=False)
    assert code == 0
    assert (moved.home / ".update_exit_code").read_text() == "0"
    assert "Gateway restarted" not in capsys.readouterr().out


@pytest.mark.parametrize(("mode", "why"), [
    ("fail-install", "error: the environment could not be built"),
    ("no-mark", "the installer did not publish the new launcher"),
    ("fail-verify", ""),
])
def test_a_new_tree_that_does_not_install_puts_main_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str], mode: str,
                                                         why: str) -> None:
    moved = _moved(tmp_path, mode)
    code, result = _complete(moved, tmp_path, monkeypatch)
    out = capsys.readouterr().out
    assert code == 1, out
    assert "✗ The update could not install the new version:" in out and why in out
    assert "Hermes is back on Hermes Agent v0.9.0, as before this update; your home was not changed." in out
    assert result["receipt"]["steps"][-1]["ok"] is False
    _on_main(moved)


def test_without_the_previous_commit_it_says_how_to_finish_by_hand(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """No plan from `main` and no ORIG_HEAD: nothing to go back to, so the message is the way forward."""
    moved = _moved(tmp_path, "fail-install")
    (moved.root / ".git" / "ORIG_HEAD").unlink()
    code, _result = _complete(moved, tmp_path, monkeypatch, plan=None)
    out = capsys.readouterr().out
    assert code == 1
    assert "Going back to Hermes Agent v0.9.0 also failed: the previous commit is unknown" in out
    assert f"To finish the update by hand: cd {moved.root} && " in out and "-m pm install" in out


def test_the_previous_commit_from_orig_head_when_main_sent_no_plan(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    moved = _moved(tmp_path, "fail-install")
    code, _result = _complete(moved, tmp_path, monkeypatch, plan=None)
    assert code == 1
    _on_main(moved)


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a read-only folder")
def test_a_home_where_nothing_can_be_saved_installs_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    """The copies of `main`'s records come first: without them a failed install could not be undone."""
    moved = _moved(tmp_path, "ok")
    (moved.home / "cache").mkdir()
    (moved.home / "cache").chmod(0o555)
    try:
        code, _result = _complete(moved, tmp_path, monkeypatch)
    finally:
        (moved.home / "cache").chmod(0o755)
    out = capsys.readouterr().out
    assert code == 1
    assert "could not save the current install" in out and "Hermes is back on Hermes Agent v0.9.0" in out
    assert (moved.root / ".hermes" / "bin" / "hermes").read_bytes() == moved.records[
        moved.root / ".hermes" / "bin" / "hermes"]


def test_completion_called_wrongly_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert bridge_main(["only-one"]) == 2
    assert "usage: update_completion.py REQUEST RESULT" in capsys.readouterr().err


# The safety net: `main`'s launcher still in place over this tree.

@pytest.mark.parametrize(("argv", "expected"), [
    (["python", "-I", "-c", "import hermes_bootstrap; from hermes_cli.main import main; main()", "chat", "-q", "hi"],
     ["chat", "-q", "hi"]),
    (["python", "-I", "-c", "import hermes_bootstrap; from acp_adapter.entry import main; main()", "--debug"],
     ["acp", "--debug"]),
    (["python", "-I", "-c", "import hermes_bootstrap; ...", "--run-module", "run_agent", "--query", "hi"],
     ["--query", "hi"]),
    (["python", "hermes", "status"], ["hermes", "status"]),
])
def test_mains_launchers_map_onto_this_trees_commands(argv: list[str], expected: list[str]) -> None:
    assert arguments(argv) == expected


def test_a_second_hand_over_refuses_instead_of_looping(tmp_path: Path) -> None:
    said: list[str] = []
    with pytest.raises(SystemExit) as stopped:
        hand_over(tmp_path, ["python", "status"], {"HERMES_BRIDGE_HANDOVER": "1"}, said.append)
    assert stopped.value.code == 1
    assert "the new launcher did not start; run `hermes pm install`" in said[0]


def test_a_hand_over_whose_install_fails_says_how_to_retry(tmp_path: Path) -> None:
    moved = _moved(tmp_path, "fail-install")
    said: list[str] = []
    with pytest.raises(SystemExit) as stopped:
        hand_over(moved.root, ["python", "status"], moved.environ, said.append)
    assert stopped.value.code == 1
    assert said[0] == "Finishing the update to the new Hermes (one time)…"
    assert any(line.startswith("✗ Could not finish the update:") for line in said)
    assert f"Retry with network access: cd {moved.root} && PYTHONPATH=src {sys.executable}" in said[-1]


def test_main_launcher_over_this_tree_installs_it_and_runs_the_command(tmp_path: Path) -> None:
    """`hermes_bootstrap.py` as `main`'s launcher imports it: the command runs on the new launcher."""
    moved = _moved(tmp_path, "ok")
    repo = Path(__file__).resolve().parents[2]
    (moved.root / "hermes_bootstrap.py").write_bytes((repo / "hermes_bootstrap.py").read_bytes())
    code = f"import sys; sys.path[:0] = [{str(moved.root)!r}, {str(repo / 'src')!r}]; import hermes_bootstrap"
    done = subprocess.run([sys.executable, "-I", "-c", code, "status", "--all"],
                          env=moved.environ, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Finishing the update to the new Hermes (one time)…" in done.stdout
    assert done.stdout.rstrip().endswith("new status --all")
