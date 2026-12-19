"""What the interactive differentials share: main and this build each in its own run directory (a home, a work
folder, a user home), the fake provider's log of what each sent the model, and the daemons main leaves behind.

The driver here runs main's interactive REPL on one side and this build's terminal UI (bare `hermes`) on the other,
the same keystrokes in a pseudo-terminal each, waiting for each side's own words where they differ (a `Step` value
`{"main": ..., "new": ...}`). Used by test_cli_tui_vs_main.py (what reaches the model) and
test_cli_session_rows_vs_main.py (what each leaves in `state.db`).
"""

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from main_tree import environment, hermes, launcher
from tests.differential.intended import as_intended
from tests.e2e import fake_provider
from tests.e2e.repl_pty import Terminal, Timeout
from tests.integration.own_store import link_tree

REPO = Path(__file__).resolve().parents[2]
NEW = Path(sys.executable).parent / "hermes"
BUNDLE = REPO / "apps" / "tui" / "dist" / "hermes-terminal.js"
NEEDS_UI = pytest.mark.skipif(not BUNDLE.is_file() or shutil.which("node") is None,
                              reason="the terminal UI is built by `just tui build` and runs on node")

COLUMNS, LINES = 100, 30
ANSWERED = "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n"
KEY_GAP = 0.15  # slower than main's paste-burst window (50 ms), so a key counts as typed, not pasted


def stop_daemons(root: Path) -> None:
    """End processes whose HERMES_HOME lies under `root` (main's per-home gateway daemon)."""
    marker = b"HERMES_HOME=" + str(root).encode()

    def holders() -> list[int]:
        found = []
        for environ in Path("/proc").glob("[0-9]*/environ"):
            with contextlib.suppress(OSError):
                if any(v.startswith(marker) for v in environ.read_bytes().split(b"\0")):
                    found.append(int(environ.parent.name))
        return found

    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in holders():
            with contextlib.suppress(OSError):
                os.kill(pid, sig)
        deadline = time.monotonic() + 15
        while holders() and time.monotonic() < deadline:
            time.sleep(0.2)


def model_requests(run: Path) -> list[dict]:
    """The conversation requests the model received in *run* (tools offered: not a title or a summary)."""
    return [r["body"] for r in fake_provider.requests(run / "requests.jsonl")
            if r["path"].rstrip("/").endswith("/chat/completions") and r["body"].get("tools")]


def user_texts(body: dict) -> list[str]:
    texts = []
    for message in body.get("messages", []):
        if message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, list):
                content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
            texts.append(str(content))
    return texts


def _shared_facts(shared: Path) -> dict:
    """*shared*'s `facts.json`, or the last copy of it a run saw.

    Every Hermes process on that store churns it: the rewrite's pm take-over converts and removes `facts.json`, and
    main rewrites it while it reinstalls an entry, so at a given moment the file may be missing. Each run that finds
    it keeps a copy beside the store (`<store>.facts.json`, outside the folder either Hermes manages); a run that does
    not reads that copy instead, so the scenario never depends on the moment it starts.
    """
    kept = shared.with_name(f"{shared.name}.facts.json")
    try:
        text = (shared / "facts.json").read_text(encoding="utf-8")
        facts = json.loads(text)
    except (FileNotFoundError, json.JSONDecodeError):
        if not kept.is_file():
            raise FileNotFoundError(f"{shared / 'facts.json'} is missing and no run has kept a copy at {kept}") \
                from None
        return json.loads(kept.read_text(encoding="utf-8"))
    staged = kept.with_name(f"{kept.name}.{os.getpid()}")
    staged.write_text(text, encoding="utf-8")
    staged.replace(kept)
    return facts


def own_store(run: Path, shared: Path) -> Path:
    """`<run>/store/runtime`: the shared store *shared* (main's, from baseline.env) as a stock install holds it.

    Its entries are linked and its `facts.json` copied, with the cua-driver row a default install records (main's
    pm/packages.py `CuaDriver.default`) when the shared facts lack it: the rewrite's pm take-over drops main's
    `facts.json` from a store it converts, and the store main runs on was rebuilt without that row, so whether
    computer_use was offered depended on what other runs had done to a shared folder. No `uv-cache` sits beside
    it, so main seeds nothing from it.
    """
    store = run / "store" / "runtime"
    if store.exists():
        return store
    store.mkdir(parents=True)
    for entry in shared.iterdir():
        if entry.is_dir():
            (store / entry.name).symlink_to(entry.resolve(), target_is_directory=True)
    facts = _shared_facts(shared)
    if "cua-driver" not in facts["packages"]:
        rows = json.loads((shared / "store.json").read_text(encoding="utf-8"))["entries"]
        for name, row in rows.items():
            if row.get("package") == "cua-driver" and (shared / name).is_dir():
                # Linked file by file: an entry is the store's own folder, never a link out of it.
                (store / name).unlink()
                link_tree((shared / name).resolve(), store / name)
                kept = {key: row[key] for key in ("artifacts", "digest", "target", "version")}
                facts["packages"]["cua-driver"] = {**kept, "entry": name}
    (store / "facts.json").write_text(json.dumps(facts), encoding="utf-8")
    return store


PROMPT = "\u276f"  # both composers' glyph
READY = {"main": PROMPT, "new": "\u25cf "}  # main's prompt; the terminal UI's status dot (its backend answered)

Step = tuple[str, Any]


@dataclass(frozen=True)
class Scenario:
    steps: tuple[Step, ...]
    script: tuple[dict, ...] = ({"text": "Hello there, friend."},)
    config: str = ""
    answered: bool = True
    argv: tuple[str, ...] = ()
    prepare: tuple[str, ...] = ()  # a `chat -q` turn run first in the same home; its session id is $PRIOR
    files: tuple[tuple[str, str], ...] = ()


@dataclass
class Side:
    """One program under test, in one run directory."""

    main: bool
    run: Path
    port: int = 0
    frames: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return "main" if self.main else "new"

    def command(self, args: list[str]) -> tuple[list[str], dict[str, str]]:
        env = {"HOME": str(self.run / "u"), "HERMES_HOME": str(self.run / "home"), "LANG": "C.UTF-8",
               "LC_ALL": "C.UTF-8", "TZ": "UTC", "TERM": "xterm-256color", "HERMES_NO_UPDATE_CHECK": "1",
               "XDG_CACHE_HOME": str(self.run / "cache"), "XDG_CONFIG_HOME": str(self.run / "u" / ".config")}
        base = environment()
        # Each side on a store of its own: this build converts a store it runs on (pm take-over), so pointing it
        # at main's shared store (baseline.env) removed main's facts.json under every other run on the host.
        runtime = own_store(self.run, Path(base["HERMES_RUNTIME_DIR"]))
        if self.main:
            env.update(PATH="/usr/bin:/bin", BENCH_HOME=env["HERMES_HOME"], BENCH_CWD=str(self.run / "work"))
            return [str(launcher()), "/usr/bin/env", f"HERMES_RUNTIME_DIR={runtime}", str(hermes()), *args], env
        env.update(PATH=base["PATH"], HERMES_RUNTIME_DIR=str(runtime),
                   PLAYWRIGHT_BROWSERS_PATH=base["PLAYWRIGHT_BROWSERS_PATH"])
        return [str(NEW), *args], env  # bare `hermes` on a terminal: the terminal UI

    def requests(self) -> list[dict]:
        return model_requests(self.run)


def prepare_home(side: Side, scenario: Scenario) -> None:
    for name in ("home", "work", "u", "cache"):
        (side.run / name).mkdir(parents=True, exist_ok=True)
    (side.run / "home" / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{side.port}/v1\n"
        + (ANSWERED if scenario.answered else "") + scenario.config)
    (side.run / "home" / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    (side.run / "work" / "notes.txt").write_text("a note for read_file\n")
    for relative, text in scenario.files:
        (side.run / "home" / relative).parent.mkdir(parents=True, exist_ok=True)
        (side.run / "home" / relative).write_text(text)


def cleaner(run: Path) -> Callable[[str], str]:
    """Run paths, session and process ids out of a frame (they differ between the runs, not between the programs)."""
    subs = [(re.compile(re.escape(str(run / "home"))), "$HERMES_HOME"),
            (re.compile(re.escape(str(run / "work"))), "$WORK"), (re.compile(re.escape(str(run))), "$RUN"),
            (re.compile(r"\b\d{8}_\d{6}_[0-9a-f]{6}\b"), "$SESSION"),
            (re.compile(r"\blocal-[0-9a-f]{16,64}\b"), "$SESSION"),
            (re.compile(r"\bproc_[0-9a-f]{12}\b"), "$PROCESS")]

    def apply(text: str) -> str:
        for pattern, replacement in subs:
            text = pattern.sub(replacement, text)
        return text

    return apply


def act(term: Terminal, side: Side, verb: str, arg: Any, clean: Callable[[str], str]) -> None:
    said = arg[side.name] if isinstance(arg, dict) else arg
    if verb == "ready":
        term.wait_text(READY[side.name], timeout=150, screen_only=True)
        term.wait_idle(800, timeout=60)
    elif verb == "type":  # paced past main's paste-burst window (50 ms): what follows a key counts as typed
        term.type(str(said), per_key=0.01, lead=KEY_GAP)
    elif verb == "keys":
        term.press(*said, gap=KEY_GAP, lead=True)
    elif verb == "paste":
        term.paste(str(said))
    elif verb == "wait":
        term.wait_text(str(said), timeout=90)
    elif verb == "idle":
        term.wait_idle(int(said), timeout=90)
    elif verb == "requests":
        term.wait_for(lambda _: len(side.requests()) >= int(said), timeout=90, what=f"{said} model request(s)")
    elif verb == "count":
        side.frames.append(f"=== model requests so far: {len(side.requests())}")
    elif verb == "draft":  # the composer holds this text (history recall)
        term.wait_for(lambda t: any(re.search(rf"{PROMPT} {re.escape(str(said))}\s*$", row)
                                    for row in t.screen_lines()), timeout=10, what=f"the draft {said!r}")
        side.frames.append(f"=== draft: {said}")
    elif verb == "exit":
        code = term.wait_exit(60)
        # main's REPL says `hermes --resume ID`; the terminal UI says main's TUI words, `hermes --tui --resume ID`
        # (bare `hermes` is the terminal UI here, so both open it).
        shown = clean(bytes(term.raw).decode("utf-8", "replace").replace("\r\n", "\n"))
        resumes = {f"hermes --resume {sid}" for sid in re.findall(r"hermes (?:--tui )?--resume (\S+)", shown)}
        side.frames.append(f"=== exit status {code}; resume lines: {sorted(resumes)}")
    elif verb == "replay":
        messages = [m for m in side.requests()[-1]["messages"] if m["role"] != "system"]
        side.frames.append("=== the conversation the next turn carried\n" + clean(json.dumps(
            [{"role": m["role"], "content": m.get("content"), "calls": [c["function"]["name"] for c in
                                                                        m.get("tool_calls") or ()]}
             for m in messages], sort_keys=True, ensure_ascii=False)))
    elif verb == "results":  # what the model was told each tool call returned
        rows = [json.dumps(m.get("content"), ensure_ascii=False)
                for body in side.requests()[-1:] for m in body.get("messages", []) if m.get("role") == "tool"]
        side.frames.append("=== tool results in the last request\n" + clean("\n".join(rows)))
    elif verb == "sent":
        texts = [as_intended(user_texts(body)) if side.main else user_texts(body) for body in side.requests()]
        side.frames.append("=== user messages the model received\n" + clean("\n".join(
            f"request {n}: {json.dumps(sent, ensure_ascii=False)}" for n, sent in enumerate(texts, start=1))))
    elif verb == "consent":
        config = (side.run / "home" / "config.yaml").read_text()
        block = re.search(r"^telemetry:\n(?:[ ]+.*\n)+", config, re.M)
        side.frames.append("=== telemetry kept in config.yaml\n" + (block[0] if block else "(none)"))
    else:
        raise ValueError(verb)


def drive(side: Side, steps: tuple[Step, ...], args: list[str], clean: Callable[[str], str]) -> None:
    """Run *steps* against one program started with *args* in a pseudo-terminal, appending to `side.frames`."""
    argv, env = side.command(args)
    with Terminal.spawn(argv, env=env, cwd=side.run / "work", columns=COLUMNS, lines=LINES) as term:
        try:
            for verb, arg in steps:
                act(term, side, verb, arg, clean)
        except Timeout as stop:
            side.frames.append(f"=== driver stopped: {str(stop).splitlines()[0]}\n{clean(term.transcript())}")


def run_plain(side: Side, args: list[str], clean: Callable[[str], str]) -> tuple[str, str, int]:
    """One program started with *args* without a terminal: (stdout, stderr, status), cleaned."""
    argv, env = side.command(args)
    done = subprocess.run(argv, env=env, cwd=side.run / "work", stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=300, check=False)
    return clean(done.stdout), clean(done.stderr), done.returncode
