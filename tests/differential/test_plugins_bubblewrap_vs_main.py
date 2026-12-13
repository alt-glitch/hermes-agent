"""The Bubblewrap terminal backend across the upgrade, against `main`: a profile with the official plugin installed
(`<profile>/plugins/bubblewrap`, the previous plugin API, as `main` installs it), enabled and selected with
`terminal.backend: bubblewrap` runs one `hermes -z` turn through `main` and through this tree, where the shipped port
stands in for that folder. The model runs commands that touch each boundary of the sandbox.

Both sides must show the model the same sandbox: the same working directory and scratch dir, the same hidden
credential stores and Hermes home, the same read-only root and writable working directory, the same limits, the same
masked agent sockets, the same refusal of a background process and of a malformed setting, and the same prompt note.

Needs Linux with bwrap and prlimit (unprivileged user namespaces) and a checkout of NousResearch/hermes-official-plugins
(`HERMES_OFFICIAL_PLUGINS`); skipped otherwise.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from tests.differential import oneshot

OFFICIAL = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins"))
PLUGIN = "bubblewrap"


def _bwrap_works() -> bool:
    bwrap = shutil.which("bwrap")
    if not bwrap or not shutil.which("prlimit"):
        return False
    return subprocess.run([bwrap, "--unshare-user", "--ro-bind", "/", "/", "true"], capture_output=True,
                          check=False).returncode == 0


pytestmark = [pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine"),
              pytest.mark.skipif(not (OFFICIAL / PLUGIN / "plugin.yaml").is_file(),
                                 reason="no checkout of hermes-official-plugins (HERMES_OFFICIAL_PLUGINS)"),
              pytest.mark.skipif(not _bwrap_works(), reason="bwrap with unprivileged user namespaces is not available")]


def _config(work_marker: str, settings: str = "") -> str:
    return (f"terminal:\n  backend: bubblewrap\n  cwd: {work_marker}\nplugins:\n  enabled: [{PLUGIN}]\n"
            + (f"  entries:\n    {PLUGIN}:\n      settings:\n{settings}" if settings else ""))


def _calls(*commands: str | dict) -> list[dict]:
    steps = []
    for command in commands:
        args = command if isinstance(command, dict) else {"command": command}
        steps.append({"tool_calls": [{"name": "terminal", "arguments": args}]})
    return [*steps, {"text": "Done."}]


def _run(tmp_path: Path, side: str, steps: list[dict], settings: str, monkeypatch: pytest.MonkeyPatch) -> dict:
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/fake-agent.sock")
    for name in ("TMPDIR", "TMP", "TEMP"):  # both builds then point commands at the profile's scratch dir
        monkeypatch.delenv(name, raising=False)

    def prepare(work: Path) -> None:
        home = work.parent / "home"
        shutil.copytree(OFFICIAL / PLUGIN, home / "plugins" / PLUGIN,
                        ignore=shutil.ignore_patterns("tests", "__pycache__", ".pytest_cache"))
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        (work / "notes.txt").write_text("hello\n")

    work = tmp_path / side / "work"
    code, _out, requests = oneshot.invoke(side, tmp_path, "Look around.", steps, _config(str(work), settings), prepare)
    assert code == 0, side
    home = tmp_path / side / "home"
    results = []
    for message in requests[-1]["messages"]:
        if message["role"] != "tool":
            continue
        body = json.loads(message["content"])
        text = json.dumps({k: body.get(k) for k in ("output", "exit_code", "error") if body.get(k) is not None})
        for raw, token in ((str(home.resolve()), "$HERMES_HOME"), (str(home), "$HERMES_HOME"), ("$HOME_DIR", "$HERMES_HOME")):
            text = text.replace(raw, token)
        results.append(json.loads(text))
    system = requests[0]["messages"][0]["content"]
    note = next((line for line in system.splitlines() if line.startswith("Terminal sandbox: bubblewrap")), None)
    return {"results": results, "note": note, "made": sorted(p.name for p in work.iterdir())}


def _both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: list[dict], settings: str = "") -> tuple[dict, dict]:
    return (_run(tmp_path, "main", steps, settings, monkeypatch), _run(tmp_path, "ours", steps, settings, monkeypatch))


def test_the_sandbox_shows_the_model_what_main_showed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    steps = _calls(
        "pwd; cat notes.txt; echo tmp=$TMPDIR",
        "touch made-here && ls made-here; touch /etc/hermes-probe 2>&1; echo root=$?",
        "ls ~/.ssh 2>&1; echo ssh=$?; ls \"$HERMES_HOME\" 2>&1 | head -3; echo hh=$?",
        "echo sock=${SSH_AUTH_SOCK:-none}; ulimit -v; ulimit -t",
        "echo scratch > \"$TMPDIR/mine.txt\" && cat \"$TMPDIR/mine.txt\"; ls /tmp | wc -l",
        "cd /usr && pwd",
        "pwd",
        {"command": "sleep 5", "background": True},
    )
    main, ours = _both(tmp_path, monkeypatch, steps)
    assert len(main["results"]) == 8
    for index, (theirs, mine) in enumerate(zip(main["results"], ours["results"], strict=True)):
        if index == 7:  # the background refusal: each build's launcher words around the backend's reason
            assert "background processes are not" in json.dumps(theirs) and "background processes are not" in json.dumps(mine)
            continue
        assert mine == theirs, index
    assert "hello" in main["results"][0]["output"] and "Read-only file system" in main["results"][1]["output"]
    assert "sock=none" in main["results"][3]["output"]
    assert ours["made"] == main["made"] == ["made-here", "notes.txt"]
    assert main["note"] is not None and ours["note"] == main["note"]


@pytest.mark.parametrize("settings", [
    "        profile: restricted\n",
    "        profile: Workspace\n        memory_mb: 1024\n        cpu_seconds: 0\n",
    "        profile: sandboxed\n",
    "        memory_mb: -5\n",
])
def test_settings_shape_the_sandbox_or_refuse_it_as_main_did(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                             settings: str) -> None:
    steps = _calls("touch made-here 2>&1; echo w=$?; ulimit -v; ulimit -t; getent hosts localhost >/dev/null; echo n=$?")
    main, ours = _both(tmp_path, monkeypatch, steps, settings)
    assert ours["results"] == main["results"]
    assert ours["note"] == main["note"]
