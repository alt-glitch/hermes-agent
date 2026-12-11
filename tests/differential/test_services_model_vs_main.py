"""`hermes model` against `main`: the same keystrokes in a pseudo-terminal, offline, give the same files
(`config.yaml` and `.env` byte for byte, `auth.json` as data without its timestamp) and the same last lines.

Skipped unless `HERMES_MAIN` names `main`'s checkout; `main` runs through `_refs/b.sh` (its environment), the
rewrite through this worktree's `hermes`. Both run in a network namespace with only loopback, so the model
menus come from the static catalogs.

The first tests run both programs live. `SCENARIOS` are judged against `main`'s records in
`contracts/setup/<scenario>.txt` (screens at each answer, the terminal after exit, the files), written by
`contracts/setup/capture.py` with the driver and judge of `test_services_setup_vs_main.py`.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest
from tests.differential.test_services_setup_vs_main import Scenario, judge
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


# -- recorded scenarios ---------------------------------------------------------------------------------

CAPTURE = REFS / "tmp/services-model/capture"  # the homes main's records were made in (their path is on screen)


def _menu(title: str, *keys: str) -> tuple[Step, ...]:
    return (("wait", title), ("keys", list(keys)))


def _line(prompt: str, text: str) -> tuple[Step, ...]:
    return (("wait", prompt), ("type", text), ("keys", ["enter"])) if text else (("wait", prompt), ("keys", ["enter"]))


def _row(index: int) -> tuple[Step, ...]:
    """The provider menu of a new home (the cursor on its first row), row *index* (0-based)."""
    return _menu("Select provider", *["down"] * index, "enter")


ZAI = 16
_ZAI_KEY = _line("GLM_API_KEY", "zai-test-0123456789")

SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        "model-zai-china",
        "hermes model: Z.AI, a key, the endpoint menu (Global highlighted), China, the first model, medium",
        ("model",),
        (*_row(ZAI), *_ZAI_KEY, *_menu("Select Z.AI / GLM endpoint", "down", "enter"),
         *_menu("Select default model", "enter"), *_menu("Select reasoning effort", "enter")),
    ),
    Scenario(
        "model-zai-proxy",
        "hermes model: Z.AI, 'Custom proxy URL', a URL, Esc at the model menu (the key and URL stay)",
        ("model",),
        (*_row(ZAI), *_ZAI_KEY, *_menu("Select Z.AI / GLM endpoint", "down", "down", "enter"),
         *_line("Custom base URL", "https://proxy.example.invalid/v4"), *_menu("Select default model", "esc")),
    ),
    Scenario(
        "model-zai-esc",
        "hermes model: Z.AI, a key, Esc at the endpoint menu",
        ("model",),
        (*_row(ZAI), *_ZAI_KEY, *_menu("Select Z.AI / GLM endpoint", "esc")),
    ),
    Scenario(
        "model-zai-existing",
        "hermes model on a Z.AI home on the China Coding Plan: keep the key, the endpoint menu starts on it, "
        "Enter, the current model, low effort",
        ("model",),
        (*_menu("Select provider", "enter"), *_line("[K]eep", ""), *_menu("Select Z.AI / GLM endpoint", "enter"),
         *_menu("Select default model", "enter"), *_menu("Select reasoning effort", "up", "enter")),
        seed={"config.yaml": "model:\n  default: glm-5.1\n  provider: zai\n",
              ".env": "GLM_API_KEY=zai-test-0123456789\nGLM_BASE_URL=https://open.bigmodel.cn/api/coding/paas/v4\n"},
    ),
)

# scenario name -> why the rewrite's record differs from main's (a REASONS.md row when a user can notice it)
KNOWN: dict[str, str] = {}
# scenario name -> the step another package builds that this build does not have yet
ELSEWHERE_STEPS: dict[str, str] = {}


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_recorded(scenario: Scenario) -> None:
    """The rewrite's record of the scenario equals `main`'s (`contracts/setup/<scenario>.txt`)."""
    judge(scenario, KNOWN, ELSEWHERE_STEPS, CAPTURE / "main")
