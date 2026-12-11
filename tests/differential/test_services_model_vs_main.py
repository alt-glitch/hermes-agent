"""`hermes model` against `main`: the same keystrokes in a pseudo-terminal, offline, give the same files
(`config.yaml` and `.env` byte for byte, `auth.json` as data without its timestamp) and the same last lines.

Skipped unless `HERMES_MAIN` names `main`'s checkout; `main` runs through `_refs/b.sh` (its environment), the
rewrite through this worktree's `hermes`. Both run in a network namespace with only loopback, so the model
menus come from the static catalogs.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest
from tests.e2e.repl_pty import Terminal

REFS = Path("/home/dev/workspaces/_refs")
MAIN_HERMES = (
    REFS / "baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/hermes"
)
REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(
    not os.environ.get("HERMES_MAIN") or shutil.which("unshare") is None, reason="HERMES_MAIN not set"
)

Step = tuple[str, object]


def _drive(side: str, home: Path, steps: list[Step]) -> str:
    (home / "user").mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TERM": "xterm-256color",
        "HOME": str(home / "user"),
        "XDG_CONFIG_HOME": str(home / "user/.config"),
        "XDG_CACHE_HOME": str(home / "user/.cache"),
        "BENCH_HOME": str(home),
        "BENCH_CWD": str(home / "user"),
        "HERMES_HOME": str(home),
    }
    if side == "main":
        argv = ["unshare", "-rn", str(REFS / "b.sh"), str(MAIN_HERMES), "model"]
    else:
        argv = ["unshare", "-rn", str(REPO / ".venv/bin/hermes"), "model"]
    with Terminal.spawn(argv, env=env, columns=100, lines=30) as term:
        for kind, value in steps:
            if kind == "wait":
                term.wait_text(str(value), timeout=60)
                term.wait_idle(400)
            elif kind == "keys":
                term.press(*value, gap=0.15)  # type: ignore[misc]
            elif kind == "type":
                term.type(str(value), per_key=0.01)
        assert term.wait_exit(60) == 0
        return term.transcript()


def _auth(home: Path) -> dict[str, object]:
    path = home / "auth.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    data.pop("updated_at", None)
    return data


def _last_lines(transcript: str, count: int = 2) -> list[str]:
    return [line.rstrip() for line in transcript.splitlines() if line.strip()][-count:]


def _compare(tmp_path: Path, steps: list[Step], seed: dict[str, str] | None = None) -> None:
    homes = {side: tmp_path / side for side in ("main", "new")}
    for home in homes.values():
        home.mkdir()
        for name, text in (seed or {}).items():
            (home / name).write_text(text)
            (home / name).chmod(0o600)
    seen = {side: _drive(side, home, steps) for side, home in homes.items()}
    for name in ("config.yaml", ".env"):
        main_file, new_file = homes["main"] / name, homes["new"] / name
        assert new_file.exists() == main_file.exists(), name
        if main_file.exists():
            assert new_file.read_bytes() == main_file.read_bytes(), name
            assert new_file.stat().st_mode & 0o777 == main_file.stat().st_mode & 0o777, name
    assert _auth(homes["new"]) == _auth(homes["main"])
    assert _last_lines(seen["new"]) == _last_lines(seen["main"])


def test_openrouter_on_a_new_home(tmp_path: Path) -> None:
    _compare(
        tmp_path,
        [
            ("wait", "Select provider"),
            ("keys", ["down", "down", "enter"]),
            ("wait", "OPENROUTER_API_KEY"),
            ("type", "sk-or-v1-test"),
            ("keys", ["enter"]),
            ("wait", "Select default model"),
            ("keys", ["down", "enter"]),
            ("wait", "Select reasoning"),
            ("keys", ["down", "enter"]),
        ],
    )


def test_existing_key_kept_and_a_generic_provider_with_its_base_url(tmp_path: Path) -> None:
    seed = {
        "config.yaml": "model:\n  default: some/model\n  provider: openrouter\n# mine\n",
        ".env": "DEEPSEEK_API_KEY=sk-deepseek-test\n",
    }
    deepseek = 15  # DeepSeek's row in main's provider menu (0-based)
    _compare(
        tmp_path,
        [
            ("wait", "Select provider"),
            ("keys", ["down"] * (deepseek - 2) + ["enter"]),
            ("wait", "[K]eep"),
            ("keys", ["enter"]),
            ("wait", "Base URL"),
            ("keys", ["enter"]),
            ("wait", "Select default model"),
            ("keys", ["enter"]),
            ("wait", "Select reasoning"),
            ("keys", ["enter"]),
        ],
        seed,
    )


def test_leaving_it_unchanged(tmp_path: Path) -> None:
    _compare(tmp_path, [("wait", "Select provider"), ("keys", ["esc"])])
