"""`hermes setup` (and the first interactive `hermes` of a home with no provider) against `main`.

Each scenario is a list of answers typed into a pseudo-terminal, offline (a network namespace with only
loopback, `unshare -rn`). `main` runs through `_refs/b.sh`, the rewrite through this tree's `hermes`. The
same answers must leave the same files (`config.yaml` and `.env` byte for byte, `auth.json` with its
time normalised) and the same text on the terminal: what stays on the screen after the program ends
(the curses menus run on the alternate screen, as a terminal shows them) and the menu on the screen at
each answer. `contracts/setup/<scenario>.txt` is `main`'s record of each (written by
`contracts/setup/capture.py`); differences from `main` that are meant are listed in `KNOWN` with
their reason.

Skipped unless `HERMES_MAIN` is set.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

REFS = Path("/home/dev/workspaces/_refs")
MAIN_HERMES = (
    REFS / "baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/hermes"
)
REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(
    not os.environ.get("HERMES_MAIN") or shutil.which("unshare") is None, reason="HERMES_MAIN not set"
)  # HERMES_MAIN: the records were captured from it; `capture.py` refreshes them

Step = tuple[str, object]  # ("wait", text) | ("keys", [names]) | ("type", text) | ("idle", ms)


@dataclass(frozen=True)
class Scenario:
    name: str
    what: str
    args: tuple[str, ...]
    steps: tuple[Step, ...]
    seed: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)


def _menu(title: str, *keys: str) -> tuple[Step, ...]:
    return (("wait", title), ("keys", list(keys)))


def _line(prompt: str, text: str) -> tuple[Step, ...]:
    return (("wait", prompt), ("type", text), ("keys", ["enter"])) if text else (("wait", prompt), ("keys", ["enter"]))


CHOOSER = "How do you want to power Hermes?"
OPENROUTER = (
    *_menu("Select provider", "down", "down", "enter"),
    *_line("OPENROUTER_API_KEY", "sk-or-v1-test"),
    *_menu("Select default model", "enter"),
    *_menu("Select reasoning effort", "enter"),
)
NO_THANKS = _menu("Help improve Hermes?", "enter")
EXISTING = {
    "config.yaml": "model:\n  default: anthropic/claude-sonnet-4\n  provider: openrouter\n"
    "  base_url: https://openrouter.ai/api/v1\n# my note\nterminal:\n  backend: local\n",
    ".env": "OPENROUTER_API_KEY=sk-or-v1-existing\n",
}

OWN = _menu(CHOOSER, "down", "down", "enter")
FULL = _menu(CHOOSER, "down", "down", "down", "enter")
BLANK = _menu(CHOOSER, "down", "down", "down", "down", "enter")
KEEP_TERMINAL = _menu("Select terminal backend", "enter")
NO_SERVICE = _menu("in the background at login", "down", "enter")

SCENARIOS: tuple[Scenario, ...] = (
    # a new home: the five-way chooser and each of its branches
    Scenario("first-esc", "new home, Esc at the chooser", ("setup",), _menu(CHOOSER, "esc")),
    Scenario("first-ctrlc", "new home, Ctrl+C at the chooser", ("setup",), _menu(CHOOSER, "ctrl-c")),
    Scenario(
        "first-own-openrouter",
        "new home, 'my own key': OpenRouter, a key, the first model, medium effort, no shared metrics",
        ("setup",),
        (*OWN, *OPENROUTER, *NO_THANKS),
    ),
    Scenario(
        "first-own-esc",
        "new home, 'my own key', Esc at the provider menu",
        ("setup",),
        (*OWN, *_menu("Select provider", "esc")),
    ),
    Scenario(
        "first-own-left",
        "new home, 'my own key', OpenRouter and a key, Left at the model menu goes back to the provider menu, then Esc",
        ("setup",),
        (
            *OWN,
            *_menu("Select provider", "down", "down", "enter"),
            *_line("OPENROUTER_API_KEY", "sk-or-v1-test"),
            *_menu("Select default model", "left"),
            *_menu("Select provider", "esc"),
        ),
    ),
    Scenario(
        "first-own-blank-key",
        "new home, 'my own key', OpenRouter, Enter at the key prompt",
        ("setup",),
        (*OWN, *_menu("Select provider", "down", "down", "enter"), *_line("OPENROUTER_API_KEY", ""), *NO_THANKS),
    ),
    Scenario(
        "first-own-ctrlc-key",
        "new home, 'my own key', OpenRouter, Ctrl+C at the key prompt",
        ("setup",),
        (
            *OWN,
            *_menu("Select provider", "down", "down", "enter"),
            ("wait", "OPENROUTER_API_KEY"),
            ("keys", ["ctrl-c"]),
            *NO_THANKS,
        ),
    ),
    Scenario(
        "first-own-ctrlc-model",
        "new home, 'my own key', OpenRouter and a key, Ctrl+C at the model menu (interrupted after the key was saved)",
        ("setup",),
        (
            *OWN,
            *_menu("Select provider", "down", "down", "enter"),
            *_line("OPENROUTER_API_KEY", "sk-or-v1-test"),
            *_menu("Select default model", "ctrl-c"),
        ),
    ),
    Scenario(
        "rerun-after-ctrlc-model",
        "the home first-own-ctrlc-model left (a key, no model), setup again, "
        "keep the key, first model, then Esc at the terminal backend",
        ("setup",),
        (
            *_menu("Select provider", "enter"),
            *_line("[K]eep", ""),
            *_menu("Select default model", "enter"),
            *_menu("Select reasoning effort", "enter"),
            *_menu("Select terminal backend", "esc"),
        ),
        seed={".env": "OPENROUTER_API_KEY=sk-or-v1-test\n"},
    ),
    Scenario(
        "first-free-offline",
        "new home, 'Free, start now' with no network: the claim fails, then 'my own key' and OpenRouter",
        ("setup",),
        (*_menu(CHOOSER, "enter"), *_menu("Set up a model another way", "down", "enter"), *OPENROUTER, *NO_THANKS),
    ),
    Scenario(
        "first-free-offline-esc",
        "new home, 'Free, start now' with no network, Esc at the next menu",
        ("setup",),
        (*_menu(CHOOSER, "enter"), *_menu("Set up a model another way", "esc")),
    ),
    Scenario(
        "first-portal-offline",
        "new home, 'Sign in to Nous Portal' with no network",
        ("setup",),
        (*_menu(CHOOSER, "down", "enter"), *NO_THANKS),
    ),
    Scenario(
        "first-full-esc-messaging",
        "new home, full setup: OpenRouter, keep the local terminal, Esc at the messaging platforms",
        ("setup",),
        (*FULL, *OPENROUTER, *KEEP_TERMINAL, *_menu("Select platforms to configure", "esc")),
    ),
    Scenario(
        "first-full-left-terminal",
        "new home, full setup: OpenRouter, Left at the terminal backend, then Esc",
        ("setup",),
        (
            *FULL,
            *OPENROUTER,
            *_menu("Select terminal backend", "left"),
            *_line("[K]eep", ""),
            *_menu("Select reasoning effort", "esc"),
        ),
    ),
    Scenario(
        "first-blank-finish",
        "new home, Blank Slate: OpenRouter, keep the local terminal, finish now",
        ("setup",),
        (*BLANK, *OPENROUTER, *KEEP_TERMINAL, *_menu("What next?", "enter"), *NO_THANKS),
    ),
    Scenario(
        "first-blank-walk",
        "new home, Blank Slate: OpenRouter, keep the local terminal, walk through and say no to each",
        ("setup",),
        (
            *BLANK,
            *OPENROUTER,
            *KEEP_TERMINAL,
            *_menu("What next?", "down", "enter"),
            *_menu("Seed the full bundled skill catalog", "enter"),
            *_menu("Open the tool selector", "enter"),
            *_menu("Review and enable built-in plugins", "enter"),
            *_menu("Add an MCP server now", "enter"),
            *_menu("Connect a messaging platform", "enter"),
            *NO_THANKS,
        ),
    ),
    # an existing home
    Scenario(
        "existing-esc",
        "configured home, Esc at the provider menu",
        ("setup",),
        _menu("Select provider", "esc"),
        seed=EXISTING,
    ),
    Scenario(
        "existing-keep",
        "configured home, Enter at every prompt up to the messaging platforms, then Esc",
        ("setup",),
        (
            *_menu("Select provider", "enter"),
            *_line("[K]eep", ""),
            *_menu("Select default model", "enter"),
            *_menu("Select reasoning effort", "enter"),
            *KEEP_TERMINAL,
            *_menu("Select platforms to configure", "esc"),
        ),
        seed=EXISTING,
    ),
    Scenario(
        "existing-quick",
        "configured home, --quick: no tool keys, no platforms",
        ("setup", "--quick"),
        (
            *_menu("Which tools would you like to configure?", "enter"),
            *_menu("Which platforms would you like to set up?", "enter"),
            *NO_THANKS,
        ),
        seed=EXISTING,
    ),
    Scenario(
        "new-quick",
        "new home, --quick: first-time setup, Esc at the chooser",
        ("setup", "--quick"),
        _menu(CHOOSER, "esc"),
    ),
    Scenario(
        "new-reconfigure",
        "new home, --reconfigure: first-time setup, Esc at the chooser",
        ("setup", "--reconfigure"),
        _menu(CHOOSER, "esc"),
    ),
    Scenario("non-interactive", "--non-interactive", ("setup", "--non-interactive"), ()),
    Scenario(
        "reset",
        "configured home, --reset, then Esc at the provider menu",
        ("setup", "--reset"),
        _menu("Select provider", "esc"),
        seed=EXISTING,
    ),
    Scenario("portal-offline", "--portal with no network", ("setup", "--portal"), NO_THANKS),
    # one section
    Scenario("section-model-esc", "setup model, Esc", ("setup", "model"), _menu("Select provider", "esc")),
    Scenario("section-model-openrouter", "setup model on a new home: OpenRouter", ("setup", "model"), OPENROUTER),
    Scenario(
        "model-kimi-coding",
        "hermes model: Kimi, a Coding Plan key (sk-kimi-...) picks the Coding endpoint, first model, medium",
        ("model",),
        (
            *_menu("Select provider", *["down"] * 17, "enter"),
            *_menu("Select Kimi / Moonshot provider", "enter"),
            *_line("KIMI_API_KEY", "sk-kimi-test0123456789"),
            *_menu("Select default model", "enter"),
            *_menu("Select reasoning effort", "enter"),
        ),
    ),
    Scenario(
        "model-kimi-moonshot",
        "hermes model: Kimi, another key picks the Moonshot endpoint",
        ("model",),
        (
            *_menu("Select provider", *["down"] * 17, "enter"),
            *_menu("Select Kimi / Moonshot provider", "enter"),
            *_line("KIMI_API_KEY", "sk-moon-test0123456789"),
            *_menu("Select default model", "enter"),
            *_menu("Select reasoning effort", "enter"),
        ),
    ),
    Scenario(
        "model-stepfun-china",
        "hermes model: StepFun, a key, the China region (the second row), the first model offline",
        ("model",),
        (
            *_menu("Select provider", *["down"] * 18, "enter"),
            *_line("STEPFUN_API_KEY", "sk-step-test0123456789"),
            ("idle", 2500),
            ("keys", ["down", "enter"]),
            *_menu("Select default model", "enter"),
            *_menu("Select reasoning effort", "enter"),
        ),
    ),
    Scenario(
        "model-custom-local",
        "hermes model: a custom endpoint on localhost without /v1 that does not answer, no key, a typed model",
        ("model",),
        (
            *_menu("Select provider", "up", "up", "up", "up", "enter"),
            *_line("API base URL", "http://127.0.0.1:9"),
            *_line("API key", ""),
            *_line("Add /v1?", ""),
            *_line("Choice [1-4", ""),
            *_line("Model name", "my-model"),
            *_line("Context length", ""),
            *_line("Display name", ""),
            *_menu("Select reasoning effort", "enter"),
        ),
    ),
    Scenario(
        "model-custom-key",
        "hermes model: a custom endpoint with a key, Chat Completions, a context length and a name",
        ("model",),
        (
            *_menu("Select provider", "up", "up", "up", "up", "enter"),
            *_line("API base URL", "https://llm.example.invalid/v1"),
            *_line("API key", "sk-custom-0123456789"),
            *_line("Choice [1-4", "2"),
            *_line("Model name", "big-model"),
            *_line("Context length", "128k"),
            *_line("Display name", "My LLM"),
            *_menu("Select reasoning effort", "down", "enter"),
        ),
    ),
    Scenario(
        "section-terminal-local",
        "setup terminal: Local",
        ("setup", "terminal"),
        _menu("Select terminal backend", "down", "enter"),
    ),
    Scenario(
        "section-terminal-default",
        "setup terminal: Enter on the highlighted row",
        ("setup", "terminal"),
        _menu("Select terminal backend", "enter"),
    ),
    Scenario(
        "section-terminal-docker",
        "setup terminal: Docker, no egress firewall",
        ("setup", "terminal"),
        (*_menu("Select terminal backend", "down", "down", "enter"), *_menu("egress firewall", "down", "enter")),
    ),
    Scenario(
        "section-terminal-ssh",
        "setup terminal: SSH to a host, no connection test",
        ("setup", "terminal"),
        (
            *_menu("Select terminal backend", "down", "down", "down", "down", "enter"),
            *_line("SSH host", "box.example"),
            *_line("SSH user", ""),
            *_line("SSH port", "2222"),
            *_line("SSH private key path", ""),
            *_menu("Test SSH connection", "down", "enter"),
        ),
    ),
    Scenario(
        "section-terminal-keep",
        "setup terminal on a configured home: keep current",
        ("setup", "terminal"),
        _menu("Select terminal backend", "enter"),
        seed=EXISTING,
    ),
    Scenario(
        "section-agent",
        "setup agent: 120 iterations, all, 0.7",
        ("setup", "agent"),
        (*_line("Max iterations", "120"), *_line("Tool progress mode", "all"), *_line("Compression threshold", "0.7")),
    ),
    Scenario(
        "section-agent-invalid",
        "setup agent: answers that do not parse",
        ("setup", "agent"),
        (*_line("Max iterations", "abc"), *_line("Tool progress mode", "loud"), *_line("Compression threshold", "2")),
    ),
    Scenario(
        "section-agent-defaults",
        "setup agent: Enter at each prompt",
        ("setup", "agent"),
        (*_line("Max iterations", ""), *_line("Tool progress mode", ""), *_line("Compression threshold", "")),
    ),
    Scenario(
        "section-telemetry-yes",
        "setup telemetry: share",
        ("setup", "telemetry"),
        _menu("Send shared metrics to Nous?", "enter"),
    ),
    Scenario(
        "section-telemetry-no",
        "setup telemetry: do not share",
        ("setup", "telemetry"),
        _menu("Send shared metrics to Nous?", "down", "enter"),
    ),
    Scenario(
        "section-tts-esc",
        "setup tts, Esc at the first menu",
        ("setup", "tts"),
        (("idle", 3000), ("keys", ["esc"]), ("idle", 2000)),
    ),
    Scenario(
        "section-gateway-esc",
        "setup gateway, Esc at the platform list",
        ("setup", "gateway"),
        _menu("Select platforms to configure", "esc"),
    ),
    Scenario(
        "section-tools-esc",
        "setup tools, Esc at the first menu",
        ("setup", "tools"),
        (("idle", 4000), ("keys", ["esc"]), ("idle", 2000)),
    ),
    # the first interactive `hermes` on a home with no provider
    Scenario("chat-first-run-no", "`hermes` on a new home: decline setup", (), _line("Run setup now?", "n")),
    Scenario(
        "chat-first-run-yes",
        "`hermes` on a new home: accept setup, Esc at the chooser",
        (),
        (*_line("Run setup now?", ""), *_menu(CHOOSER, "esc")),
    ),
)


# -- driving -----------------------------------------------------------------------------------------


@dataclass
class Run:
    screens: list[tuple[str, list[str]]]
    terminal: list[str]
    code: int
    files: dict[str, str]
    raw: bytes = b""  # everything the program wrote, for a look at a difference


def _argv(side: str, args: Sequence[str]) -> list[str]:
    if side == "main":
        return ["unshare", "-rn", str(REFS / "b.sh"), str(MAIN_HERMES), *args]
    return ["unshare", "-rn", str(REPO / ".venv/bin/hermes"), *args]


def drive(side: str, home: Path, scenario: Scenario) -> Run:
    """Run *scenario* on *home* (created and seeded here) and record it."""
    from tests.e2e.repl_pty import Terminal

    user = home / "user"
    user.mkdir(parents=True, exist_ok=True)
    for name, text in scenario.seed.items():
        (home / name).write_text(text)
        (home / name).chmod(0o600)
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TERM": "xterm-256color",
        "HOME": str(user),
        "USER": "user",
        "XDG_CONFIG_HOME": str(user / ".config"),
        "XDG_CACHE_HOME": str(user / ".cache"),
        "BENCH_HOME": str(home),
        "BENCH_CWD": str(user),
        "HERMES_HOME": str(home),
        "TZ": "UTC",
        **scenario.env,
    }
    screens: list[tuple[str, list[str]]] = []
    with Terminal.spawn(_argv(side, scenario.args), env=env, cwd=user, columns=100, lines=40) as term:
        for kind, value in scenario.steps:
            if kind == "wait":
                term.wait_text(str(value), timeout=60)
                term.wait_idle(500)
                screens.append((str(value), Replay(bytes(term.raw), 100, 40).visible()))
            elif kind == "keys":
                term.press(*value, gap=0.15)  # type: ignore[misc]
            elif kind == "type":
                term.type(str(value), per_key=0.01)
            elif kind == "idle":
                term.wait_idle(int(str(value)))
        try:
            code = term.wait_exit(float(os.environ.get("SETUP_EXIT_WAIT", "60")))
        except subprocess.TimeoutExpired:  # still asking: record where it stopped
            screens.append(("(still running)", Replay(bytes(term.raw), 100, 40).visible()))
            code = -1
        terminal = Replay(bytes(term.raw), 100, 40).primary()
    return Run(screens, terminal, code, _files(home), bytes(term.raw))


class Replay:
    """The program's output replayed into a terminal that keeps an alternate screen (mode 1049), as
    xterm does: what curses draws there is gone when it leaves, and the lines printed before and
    after stay."""

    def __init__(self, raw: bytes, columns: int, lines: int) -> None:
        import pyte

        outer = self

        class Screen(pyte.Screen):
            def set_mode(self, *modes: int, **kwargs: object) -> None:
                if kwargs.get("private") and {47, 1047, 1049} & set(modes):
                    outer.enter()
                super().set_mode(*modes, **kwargs)

            def reset_mode(self, *modes: int, **kwargs: object) -> None:
                if kwargs.get("private") and {47, 1047, 1049} & set(modes):
                    outer.leave()
                super().reset_mode(*modes, **kwargs)

            def index(self) -> None:
                top, bottom = self.margins or (0, self.lines - 1)
                if self.cursor.y == bottom and top == 0 and outer.saved is None:
                    outer.scrolled.append(_text(self.buffer[top], self.columns))
                super().index()

        self.scrolled: list[str] = []
        self.saved: tuple[dict[int, object], int, int] | None = None
        self.screen = Screen(columns, lines)
        pyte.ByteStream(self.screen).feed(raw)

    def enter(self) -> None:
        if self.saved is None:
            screen = self.screen
            self.saved = ({y: dict(screen.buffer[y]) for y in range(screen.lines)}, screen.cursor.x, screen.cursor.y)
            screen.erase_in_display(2)

    def leave(self) -> None:
        if self.saved is not None:
            rows, x, y = self.saved
            self.saved = None
            screen = self.screen
            screen.erase_in_display(2)
            for row, cells in rows.items():
                screen.buffer[row].update(cells)  # type: ignore[arg-type]
            screen.cursor.x, screen.cursor.y = x, y

    def visible(self) -> list[str]:
        screen = self.screen
        return _trim([_text(screen.buffer[y], screen.columns) for y in range(screen.lines)])

    def primary(self) -> list[str]:
        self.leave()
        return _trim(self.scrolled + self.visible())


def _text(row: object, columns: int) -> str:
    return "".join(row[x].data for x in range(columns)).rstrip()  # type: ignore[index]


def _trim(rows: list[str]) -> list[str]:
    while rows and not rows[-1]:
        rows.pop()
    while rows and not rows[0]:
        rows.pop(0)
    return rows


_SKIP = re.compile(r"^(user|logs|installs|cache|sessions|memories|skills|cron|hooks|pairing|image_cache|audio_cache)/")
_STAMP = re.compile(r"\d{8}[-_]\d{6}(?:[-_]\d+)?")


def _files(home: Path) -> dict[str, str]:
    """The files the run left in *home* that a user would care about, normalised: config.yaml, .env,
    auth.json (time), and the names of the others (backups carry a time in their name)."""
    out: dict[str, str] = {}
    for path in sorted(home.rglob("*")):
        rel = path.relative_to(home).as_posix()
        kept = rel == "skills/.no-bundled-skills"
        if not path.is_file() or (_SKIP.match(rel) and not kept) or rel.endswith(".lock") or rel == "SOUL.md":
            continue
        if rel in ("config.yaml", ".env", "auth.json"):
            text = path.read_text(errors="replace")
            if rel == "auth.json":
                text = re.sub(r'("updated_at": )"[^"]*"', r'\1"<time>"', text)
            out[rel] = text.replace(str(home), "<HOME>")
        else:
            out[_STAMP.sub("<time>", rel)] = ""
    return out


def render(scenario: Scenario, run: Run, home: Path) -> str:
    """The text record of one run: answers, the screen at each answer, the terminal after, the files."""
    lines = [f"scenario: {scenario.name}", f"what: {scenario.what}", f"command: hermes {' '.join(scenario.args)}"]
    lines += [f"seed {name}: {text!r}" for name, text in scenario.seed.items()]
    lines += [f"env {k}={v}" for k, v in scenario.env.items()]
    lines.append("answers:")
    for kind, value in scenario.steps:
        shown = " ".join(map(str, value)) if isinstance(value, list) else str(value)
        lines.append(f"  {kind}: {shown}")
    lines.append(f"exit: {run.code}")

    def clean(rows: list[str]) -> list[str]:
        return [row.replace(str(home), "<HOME>") for row in rows]

    for n, (at, rows) in enumerate(run.screens, 1):
        lines += ["", f"=== screen {n} (at {at!r}) ===", *clean(rows)]
    lines += ["", "=== terminal after exit ===", *clean(run.terminal)]
    for name, text in run.files.items():
        lines += ["", f"=== file {name} ==="] + ([text.rstrip("\n")] if text else [])
    return "\n".join(lines) + "\n"


# -- the judge ---------------------------------------------------------------------------------------

# scenario name -> why the rewrite differs from main there (REASONS.md row when a user can notice it)
_SUMMARY = ("the Tool Availability Summary's rows follow this build's own tool checks: keyless web search "
            "is available here, image and video generation through OpenRouter are not (REASONS.md, setup)")
KNOWN: dict[str, str] = {
    "first-blank-finish": _SUMMARY,
    "first-blank-walk": _SUMMARY,
    # main's Nous flow swallows the failed sign-in, so `--portal` then says "Portal setup complete." (REASONS.md)
    "portal-offline": "a sign-in that did not complete is not followed by 'Portal setup complete.'",
}
# scenario name -> the part of `main`'s walk that another package builds and this build does not have yet;
# the rewrite says so and goes on (the integration test drives those steps), so the record cannot match
_GATEWAY = "messaging platform setup is the gateway lead's (`hermes gateway setup`); not in this build"
_TOOLS = "the tools checklist and provider keys are the tools lead's (`hermes tools`); not in this build"
_SIGNIN = "the Nous sign-in is the model lead's flow (plans/model.md R3.3), not merged; setup names the command"
_FREE = "the free tier needs main's anonymous Nous identity (model lead, M10 not built); setup says so"
ELSEWHERE_STEPS: dict[str, str] = {
    "first-full-esc-messaging": _GATEWAY,
    "existing-keep": _GATEWAY,
    "section-gateway-esc": _GATEWAY,
    "existing-quick": _TOOLS,
    "section-tools-esc": _TOOLS,
    "section-tts-esc": "the text-to-speech provider menu is the tools lead's; not in this build",
    "first-free-offline": _FREE,
    "first-free-offline-esc": _FREE,
}


CONTRACTS = REPO / "contracts" / "setup"
# Files main leaves that other packages write, set aside here by name (`plans/services.md` names the owner):
ELSEWHERE = {
    # main's config load copies a file that parsed to a last-known-good backup (`hermes_cli/config.py`
    # load_config -> backup_config(.., "good")): the config store's behaviour, on every command
    "=== file backups/config/config.yaml.good.<time> ===",
    # the shared-metrics store main's telemetry opens on any run; not in this build
    "=== file telemetry/shared_metrics/metrics.sqlite3 ===",
    # main's model-catalog cache, written when a picker lists a provider's models (the model layer's)
    "=== file provider_models_cache.json ===",
}
CAPTURED = REFS / "tmp/services-setup/capture/main"
_INSTALL = (str(REFS / "hermes-baseline"), str(REPO))


def _same_install(text: str) -> str:
    """The install directory each side prints ("Install dir:") is where that side runs from; a backup's
    name carries the time it was made."""
    for where in _INSTALL:
        text = text.replace(where, "<INSTALL>")
    # "^[": the terminal's echo of an Esc that arrived before the menu took the keyboard (timing)
    return _STAMP.sub("<time>", text).replace("^[", "")


def _auth_data(text: str) -> str:
    """auth.json as data: the key order of a new file is the model lead's (fixed on rw/model 33acf3bb5c),
    and the pool rows main seeds from the environment when its tool summary loads them are the model
    layer's (`plans/model.md` "From compat": this build seeds a pool only when recovery needs it)."""
    data = json.loads(text)
    data.pop("credential_pool", None)
    return json.dumps(data, sort_keys=True)


_EMPTY_AUTH = {"version": 1, "providers": {}, "updated_at": "<time>"}


def _sections(text: str) -> dict[str, str]:
    """A record split at its `=== ... ===` headings (the answers and exit code are the first part)."""
    parts = re.split(r"^(=== .* ===)$", text, flags=re.M)
    out = {"head": parts[0]}
    for title, body in zip(parts[1::2], parts[2::2], strict=True):
        out[title] = body.strip("\n")  # the blank line before a set-aside section is not the file's
    return out


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_same_as_main(scenario: Scenario) -> None:
    """The rewrite's record of the scenario equals `main`'s captured one (`contracts/setup/`)."""
    judge(scenario, KNOWN, ELSEWHERE_STEPS)


def judge(scenario: Scenario, known: dict[str, str], elsewhere_steps: dict[str, str],
          captured: Path = CAPTURED, renamed: Sequence[tuple[str, str]] = ()) -> None:
    """Drive the rewrite through *scenario* and compare its record with `main`'s; *known* names the meant
    differences (REASONS.md), *elsewhere_steps* the steps another package builds, *captured* the directory
    of the homes `main`'s records were made in, *renamed* the (main's text, the rewrite's) pairs a REASONS.md
    row explains."""
    if scenario.name in elsewhere_steps:
        pytest.xfail(elsewhere_steps[scenario.name])
    # The home where main's record was made: its path is on screen, and where a line wraps depends on it.
    home = captured / scenario.name
    shutil.rmtree(home, ignore_errors=True)
    text = _same_install(render(scenario, drive("new", home, scenario), home))
    out = os.environ.get("SETUP_RECORDS")
    if out:  # keep the rewrite's record beside main's to read the difference
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / f"{scenario.name}.txt").write_text(text)
    if scenario.name in known:
        pytest.xfail(known[scenario.name])
    want = _same_install((CONTRACTS / f"{scenario.name}.txt").read_text())
    for theirs, ours in renamed:
        assert theirs in want, theirs
        want = want.replace(theirs, ours)
    got, expected = _sections(text), _sections(want)
    for title in ELSEWHERE:  # set aside on both sides: whether this build writes them is their owner's
        expected.pop(title, None)
        got.pop(title, None)
    title = "=== file auth.json ==="
    if title in expected and title not in got and json.loads(_auth_data(expected[title])) == _EMPTY_AUTH:
        expected.pop(title)  # main wrote the file only to seed its pool from `.env` (see `_auth_data`)
    for title in ("=== file auth.json ===",):
        if title in expected and title in got:
            expected[title], got[title] = _auth_data(expected[title]), _auth_data(got[title])
    for title in expected:
        assert got.get(title) == expected[title], title
    assert set(got) == set(expected)


if __name__ == "__main__":  # pragma: no cover - a quick look at one scenario on one side
    import sys

    chosen = {s.name: s for s in SCENARIOS}[sys.argv[2]]
    target = Path(sys.argv[3])
    print(render(chosen, drive(sys.argv[1], target, chosen), target))
    print(json.dumps(sorted(chosen.seed)))
