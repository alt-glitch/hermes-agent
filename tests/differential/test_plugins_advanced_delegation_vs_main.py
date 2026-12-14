"""Advanced delegation across the upgrade, against `main`: a profile with the official plugin installed
(`<profile>/plugins/advanced-delegation`, the previous plugin API, as `main` installs it), enabled, and
`delegation.backend` set to one of its modes, runs one `hermes -z` turn through `main` and through this tree,
where the shipped port stands in for that folder. Then `hermes delegation config --show` and the preset
commands run on both sides over the same config.

Each delegated request is compared with its path and `Authorization` header (which endpoint, which key) and its
body normalized as in `test_agent_delegation_routing_vs_main.py`: the parent's tools carry the mode's `option` /
`profile` enum and the description addendum, so the schema is compared byte for byte too. The printed output and
config.yaml after each command must match.

The previous-API folder is the official plugin's code (`HERMES_OFFICIAL_PLUGINS`); skipped without it.
"""

import contextlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from ruamel.yaml import YAML
from tests.differential import oneshot
from tests.differential.test_agent_delegation_routing_vs_main import _requests
from tests.differential.test_agent_delegation_vs_main import _stop_owners

OFFICIAL = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins"))
PLUGIN = "advanced-delegation"
pytestmark = [pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine"),
              pytest.mark.skipif(not (OFFICIAL / PLUGIN / "plugin.yaml").is_file(),
                                 reason="no checkout of hermes-official-plugins (HERMES_OFFICIAL_PLUGINS)")]

MODEL_MAP = """\
plugins:
  enabled: [advanced-delegation]
delegation:
  backend: model_map
  backends:
    model_map:
      options:
        - name: fast
          description: Cheap and quick; lookups and summaries.
          base_url: http://127.0.0.1:$PORT/fast/v1
          api_key: sk-fast-key
          model: fast-model
        - name: deep
          description: Slow and careful; hard debugging.
          base_url: http://127.0.0.1:$PORT/deep/v1
          api_key: sk-deep-key
          model: deep-model
          reasoning_effort: high
      default: deep
"""

PROFILE_ROUTES = """\
plugins:
  enabled: [advanced-delegation]
delegation:
  backend: profile_routes
  backends:
    profile_routes:
      profiles:
        - name: coder
          description: Writes and refactors code.
"""


def _install(work: Path) -> None:
    home = work.parent / "home"
    shutil.copytree(OFFICIAL / PLUGIN, home / "plugins" / PLUGIN,
                    ignore=shutil.ignore_patterns("tests", "evals", "__pycache__", ".pytest_cache"))


def _coder(home: Path, port: int) -> None:
    """A second profile `coder` whose own model is `coder-model` on the parent's endpoint, with its own key."""
    coder = home / "profiles" / "coder"
    coder.mkdir(parents=True)
    (coder / "config.yaml").write_text("model:\n  provider: custom\n  default: coder-model\n"
                                       f"  base_url: http://127.0.0.1:{port}/v1\n")
    (coder / ".env").write_text("OPENAI_API_KEY=sk-coder-key\n")


def _turn(tmp_path: Path, side: str, steps: dict, config: str, configured=None) -> list[dict]:
    try:
        code, _out, _ = oneshot.invoke(side, tmp_path, "Delegate them.", steps, config, _install,
                                       configured=configured)
    finally:
        with contextlib.suppress(Exception):
            _stop_owners(tmp_path)
    assert code == 0, side
    return _requests(tmp_path, side)


def test_model_routes_route_each_task_like_main(tmp_path: Path) -> None:
    tasks = [{"goal": "FAST-GOAL: say hi", "option": "fast"}, {"goal": "DEEP-GOAL: say hi"}]
    steps = {"": [{"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": tasks}}]},
                  {"text": "Parent final."}],
             "FAST-GOAL": [{"text": "Fast hi."}], "DEEP-GOAL": [{"text": "Deep hi."}]}
    main = _turn(tmp_path, "main", steps, MODEL_MAP)
    ours = _turn(tmp_path, "ours", steps, MODEL_MAP)
    assert _by_path(ours).keys() == _by_path(main).keys()
    for path, requests in _by_path(main).items():
        assert [r["authorization"] for r in _by_path(ours)[path]] == [r["authorization"] for r in requests], path
        for n, (theirs, mine) in enumerate(zip(requests, _by_path(ours)[path], strict=True)):
            assert mine["body"] == theirs["body"], f"request {n} to {path} differs"


def _by_path(requests: list[dict]) -> dict[str, list[dict]]:
    """Requests per endpoint path in send order (the two children run at once, so only per path is ordered)."""
    grouped: dict[str, list[dict]] = {}
    for request in requests:
        grouped.setdefault(request["path"], []).append(request)
    return grouped


def test_a_profile_route_runs_the_child_as_that_profile_like_main(tmp_path: Path) -> None:
    tasks = [{"goal": "CODER-GOAL: say hi", "profile": "coder"}]
    steps = {"": [{"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": tasks}}]},
                  {"text": "Parent final."}],
             "CODER-GOAL": [{"text": "Coder hi."}]}

    main = _turn(tmp_path, "main", steps, PROFILE_ROUTES, _coder)
    ours = _turn(tmp_path, "ours", steps, PROFILE_ROUTES, _coder)
    assert [(r["path"], r["authorization"]) for r in ours] == [(r["path"], r["authorization"]) for r in main]
    assert [r["body"]["model"] for r in ours] == [r["body"]["model"] for r in main]
    child = [r for r in ours if "CODER-GOAL" in str(r["body"]["messages"][1:2])]
    assert child and all(r["body"]["model"] == "coder-model" for r in child)


def _hermes(side: str, home: Path, *args: str) -> tuple[int, str, str]:
    env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(home), TZ="UTC",
               NO_COLOR="1", TERM="dumb", HERMES_NO_UPDATE_CHECK="1")
    argv = [str(oneshot.BSH), str(oneshot.MAIN_BIN)] if side == "main" else [str(Path(sys.executable).parent /
                                                                                  "hermes")]
    proc = subprocess.run([*argv, *args], env=env, cwd=home, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=120)
    return proc.returncode, proc.stdout, proc.stderr


ROUTES = """\
model:
  provider: openrouter
  default: anthropic/claude-sonnet-4
plugins:
  enabled: [advanced-delegation]
delegation:
  backend: model_map  # keep me
  backends:
    model_map:
      options:
        - {name: fast, description: Cheap and quick., provider: openrouter, model: google/gemini-3-flash-preview}
        - {name: local, description: Private., base_url: 'http://localhost:8080/v1', model: qwen3-coder,
           api_key: sk-local-secret}
      default: fast
"""

COMMANDS = (
    ("delegation", "config", "--show"),
    ("delegation", "preset", "list"),
    ("delegation", "preset", "save", "everyday"),
    ("delegation", "preset", "save", "everyday"),
    ("delegation", "preset", "save", "everyday", "--force"),
    ("delegation", "preset", "list"),
    ("delegation", "preset", "show", "everyday"),
    ("delegation", "preset", "rename", "everyday", "daily"),
    ("delegation", "preset", "use", "daily"),
    ("delegation", "config", "--show"),
    ("delegation", "preset", "delete", "nope"),
    ("delegation", "preset", "delete", "daily"),
    ("delegation", "preset", "list"),
)


def test_show_and_presets_print_and_write_like_main(tmp_path: Path) -> None:
    seen: dict[str, list[tuple[int, str, str, object]]] = {}
    for side in ("main", "ours"):
        home = tmp_path / side
        home.mkdir()
        (home / "config.yaml").write_text(ROUTES)
        (home / ".env").write_text("OPENROUTER_API_KEY=sk-or-test\n")
        _install(home / "work")
        shutil.move(str(home / "home" / "plugins"), str(home / "plugins"))
        seen[side] = []
        for command in COMMANDS:
            code, out, err = _hermes(side, home, *command)
            config = YAML(typ="safe").load((home / "config.yaml").read_text())
            seen[side].append((code, out, err.strip().splitlines()[-1:] if code else [], config["delegation"]))
        seen[side].append((0, "comment kept" if "# keep me" in (home / "config.yaml").read_text() else "", [], None))
    for command, main, ours in zip(COMMANDS, seen["main"], seen["ours"], strict=False):
        assert ours == main, command
    assert seen["ours"][-1] == seen["main"][-1]
