"""`hermes fallback`, `hermes fallback list`, `hermes fallback ls`, `hermes fallback add`, `hermes fallback remove`,
`hermes fallback rm`, `hermes fallback clear` and `hermes fallback check` (with `--json`) against `main`: the same
steps on the same seeded homes give the same stdout, stderr and exit code at each step (the check's timestamp
masked), and after each home `config.yaml` holds the same data (byte for byte where the seed is written in
`main`'s layout) and `auth.json` the same `active_provider`. Needs `HERMES_MAIN`.

The steps without a terminal run with stdin closed or fed a line (`clear`'s confirmation); `add` and `remove`'s
menu run in a pseudo-terminal offline (`unshare -rn`), as `test_services_model_vs_main.py` drives `hermes model`.
Entries whose verdict differs from `main` on purpose (MoA, Gemini, a `custom` entry without a URL, the Kimi China
endpoint) are left out of the seeds; `contracts/intended/REASONS.md` says why.
"""

import difflib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main

from hermes.core.config.store import read_tree

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
CHECKED_AT = re.compile(r'"checked_at": "[^"]+"')
LATENCY = re.compile(r'\b\d+ ms +|"latency_ms": \d+')
_ABSENT = "<absent>"

_DOCS_CHAIN = (  # main's layout (lists indented under their key, as its save writes them)
    "model:\n  default: anthropic/claude-sonnet-4\n  provider: openrouter\n"
    "custom_providers:\n  - name: mybox\n    base_url: http://127.0.0.1:9/v1\n    model: llama\n"
    "fallback_providers:\n"
    "  - provider: openrouter\n    model: openai/gpt-5\n"
    "  - provider: deepseek\n    model: deepseek-chat\n"
    "  - provider: anthropic\n    model: claude-sonnet-4\n"
    "  - provider: custom\n    model: m1\n    base_url: http://127.0.0.1:9/v1/\n"
    "  - provider: mybox\n    model: llama\n"
    "  - provider: nous\n    model: hermes-4\n"
    "  - provider: auto\n    model: x\n"
    "  - provider: zai\n    model: glm-5\n    api_key: zai-inline-key-0123456789\n"
    "  - provider: openai-codex\n    model: gpt-5.4\n"
    "  - provider: DeepSeek\n    model: Deepseek-Chat\n"
    "  - just a string\n"
    "  - provider: openrouter\n"
    "  - provider: xai\n    model: grok-4\n    key_env: MY_XAI\n"
    "  - provider: copilot\n    model: gpt-5\n"
    "  - provider: nosuchprovider\n    model: m\n"
    "  - provider: lmstudio\n    model: local\n"
    "  - provider: bedrock\n    model: amazon.nova-pro-v1:0\n"
    "  - provider: vertex\n    model: gemini\n"
    "  - provider: azure-foundry\n    model: gpt\n"
    "  - provider: xai-oauth\n    model: grok\n"
    "  - provider: qwen-oauth\n    model: qwen\n"
    "  - provider: minimax-oauth\n    model: mm\n"
    "fallback_model:\n  provider: kimi-coding\n  model: kimi-k2\n"
)
SEEDS: dict[str, dict[str, str]] = {
    "empty": {},
    "chain": {"config.yaml": _DOCS_CHAIN,
              ".env": "OPENROUTER_API_KEY=sk-or-v1-test0123456789\nMY_XAI=xai-test-0123456789\n"},
    "no-key": {"config.yaml": "model: gpt-5\nfallback_model:\n  provider: openrouter\n  model: x/y\n"
                              "  base_url: '  https://x.example/v4/  '\n"},
    "no-primary": {"config.yaml": "fallback_providers:\n  - provider: deepseek\n    model: deepseek-chat\n"
                                  "    reasoning_effort: high\n"},
    "dropped": {"config.yaml": "model:\n  default: m\nfallback_providers:\n  - just text\n  - provider: a\n  - 7\n"
                               "  - {}\n"},
    "provider-only": {"config.yaml": "model:\n  provider: openrouter\nfallback_providers: {}\n"
                                     "fallback_model:\n  - provider: zai\n    model: glm\n"},
}

Step = tuple[list[str], str | None]  # argv after `fallback`, and stdin (None: closed)
STEPS: tuple[Step, ...] = (
    ([], None),
    (["list"], None),
    (["ls"], None),
    (["check"], None),
    (["check", "--json"], None),
    (["rm"], None),
    (["remove"], None),
    (["add"], None),
    (["clear"], None),
    (["clear"], "n\n"),
    (["clear"], "y\n"),
    ([], None),
    (["check"], None),
)


def _run(side: str, root: Path, argv: list[str], stdin: str | None) -> tuple[int, str, str]:
    home, cwd = root / "home", root / "work"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root / "user"), "TZ": "UTC", "NO_COLOR": "1", "COLUMNS": "100"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), "fallback", *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(cwd))
    else:
        command = [str(NEW), "fallback", *argv]
        env.update(HERMES_HOME=str(home))
    done = subprocess.run(command, capture_output=True, text=True, env=env, cwd=cwd, timeout=180,
                          **({"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}))
    stdout = LATENCY.sub("<ms>", CHECKED_AT.sub('"checked_at": "<now>"', done.stdout))
    return done.returncode, stdout, done.stderr


def _diff(argv: list[str], main: tuple[int, str, str], new: tuple[int, str, str]) -> str:
    shown = [f"$ hermes fallback {' '.join(argv)}: exit {main[0]} vs {new[0]}"]
    for name, a, b in (("stdout", main[1], new[1]), ("stderr", main[2], new[2])):
        shown += [f"  {name} {line}" for line in difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=1)]
    return "\n".join(shown)


def _seed(root: Path, files: dict[str, str]) -> Path:
    for part in ("home", "work", "user"):
        (root / part).mkdir(parents=True)
    for name, text in files.items():
        (root / "home" / name).write_text(text)
        (root / "home" / name).chmod(0o600)
    return root / "home"


def _active(home: Path) -> object:
    path = home / "auth.json"
    return json.loads(path.read_text()).get("active_provider", _ABSENT) if path.exists() else _ABSENT


def _same_files(homes: dict[str, Path], *, layout: bool) -> None:
    main_config, new_config = homes["main"] / "config.yaml", homes["new"] / "config.yaml"
    assert new_config.exists() == main_config.exists()
    if main_config.exists():
        assert read_tree(new_config) == read_tree(main_config)
        if layout:
            assert new_config.read_text() == main_config.read_text()
    assert _active(homes["new"]) == _active(homes["main"])


@pytest.mark.parametrize("seed", sorted(SEEDS))
def test_steps_as_main(tmp_path: Path, seed: str) -> None:
    roots = {side: tmp_path / side for side in ("main", "new")}
    homes = {side: _seed(root, SEEDS[seed]) for side, root in roots.items()}
    differences = []
    for argv, stdin in STEPS:
        got = {side: _run(side, root, argv, stdin) for side, root in roots.items()}
        if got["main"] != got["new"]:
            differences.append(_diff(argv, got["main"], got["new"]))
    assert not differences, "\n".join(differences)[:8000]
    _same_files(homes, layout=seed == "chain")


def test_live_check_as_main(tmp_path: Path) -> None:
    """`check --live` against the scripted provider (one answers, one port refuses, one entry has no key, `auto`
    with nothing configured): the same verdicts, words and exit code, the latency masked."""
    import socket

    from tests.e2e.fake_provider import serve

    server = serve([], tmp_path / "requests.jsonl")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed = probe.getsockname()[1]
    port = server.server_address[1]
    config = (f"fallback_providers:\n  - provider: custom\n    model: m1\n    base_url: http://127.0.0.1:{port}/v1\n"
              f"  - provider: custom\n    model: m2\n    base_url: http://127.0.0.1:{closed}/v1\n"
              "  - provider: deepseek\n    model: deepseek-chat\n  - provider: auto\n    model: x\n")
    try:
        roots = {side: tmp_path / side for side in ("main", "new")}
        for root in roots.values():
            _seed(root, {"config.yaml": config})
        differences = []
        for argv in (["check", "--live"], ["check", "--live", "--json"]):
            got = {side: _run(side, root, argv, None) for side, root in roots.items()}
            got = {side: (code, out.replace(str(roots[side]), "ROOT"), err) for side, (code, out, err) in got.items()}
            if got["main"] != got["new"]:
                differences.append(_diff(argv, got["main"], got["new"]))
        assert not differences, "\n".join(differences)[:8000]
        sent = [json.loads(line) for line in (tmp_path / "requests.jsonl").read_text().splitlines()]
        assert len(sent) == 4  # one request per answering entry per run, from each program
    finally:
        server.shutdown()


# -- a terminal: add and remove's menu --------------------------------------------------------------------

REFS = Path("/home/dev/workspaces/_refs")
REPO = Path(__file__).resolve().parents[2]
MAIN_BIN = REFS / "baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/hermes"
needs_unshare = pytest.mark.skipif(shutil.which("unshare") is None, reason="needs unshare")

Key = tuple[str, object]  # ("wait", text) | ("keys", [names]) | ("type", text)


def _drive(side: str, home: Path, argv: list[str], keys: tuple[Key, ...]) -> str:
    from tests.e2e.repl_pty import Terminal

    (home / "user").mkdir(parents=True, exist_ok=True)
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TERM": "xterm-256color",
           "HOME": str(home / "user"), "XDG_CONFIG_HOME": str(home / "user/.config"),
           "XDG_CACHE_HOME": str(home / "user/.cache"), "BENCH_HOME": str(home), "BENCH_CWD": str(home / "user"),
           "HERMES_HOME": str(home)}
    program = [str(REFS / "b.sh"), str(MAIN_BIN)] if side == "main" else [str(REPO / ".venv/bin/hermes")]
    with Terminal.spawn(["unshare", "-rn", *program, "fallback", *argv], env=env, columns=100, lines=30) as term:
        for kind, value in keys:
            if kind == "wait":
                term.wait_text(str(value), timeout=90)
                term.wait_idle(400)
            elif kind == "keys":
                term.press(*value, gap=0.15)  # type: ignore[misc]
            elif kind == "type":
                term.type(str(value), per_key=0.01)
        assert term.wait_exit(90) == 0
        return term.transcript()


def _menu(title: str, *names: str) -> tuple[Key, ...]:
    return (("wait", title), ("keys", list(names)))


def _line(prompt: str) -> tuple[Key, ...]:
    return (("wait", prompt), ("keys", ["enter"]))


def _last(transcript: str, count: int = 4) -> list[str]:
    return [line.rstrip() for line in transcript.splitlines() if line.strip()][-count:]


_OPENROUTER_HOME = (  # main's layout
    "model:\n  default: anthropic/claude-sonnet-4\n  provider: openrouter\n"
    "fallback_providers:\n  - provider: openrouter\n    model: openai/gpt-5\n"
    "  - provider: zai\n    model: glm-5\n    api_key: zai-inline-key-0123456789\n"
    "fallback_model:\n  provider: kimi-coding\n  model: kimi-k2\n"
)
_KEYS = "OPENROUTER_API_KEY=sk-or-v1-test\nDEEPSEEK_API_KEY=sk-deepseek-test\n"
DEEPSEEK = 15  # DeepSeek's row in main's provider menu (0-based); the menu opens on the current provider (row 2)
_DEEPSEEK_REST = (*_line("[K]eep"), *_line("Base URL"), *_menu("Select default model", "enter"),
                  *_menu("Select reasoning", "enter"))
_ADD_DEEPSEEK = (*_menu("Select provider", *["down"] * (DEEPSEEK - 2), "enter"), *_DEEPSEEK_REST)

PTY: dict[str, tuple[list[str], tuple[Key, ...], dict[str, str], tuple[list[str], tuple[Key, ...]] | None]] = {
    # name: (argv, keys, seed, then (argv, keys) run after on the same home)
    "add-deepseek-then-again": (["add"], _ADD_DEEPSEEK, {"config.yaml": _OPENROUTER_HOME, ".env": _KEYS},
                                (["add"], _ADD_DEEPSEEK)),
    "add-esc-is-the-primary": (["add"], _menu("Select provider", "esc"),
                               {"config.yaml": _OPENROUTER_HOME, ".env": _KEYS}, None),
    "add-esc-no-primary": (["add"], _menu("Select provider", "esc"),
                           {"config.yaml": "fallback_providers:\n  - provider: deepseek\n    model: deepseek-chat\n",
                            ".env": _KEYS}, None),
    "add-on-a-new-home": (["add"], (*_menu("Select provider", *["down"] * DEEPSEEK, "enter"), *_DEEPSEEK_REST),
                          {".env": _KEYS}, None),
    "remove-the-second": (["remove"], _menu("Select a fallback to remove", "down", "enter"),
                          {"config.yaml": _OPENROUTER_HOME}, (["rm"], _menu("Select a fallback", "down", "enter"))),
    "remove-cancel-row": (["rm"], _menu("Select a fallback to remove", "up", "enter"),
                          {"config.yaml": _OPENROUTER_HOME}, None),
    "remove-esc": (["rm"], _menu("Select a fallback to remove", "esc"), {"config.yaml": _OPENROUTER_HOME}, None),
}


@needs_unshare
@pytest.mark.parametrize("name", sorted(PTY))
def test_terminal_as_main(tmp_path: Path, name: str) -> None:
    argv, keys, seed, then = PTY[name]
    homes = {}
    for side in ("main", "new"):
        home = homes[side] = tmp_path / side
        home.mkdir()
        for file, text in seed.items():
            (home / file).write_text(text)
            (home / file).chmod(0o600)
    for step_argv, step_keys in ((argv, keys), *([then] if then else [])):
        seen = {side: _drive(side, home, step_argv, step_keys) for side, home in homes.items()}
        assert _last(seen["new"]) == _last(seen["main"]), (step_argv, seen["main"][-2000:], seen["new"][-2000:])
    _same_files(homes, layout="config.yaml" in seed)
