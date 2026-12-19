"""Slash commands in the terminal UI and the desktop, against `main`'s terminal UI.

`main`'s Ink terminal UI and its desktop send a slash command to the `tui_gateway` server
(`slash.exec`, which forwards the commands that need the composer to `command.dispatch`); the
rewrite's clients send it to `commands.run`. Each side here is that server over stdio
(`python -m tui_gateway.entry`, `python -m hermes.rpc --stdio` as client `tui`), on its own
generated home, with `tests/e2e/fake_provider.py` as the model: one or two turns, then the same
commands in the same order. Each answer is reduced to what the user is shown and what happens next:
the text (`output`, `notice` or the error's message), and the composer prefill or the message sent.

Normalized: the home path, the session id, the provider's port, clock times. Not compared: what
`INTENDED` lists, and `/context`'s token counts while `WAITING` holds (the categories, the window
line, its source and the hint are compared).
"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from main_tree import CHECKOUT, launcher, requires_main, venv
from tests.e2e import fake_provider
from tests.integration.waiting import until

from hermes.core.i18n import Strings
from hermes.services import diagnostics
from hermes.slash import info

pytestmark = requires_main

REPO = Path(__file__).resolve().parents[2]
SCRIPT = [{"text": "Hello there, friend."}, {"text": "Second answer."}, {"text": "Third answer."}]
TITLE = "Fake title"   # what fake_provider answers a request without tools (the title call)

# What a user of the rewrite is shown on purpose instead of `main`'s answer, by command.
INTENDED: dict[str, str] = {
    "/config": "API Key: main's terminal UI answers /config from a slash worker with no agent, so it shows the "
               "key its CLI seeded from OPENAI_API_KEY before resolving the provider (cli.py `show_config`, whose "
               "comment calls the live agent's key the right one). The rewrite shows the key the conversation's "
               "route sends, as main's REPL does with a live agent.",
}
INTENDED["/diff session"] = (
    "main's terminal UI asks its slash worker, which holds no agent, so `/diff session` answers 'No active agent "
    "session.' whatever the checkpoints; the rewrite answers from the conversation's folder and its snapshots, as "
    "main's REPL does with an agent (`_print_session_diff`).")
WAITING = {"/context": "main counts gateway persistence metadata in the conversation and sends different system "
                       "instructions; the counts are compared once the agent's prompt is reconciled "
                       "(tests/differential/test_cli_slash_vs_main.py WAITING)."}


@dataclass
class Server:
    """One side's stdio server and the replies and events it sent."""

    proc: subprocess.Popen[str]
    main: bool
    env: dict[str, str] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    sent: int = 0

    def send(self, method: str, params: dict[str, Any]) -> int:
        assert self.proc.stdin is not None
        self.sent += 1
        frame = {"jsonrpc": "2.0", "id": self.sent, "method": method, "params": params}
        self.proc.stdin.write(json.dumps(frame) + "\n")
        self.proc.stdin.flush()
        return self.sent

    def read(self) -> dict[str, Any]:
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        assert line, f"the {'main' if self.main else 'new'} server exited"
        message = json.loads(line)
        if "id" not in message:
            self.events.append(message)
        return message

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        ident = self.send(method, params)
        while (message := self.read()).get("id") != ident:
            pass
        return message

    def kind(self, message: dict[str, Any]) -> str:
        params = message.get("params") or {}
        return params.get("type", "") if self.main else (params.get("event") or {}).get("kind", "")

    def wait(self, kind: str) -> None:
        start = len(self.events)
        while not any(self.kind(event) == kind for event in self.events[start:]):
            self.read()


@dataclass
class Side:
    """A conversation on one side: open it, run turns, run commands."""

    server: Server
    session: str = ""
    count: int = 0
    created: bool = False   # the rewrite's conversation is stored with its first turn (a command may come first)

    def open(self) -> None:
        if self.server.main:
            self.session = self.server.call("session.create", {})["result"]["session_id"]
        else:
            self.server.call("hello", {"protocol": 1, "client": "tui"})
            self.session = "chat-1"
            self.server.call("session.follow", {"session": self.session})

    def turn(self, text: str) -> None:
        self.count += 1
        if self.server.main:
            self.server.send("prompt.submit", {"session_id": self.session, "text": text})
            self.server.wait("message.complete")
        else:
            create = {} if self.created else {"create": {}}
            self.created = True
            request = {"session": self.session, "request": f"t{self.count}", "text": text, **create}
            self.server.send("turn.send", request)
            self.server.wait("turn.finished")

    def command(self, line: str) -> dict[str, Any]:
        self.count += 1
        word, _, arg = line.partition(" ")
        if self.server.main and word in ("/compress", "/compact") and not arg.startswith("-"):
            return self.compressed(arg.strip())
        if self.server.main and word == "/personality" and arg.strip():   # its client sets it (`config.set`)
            reply = self.server.call("config.set", {"key": "personality", "session_id": self.session,
                                                    "value": arg.strip()})
            value = (reply.get("result") or {}).get("value") or "default"
            return reply if "error" in reply else {"result": {"output": f"personality: {value}"}}
        if self.server.main and line == "/yolo":   # its client toggles the session's bypass itself
            reply = self.server.call("config.set", {"key": "yolo", "session_id": self.session})
            on = (reply.get("result") or {}).get("value") == "1"
            return reply if "error" in reply else {"result": {"output": "yolo on" if on else "yolo off"}}
        if self.server.main:
            reply = self.server.call("slash.exec", {"session_id": self.session, "command": line.lstrip("/")})
            if "use command.dispatch" in (reply.get("error") or {}).get("message", ""):
                # its client sends what slash.exec hands back to `command.dispatch` (ui-tui createSlashHandler)
                reply = self.server.call("command.dispatch", {"session_id": self.session, "name": word.lstrip("/"),
                                                              "arg": arg})
            return reply
        return self.server.call("commands.run", {"session": self.session, "request": f"c{self.count}", "line": line})

    def compressed(self, focus: str) -> dict[str, Any]:
        """`main`'s terminal UI runs `/compress [focus]` itself: `session.compress`, then the summary as its
        client prints it (ui-tui `slash/commands/session.ts`): `✓ headline` (no mark when nothing changed),
        then the token line and any note, indented."""
        reply = self.server.call("session.compress", {"session_id": self.session,
                                                      **({"focus_topic": focus} if focus else {})})
        summary = (reply.get("result") or {}).get("summary") or {}
        if "error" in reply or not summary.get("headline"):
            return reply
        lines = [("" if summary.get("noop") else "✓ ") + summary["headline"]]
        lines += [f"  {summary[key]}" for key in ("token_line", "note") if summary.get(key)]
        return {"result": {"output": "\n".join(lines)}}

    def settled(self) -> None:
        """Until the turn's afterwork is done: `main` marks the session running until its post-turn
        work ends, and both sides title the conversation with a side call after the reply."""
        def ready() -> bool:
            text = shown(self.server.main, self.command("/status"))[0]
            return "Agent Running: No" in text and f"Title: {TITLE}" in text
        until(ready, timeout=60, why="the conversation did not settle")


def shown(main: bool, reply: dict[str, Any]) -> tuple[str, str | None, str | None]:
    """(the text the user reads, the composer's prefill, the message sent next)."""
    if "error" in reply:
        return reply["error"]["message"], None, None
    result = reply["result"]
    if main:
        kind = result.get("type")
        text = result.get("output") if "output" in result else result.get("notice", "")
        return (text or "", result.get("message") if kind == "prefill" else None,
                result.get("message") if kind == "send" else None)
    effect = result.get("effect") or {}
    return result["output"], effect.get("value") if effect.get("kind") == "draft" else None, None


def normalized(text: str, home: Path, session: str) -> str:
    text = text.replace(str(home), "$HOME").replace(session, "$SESSION")
    text = re.sub(r"(?m)^(Session ID: ).+$", r"\1$SESSION", text)   # main's handle is not its stored id
    text = re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:$PORT", text)
    text = re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d(:\d\d)?", "$TIME", text)
    return text


def counts_masked(text: str) -> str:
    return re.sub(r"~ +[\d,]+ tokens ~ +[\d.]+%", "~ N tokens ~ P%", text)


def environ(user: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "BENCH_")) and k != "PYTHONPATH"}
    return env | {"HOME": str(user), "USERPROFILE": str(user), "TZ": "UTC", "NO_COLOR": "1"}


@pytest.fixture(scope="module")
def sides(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Callable[..., tuple[Side, Path, Path]]]:
    """A started side per call, on its own home and provider; stopped at the end of the module."""
    root = tmp_path_factory.mktemp("slash-terminal")
    started: list[tuple[Server, Any, Path]] = []

    def start(main: bool, script: list[dict[str, Any]] = SCRIPT, config: str = "",
              extra: dict[str, str] | None = None) -> tuple[Side, Path, Path]:
        base = root / f"{'main' if main else 'new'}-{len(started)}"
        home, user = base / "home", base / "user"
        home.mkdir(parents=True)
        user.mkdir()
        log = base / "requests.jsonl"
        provider = fake_provider.serve([dict(step) for step in script], log)
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{provider.server_address[1]}/v1\n" + config)
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = environ(user)
        if main:
            env |= {"BENCH_HOME": str(home), "BENCH_CWD": str(home), "HERMES_RUNTIME_DIR": str(base / "runtime")}
            argv = [str(launcher()), str(venv() / "bin" / "python"), "-m", "tui_gateway.entry"]
        else:
            env |= {"HERMES_HOME": str(home)}
            argv = [sys.executable, "-m", "hermes.rpc", "--stdio"]
        env |= extra or {}
        with (base / "stderr").open("w") as errors:
            proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, env=env,
                                    cwd=home, text=True)
        server = Server(proc, main, env)
        started.append((server, provider, base))
        side = Side(server)
        side.open()
        return side, home, log

    yield start
    for server, provider, base in started:
        assert server.proc.stdin is not None
        server.proc.stdin.close()
        try:
            server.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            server.proc.kill()
            server.proc.wait()
        provider.shutdown()
        provider.server_close()
        shutil.rmtree(base / "runtime", ignore_errors=True)


type Answer = tuple[str, str | None, str | None]


def run(sides: Callable[..., tuple[Side, Path, Path]], turns: tuple[str, ...],
        lines: tuple[str, ...], script: list[dict[str, Any]] = SCRIPT,
        config: str = "", ours: dict[str, str] | None = None,
        both: dict[str, str] | None = None) -> list[tuple[str, Answer, Answer]]:
    """*turns*, then *lines*, on both sides: per line, (the line, main's answer, ours), normalized. A
    message `main` hands back to send is sent as its client sends it; the rewrite's server sends it
    itself, and the next line waits for that turn on both sides. *both*: environment for both servers."""
    answers: dict[bool, list[Answer]] = {}
    for main in (True, False):
        side, home, log = sides(main, script, config, (both or {}) | ({} if main else ours or {}))
        LOGS[main] = log
        for text in turns:
            side.turn(text)
        side.settled()
        answers[main] = []
        for n, line in enumerate(lines):
            text, prefill, sent = shown(main, side.command(line))
            if main and sent:
                side.turn(sent)
                side.settled()   # main's server says "session busy" until the turn's after-work ends
            elif not main and answers[True][n][2]:
                side.server.wait("turn.finished")
            answers[main].append((normalized(text, home, side.session), prefill, sent))
    return [(line, answers[True][n], answers[False][n]) for n, line in enumerate(lines)]


LOGS: dict[bool, Path] = {}   # each side's provider log, from the newest `run`


def asked(main: bool) -> list[str]:
    """The newest user message of each turn the side's model was asked (requests with tools)."""
    bodies = [json.loads(line)["body"] for line in LOGS[main].read_text().splitlines()]
    return [next(m["content"] for m in reversed(b["messages"]) if m["role"] == "user")
            for b in bodies if b.get("tools")]


READS = ("/status", "/usage", "/config", "/context")


@pytest.fixture(scope="module")
def reads(sides: Any) -> dict[str, tuple[Answer, Answer]]:
    return {line: (theirs, ours) for line, theirs, ours in run(sides, ("hello",), READS)}


@pytest.mark.parametrize("line", [line for line in READS if line not in INTENDED and line not in WAITING])
def test_a_report_reads_as_in_mains_terminal_ui(reads: Any, line: str) -> None:
    theirs, ours = reads[line]
    assert ours == theirs


def test_config_differs_only_by_the_key_the_route_sends(reads: Any) -> None:
    (theirs, *_), (ours, *_) = reads["/config"]
    key = re.compile(r"(API Key: +)\S+")
    assert key.search(theirs).group(0).endswith("sk-fake-...ests")   # type: ignore[union-attr]
    assert key.search(ours).group(0).endswith("no-key-r...ired")     # type: ignore[union-attr]
    assert key.sub(r"\1KEY", ours) == key.sub(r"\1KEY", theirs)


def test_context_reads_as_in_mains_terminal_ui_but_its_counts(reads: Any) -> None:
    (theirs, *_), (ours, *_) = reads["/context"]
    assert counts_masked(ours) == counts_masked(theirs)


@pytest.mark.xfail(reason=WAITING["/context"], strict=True)
def test_context_counts_match_mains(reads: Any) -> None:
    theirs, ours = reads["/context"]
    assert ours == theirs


def test_undo_then_retry_rewind_as_mains_terminal_ui(sides: Any) -> None:
    """`/undo` takes the newest turn back without asking and puts its text in the composer; `/retry`
    takes the next one back and sends it again; with nothing left both say so."""
    found = run(sides, ("hello", "and again"), ("/undo", "/undo x", "/retry", "/undo 5", "/undo", "/retry"))
    assert found[0][1] == ("↶ Undid 1 turn (2 message(s)). Edit and resubmit, or send a new message.",
                           "and again", None)
    assert found[2][1][2] == "hello"
    for line, theirs, ours in found:
        if theirs[2]:   # main hands the message back for its client to send; the rewrite's server sends it
            theirs = (theirs[0], theirs[1], None)
        assert ours == theirs, line


def test_approvals_and_plan_answer_as_mains_terminal_ui(sides: Any) -> None:
    """`/approvals` shows and saves the profile's mode in main's words; `/plan` sends main's plan-mode
    prompt as the next turn (main hands it to its client to send; the rewrite's server sends it);
    `/yolo` turns the conversation's bypass on, then off."""
    from hermes.slash.workflows import plan_prompt

    lines = ("/approvals", "/approvals off", "/approvals", "/approvals bogus", "/plan add tests", "/yolo", "/yolo")
    found = run(sides, ("hello",), lines)
    assert found[1][1] == ("  Approval mode: off (persistent profile setting).", None, None)
    assert found[4][1] == ("", None, plan_prompt("add tests"))
    assert asked(False)[-1] == asked(True)[-1]
    assert [theirs for _line, theirs, _ours in found[5:]] == [("yolo on", None, None), ("yolo off", None, None)]
    for line, theirs, ours in found:
        if theirs[2]:
            theirs = (theirs[0], theirs[1], None)
        assert ours == theirs, line


LONG = "words to fold " * 300   # long turns, so a summary is smaller than what it replaces
TOKENS = re.compile(r"~[\d,]+ tokens|~[\d,]+ → ~[\d,]+ tokens")


@pytest.fixture(scope="module")
def compressed(sides: Any) -> list[tuple[str, Answer, Answer]]:
    turns = tuple(f"turn {n} of a talk to compress: {LONG}" for n in range(6))
    script = [{"text": f"Answer {n}: " + "reply words " * 200} for n in range(8)]
    return run(sides, turns, ("/compress --aggressive", "/compress", "/queue", "/queue later please",
                              "/q and then this", "/compact"), script)


def test_compress_answers_as_mains_terminal_ui_but_its_token_estimates(compressed: Any) -> None:
    """`--aggressive` is refused in main's words; `/compress` reports the rows it folded as main's
    terminal UI prints the summary; `/queue` with a prompt queues it; `/q` is `/queue` and `/compact` is
    `/compress`, as in main. Bare `/queue` never reaches main's server from its terminal UI: the client lists
    its queue (ui-tui `queueSlash.ts`, words in `i18n/en/slashCmd/core.ts`); ours lists the server's in those
    words (the desktop sends it here), where main's server would say how to use it."""
    (_, theirs_refused, ours_refused), (_, theirs, ours) = compressed[0], compressed[1]
    assert ours_refused == theirs_refused
    assert theirs[0].startswith("✓ Compressed: 12 → ")
    assert (TOKENS.sub("~N tokens", ours[0]), *ours[1:]) == (TOKENS.sub("~N tokens", theirs[0]), *theirs[1:])
    (_, theirs_bare, ours_bare) = compressed[2]
    assert theirs_bare[0] == "usage: /queue <prompt>"
    assert ours_bare[0] == ("Queue is empty.  Usage: /queue <prompt> | /queue list | /queue edit N <prompt> | "
                            "/queue rm N | /queue move FROM TO | /queue clear")
    for line, main_answer, our_answer in compressed[3:5]:
        if main_answer[2]:
            main_answer = (main_answer[0], main_answer[1], None)
        assert our_answer == main_answer, line


def test_compact_is_compress_as_in_mains_terminal_ui(compressed: Any) -> None:
    (_, theirs, ours) = compressed[5]
    assert theirs[0].startswith(("✓ Compressed: ", "No changes from compression: ", "Compression refused"))
    assert (TOKENS.sub("~N tokens", ours[0]), *ours[1:]) == (TOKENS.sub("~N tokens", theirs[0]), *theirs[1:])


@pytest.mark.xfail(reason=WAITING["/context"], strict=True)
def test_compress_token_estimates_match_mains(compressed: Any) -> None:
    (_, theirs, ours) = compressed[1]
    assert ours == theirs


def test_goal_verbs_answer_as_mains_terminal_ui(sides: Any) -> None:
    """`/goal` with no goal, setting one with a contract line (it is sent as the next turn), clearing it:
    main's words. What follows a judged turn is in tests/e2e/test_rpc_goals.py: main's terminal-UI server
    run standalone never judges (its shared gateway does, `gateway/run_goals.py`)."""
    lines = ("/goal", "/goal add tests pass", "/goal write a haiku about the sea\nverify: count the syllables",
             "/goal clear", "/goal clear")
    found = run(sides, ("hello",), lines, config="goals:\n  max_turns: 1\n")
    assert found[2][1][0].startswith("⊙ Goal set (1-turn budget): write a haiku about the sea")
    for line, theirs, ours in found[:4]:
        if theirs[2]:
            theirs = (theirs[0], theirs[1], None)
        assert ours == theirs, line
    # main's standalone server does not always persist the first clear (its goals module drops a write while
    # its store cache warms, hermes_cli/goals.py `_warn_dropped_write`; seen in 2 of 4 runs), so its second
    # answer varies between "No active goal." and "✓ Goal cleared." again. Ours stores every clear.
    assert found[4][2] == ("No active goal.", None, None)


def test_personality_answers_as_mains_terminal_ui(sides: Any) -> None:
    """Bare: the list as main's CLI prints it; a name is saved and marked; an unknown one is refused with
    what exists; `none` clears it."""
    lines = ("/personality", "/personality Pirate", "/personality", "/personality bogus", "/personality none",
             "/whoami")
    found = run(sides, ("hello",), lines)
    assert found[1][1] == ("personality: Pirate", None, None)
    for line, theirs, ours in found:
        assert ours == theirs, line


# The network cut (a dead proxy, as tests/differential/test_cli_version_vs_main.py does), so the update status
# that needs GitHub is unknown on both sides instead of racing it; the fake provider stays reachable.
OFFLINE = {"HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9",
           "http_proxy": "http://127.0.0.1:9", "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}


def test_version_prints_what_hermes_version_prints(sides: Any) -> None:
    """`/version` in the terminal UI is `hermes --version` on the same install and home, on each side (main's
    terminal UI runs it in its slash worker: `_print_version_info(check_updates=True)`). The two installs differ
    (version, commit, directory), so across sides the report's rows are compared, not their values; the values
    themselves are compared with main's on generated installs in tests/differential/test_cli_version_vs_main.py."""
    printed: dict[bool, list[str]] = {}
    for main in (True, False):
        side, home, _log = sides(main, extra=OFFLINE)
        text = shown(main, side.command("/version"))[0]
        argv = ([str(launcher()), str(venv() / "bin" / "python"), "-m", "hermes_cli.main", "--version"] if main
                else [str(Path(sys.executable).parent / "hermes"), "--version"])
        cli = subprocess.run(argv, env=side.server.env, cwd=home, capture_output=True, text=True, timeout=120)
        assert text == cli.stdout.rstrip("\n"), "main" if main else "new"
        printed[main] = text.splitlines()
    assert printed[True][0].startswith("Hermes Agent v") and printed[False][0].startswith("Hermes Agent v")
    rows = {main: [line.partition(":")[0] for line in lines[1:5]] for main, lines in printed.items()}
    assert rows[False] == rows[True] == ["Install directory", "Install method", "Python", "OpenAI SDK"]


def test_tools_answer_as_mains_terminal_ui(sides: Any) -> None:
    """Bare `/tools` lists every tool by toolset with its first sentence, deferred ones included; `list` says
    which toolsets the terminal has on; `enable`/`disable` without names say how to use them.

    INTENDED: main's terminal UI answers bare `/tools` from its slash worker, which lists the tools of the
    classic CLI's configuration (there `video_analyze`, a toolset new sessions leave off) instead of the
    conversation's; its own code calls the session's catalog the right one when it can reach it
    (`show_tools`: `session_tools()`). The rewrite lists the conversation's tools: the terminal UI's session
    also has `manage_catalog`, and no `video_analyze`."""
    found = run(sides, ("hello",), ("/tools", "/tools list", "/tools disable", "/tools enable"))
    (_, theirs, ours), rest = found[0], found[1:]
    video = ("\n  [video]\n    * video_analyze        - Analyze a video from a URL or local file path using a "
             "multimodal AI model.\n")
    catalog = ("\n  [catalog]\n    * manage_catalog       - Find and install Hermes catalog plugins and hub skills "
               "for the user.\n")
    assert video in theirs[0] and catalog in ours[0]
    total = re.compile(r"Total: (\d+) tools")
    assert total.search(ours[0]).group(1) == total.search(theirs[0]).group(1)   # type: ignore[union-attr]
    assert ours[0].replace(catalog, "") == theirs[0].replace(video, "")
    assert found[1][2] == found[1][1]   # /tools list
    # `enable`/`disable` never reach main's server: its terminal UI answers them (ui-tui slash/commands/ops.ts),
    # so the comparison is with that client's words.
    assert CHECKOUT is not None
    words = (CHECKOUT / "ui-tui/src/i18n/en/slashCmd/ops.ts").read_text()
    for line, _theirs, ours_now in rest[1:]:
        sub = line.split()[1]
        client = [re.search(rf"{key}: \(subcommand: string\) => `([^`]+)`", words).group(1)   # type: ignore[union-attr]
                  .replace("${subcommand}", sub) for key in ("usage", "builtinExample", "mcpExample")]
        assert ours_now == ("\n".join(client), None, None), line


def test_bg_answers_as_mains_terminal_ui(sides: Any) -> None:
    """`/bg <prompt>` says the task started, and the separate conversation's answer arrives later on this one's
    stream as `[bg <task>] <answer>`. main's terminal UI draws both from `prompt.background` and its
    `background.complete` event (ui-tui slash/commands/session.ts, createGatewayEventHandler.ts)."""
    shown: dict[bool, tuple[str, str]] = {}
    for main in (True, False):
        side, _home, _log = sides(main)
        side.turn("hello")
        side.settled()
        mark = len(side.server.events)
        if main:
            reply = side.server.call("prompt.background", {"session_id": side.session, "text": "summarize the logs"})
            task = reply["result"]["task_id"]
            started = f"bg {task} started"
            side.server.wait("background.complete")
            event = next(e for e in side.server.events[mark:] if side.server.kind(e) == "background.complete")
            done = f"[bg {event['params']['payload']['task_id']}] {event['params']['payload']['text']}"
        else:
            started = shown_text = side.command("/bg summarize the logs")["result"]["output"]
            task = shown_text.split()[1]
            side.server.wait("notice")
            event = next(e for e in side.server.events[mark:] if side.server.kind(e) == "notice")
            done = event["params"]["event"]["text"]
        shown[main] = (started.replace(task, "$TASK"), done.replace(task, "$TASK"))
    assert shown[True] == ("bg $TASK started", "[bg $TASK] Second answer.")
    assert shown[False] == shown[True]


def _repository(folder: Path) -> Path:
    """A repository with one unstaged edit, one staged new file and one untracked file."""
    folder.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main"]
    subprocess.run([*git, "init", "-q"], cwd=folder, check=True)
    (folder / "notes.txt").write_text("one\ntwo\nthree\n")
    subprocess.run([*git, "add", "notes.txt"], cwd=folder, check=True)
    subprocess.run([*git, "commit", "-qm", "first"], cwd=folder, check=True)
    (folder / "notes.txt").write_text("one\n2\nthree\nfour\n")
    (folder / "staged.txt").write_text("staged\n")
    subprocess.run([*git, "add", "staged.txt"], cwd=folder, check=True)
    (folder / "loose.txt").write_text("loose\n")
    return folder


DIFFS = ("/diff", "/diff --stat", "/diff staged", "/diff all", "/diff notes.txt", "/diff staged.txt --stat",
         "/diff session")


def test_diff_answers_as_mains_terminal_ui(sides: Any, tmp_path: Path) -> None:
    """`/diff` in each mode, `--stat`, a path, and `session` with checkpoints off, in a folder holding a git
    repository: main's terminal UI prints its slash worker's CLI text (`_handle_diff_command`) for the folder
    it was launched in; the rewrite reads the conversation's folder."""
    answers: dict[bool, list[str]] = {}
    for main in (True, False):
        repo = _repository(tmp_path / ("main" if main else "new"))
        # main's slash worker runs in its server's folder (tui_gateway/slash_worker_client.py), the user's
        # launch folder, which `b.sh` takes from BENCH_CWD.
        side, home, _log = sides(main, extra={"BENCH_CWD": str(repo)} if main else None)
        if main:
            side.turn("hello")
        else:
            side.count += 1
            side.server.send("turn.send", {"session": side.session, "request": "t1", "text": "hello",
                                           "create": {"cwd": str(repo)}})
            side.server.wait("turn.finished")
        answers[main] = [normalized(shown(main, side.command(line))[0], home, side.session) for line in DIFFS]
    assert "Unstaged:" in answers[True][0] and "+ loose.txt" in answers[True][0] and "+four" in answers[True][0]
    assert answers[False][:-1] == answers[True][:-1]
    assert answers[True][-1] == "  No active agent session."
    assert answers[False][-1].startswith("  Checkpoints are not enabled, so there's no session baseline.\n"), \
        INTENDED["/diff session"]


def test_pause_answers_as_mains_terminal_ui(sides: Any) -> None:
    """`/pause` engages the emergency stop, again says it already is, with a reason replaces it; `/pause off`
    lifts it, and again says it was not on (main's `agent.estop.pause_command`, printed by its slash worker)."""
    found = run(sides, ("hello",), ("/pause", "/pause", "/pause maintenance", "/pause", "/pause off", "/pause off"))
    assert found[0][1][0].startswith("  ⏸️ Paused. New cron/kanban/gateway work is on hold")
    assert found[3][1][0] == "  ⏸️ Hermes is already paused (reason: maintenance). Use `/pause off` to resume."
    for line, theirs, ours in found:
        assert ours == theirs, line


BASE_LINES = ("/history", "/busy", "/busy queue", "/busy status", "/busy nonsense", "/reasoning", "/reasoning hide",
              "/reasoning", "/reasoning full", "/reasoning bogus", "/autoprune status", "/profile", "/help")


def test_the_shared_commands_answer_as_mains_terminal_ui(sides: Any) -> None:
    """The commands every surface shares, after one turn: the transcript, the busy-input mode and the reasoning
    display (each set, read back and refused), the disk advisor's status, the profile, the help page."""
    # main's generated home has no skills installed; the rewrite reads its bundled skills from the install,
    # so its side is pointed at an empty bundle for the help page's skill count to compare.
    found = run(sides, ("hello",), BASE_LINES, ours={"HERMES_BUNDLED_SKILLS": "/nonexistent/bundled-skills"})
    # With no mode saved, main's terminal UI queues and its `/busy` says so (`session_busy_mode`, Ink's
    # TUI_BUSY_DEFAULT); the slash worker this harness asks says interrupt. So bare `/busy` reads as main's
    # `/busy status` once queue is set.
    (_, theirs_bare, ours_bare), (_, theirs_status, _) = found[1], found[3]
    assert "interrupt" in theirs_bare[0] and ours_bare == theirs_status
    # main's terminal UI draws /help itself (Ink `core.ts`), so the classic prompt's four key hints its server
    # prints after the list never reach a terminal UI user; the rewrite's server leaves them out for `tui`.
    (_, theirs_help, ours_help) = found[-1]
    english = Strings.for_profile(Path("/nonexistent"), {}, {})
    hints, theirs_list = _unwrapped(" ".join(english(key) for key in info.HINTS)), _unwrapped(theirs_help[0])
    assert theirs_list.endswith(hints) and _unwrapped(ours_help[0]) == theirs_list.removesuffix(hints).rstrip()
    found = [found[0], *found[2:-1]]
    differ = [(line, theirs, ours) for line, theirs, ours in found
              if _unwrapped(_disk_masked(ours[0])) != _unwrapped(_disk_masked(theirs[0])) or ours[1:] != theirs[1:]]
    assert not differ, "\n\n".join(f"{line}\n--- main\n{theirs[0]}\n--- new\n{ours[0]}"
                                    for line, theirs, ours in differ)


def _unwrapped(text: str) -> str:
    """main's slash worker prints through a Rich console 80 columns wide, which breaks long help lines; the
    rewrite sends whole lines for the terminal to wrap at its own width. Whitespace runs compare as one."""
    return " ".join(text.split())


def _disk_masked(text: str) -> str:
    return re.sub(r"[\d.]+ GB free of [\d.]+ GB", "N GB free of M GB", text)   # the shared disk moves


def test_history_with_a_tool_call_reads_as_mains_terminal_ui(sides: Any) -> None:
    """A turn that called a tool: the assistant row that only called it is left out, the tool row reads as its
    call's argument preview, then the reply."""
    script = [{"tool_calls": [{"name": "write_file", "arguments": {"path": "notes.txt", "content": "hello\n"}}]},
              {"text": "Wrote it."}, {"text": TITLE}]
    found = run(sides, ("write a note",), ("/history",), script=script)
    (_, theirs, ours), = found
    assert theirs[0].splitlines()[2:] == ["[You #1] write a note", "[Tool #2] notes.txt", "[Hermes #3] Wrote it."]
    assert ours == theirs



SUBCOMMAND_LINES = ("/curator", "/curator status", "/curator pin no-such-skill", "/curator bogus", "/kanban",
                    "/kanban help", "/kanban list", '/kanban create "Walk the coast"', "/kanban ls", "/kanban stats",
                    "/kanban show", "/kanban bogus")
USAGE_WORDS = ("main's /curator and /kanban parse with a bare argparse parser (`cli_main`, `run_slash`), so a usage "
               "error reads in argparse's words with the parser named /kanban; the rewrite runs `hermes curator` and "
               "`hermes kanban` themselves, so it reads in their words, which main's own CLI prints for the same "
               "mistake (`hermes curator bogus`), under main's `⚠ /kanban usage error` heading.")
INTENDED |= dict.fromkeys(("/curator bogus", "/kanban show", "/kanban bogus"), USAGE_WORDS)
CLI_CURATOR = ("`hermes curator status` and `pin`, which /curator runs, compared word for word (no board masking): "
               "`curator: ENABLED`, runs, intervals, managed-skill counts, and a pin for a skill main does not know "
               "(cli-v1's curator parity, tests/differential/test_cli_curator_vs_main.py).")
WAITING |= dict.fromkeys(("/curator", "/curator status", "/curator pin no-such-skill"), CLI_CURATOR)


def _board(text: str) -> str:
    """Card ids are random and the oldest card's age is the clock's."""
    return re.sub(r"(Oldest ready task age: )\d+s", r"\1Ns", re.sub(r"\bt_[0-9a-f]+\b", "t_$ID", text))


@pytest.fixture(scope="module")
def subcommands(sides: Any) -> dict[str, tuple[Answer, Answer]]:
    found = run(sides, ("hello",), SUBCOMMAND_LINES, ours={"HERMES_BUNDLED_SKILLS": "/nonexistent/bundled-skills"})
    return {line: ((_board(theirs[0]), *theirs[1:]), (_board(ours[0]), *ours[1:])) for line, theirs, ours in found}


@pytest.mark.parametrize("line", [line for line in SUBCOMMAND_LINES if line not in INTENDED and line not in WAITING])
def test_curator_and_kanban_answer_as_mains_terminal_ui(subcommands: Any, line: str) -> None:
    """`/kanban` is `hermes kanban` (main ran its handler set in-process): the board's curated help, a created card
    listed, the counts; nothing on the profile's real board (each side's board is in its own generated home)."""
    theirs, ours = subcommands[line]
    assert _unwrapped(ours[0]) == _unwrapped(theirs[0]) and ours[1:] == theirs[1:]


@pytest.mark.parametrize("line", [line for line in SUBCOMMAND_LINES if line in INTENDED])
def test_curator_and_kanban_usage_errors_are_marked_as_in_main(subcommands: Any, line: str) -> None:
    (theirs, *_), (ours, *_) = subcommands[line]
    heading = "⚠ /kanban usage error\n" if line.startswith("/kanban") else ""
    assert theirs.startswith(heading) and ours.startswith(heading)
    assert "is not a `hermes" in ours or "the following arguments are required: task_id" in ours


@pytest.mark.parametrize("line", [line for line in SUBCOMMAND_LINES if line in WAITING])
def test_curator_reads_as_mains(subcommands: Any, line: str) -> None:
    theirs, ours = subcommands[line]
    assert ours == theirs


CRON_LINES = ("/cron", "/cron list", '/cron add "every 2h" "Check server status" --name nightly', "/cron",
              "/cron list", "/cron list --all", "/cron pause nightly", "/cron list --all", "/cron run nightly",
              "/cron resume nightly",
              "/cron edit nightly --schedule 'every 4h'", "/cron pause", "/cron add", '/cron add "every 2h"',
              "/cron add 'every 1h' ping --repeat soon", "/cron bogus", "/cron remove nightly", "/cron list")


def _jobs(text: str) -> str:
    """Job ids are random; next runs are the clock's."""
    text = re.sub(r"\b[0-9a-f]{12}\b", "$JOB", text)
    return re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?([+-]\d\d:\d\d)?", "$WHEN", text)


def test_cron_answers_as_mains_terminal_ui(sides: Any) -> None:
    """`/cron`: main's classic CLI form (its terminal UI ran it through its private CLI): the card and the jobs, the
    list, a job added, paused (a run-now then refused, main 63f09c2d2c), resumed and removed by name (edit takes an
    exact id in both), each usage line."""
    found = run(sides, ("hello",), CRON_LINES)
    differ = [(line, theirs, ours) for line, theirs, ours in found
              if _jobs(ours[0]) != _jobs(theirs[0]) or ours[1:] != theirs[1:]]
    assert not differ, "\n\n".join(f"{line}\n--- main\n{theirs[0]}\n--- new\n{ours[0]}"
                                    for line, theirs, ours in differ)


BACKUP_LINES = ("/backup", "/backup bogus", "/backup snapshot", "/backup snapshot create first", "/backup snapshot ls",
                "/backup snapshot prune x", "/backup snapshot prune 5", "/backup snapshot restore 1",
                "/backup snapshot rewind", "/backup snapshot bogus", "/backup export -o", "/backup import",
                "/backup import --name", "/backup import /nonexistent/shared.tar.gz")


def _snapshots(text: str) -> str:
    """Snapshot ids carry the clock; each home holds different state files, so the count and size columns differ."""
    text = re.sub(r"\d{8}-\d{6}", "$STAMP", text)
    return re.sub(r"(\$STAMP-first)\s+\d+\s+[\d.]+ (B|KB|MB)", r"\1 N SIZE", text)


def test_backup_answers_as_mains_terminal_ui(sides: Any) -> None:
    """`/backup`: main's classic CLI form (snapshot list, create, prune; export and import usage and refusals), with
    `snapshot restore` refused as main's terminal UI refuses it."""
    found = run(sides, ("hello",), BACKUP_LINES)
    differ = [(line, theirs, ours) for line, theirs, ours in found
              if _snapshots(ours[0]) != _snapshots(theirs[0]) or ours[1:] != theirs[1:]]
    assert not differ, "\n\n".join(f"{line}\n--- main\n{theirs[0]}\n--- new\n{ours[0]}"
                                    for line, theirs, ours in differ)
    assert "first" in found[4][1][0]


@pytest.mark.parametrize("config", ["", "mcp_servers:\n  docs:\n    url: http://127.0.0.1:9/mcp\n"
                                        "  files:\n    command: npx\n    args: [files-server]\n    enabled: false\n"],
                         ids=["none", "two"])
def test_mcp_lists_the_servers_as_mains_terminal_ui(sides: Any, config: str) -> None:
    """main's REPL opens a picker for `/mcp`; its terminal UI's private CLI has no terminal, so it lists the servers."""
    (_, theirs, ours), = run(sides, ("hello",), ("/mcp",), config=config)
    assert ours == theirs


def test_footer_answers_as_mains_terminal_ui(sides: Any) -> None:
    """`/footer` toggles the runtime footer chats show (`display.runtime_footer.enabled`), saved to config.yaml."""
    lines = ("/footer status", "/footer", "/footer status", "/footer off", "/footer bogus", "/footer on")
    found = run(sides, ("hello",), lines)
    assert found[2][1][0] == "  Runtime footer: ON\n  Fields: model, context_pct, cwd"
    for line, theirs, ours in found:
        assert ours == theirs, line


def test_steer_answers_as_mains_terminal_ui(sides: Any) -> None:
    """`/steer` alone is its usage error; with no turn running the prompt is sent as the next turn and answered
    (`main`'s `_cmd_steer`: an idle agent's steer would wait for a later turn's tool call, #64578)."""
    found = run(sides, ("hello",), ("/steer", "/steer keep it short"))
    assert found[0][1] == ("usage: /steer <prompt>", None, None)
    assert found[1][1] == ("No agent running; sent as next turn: keep it short", None, "keep it short")
    for line, theirs, ours in found:
        assert ours[:2] == theirs[:2], line
    assert asked(False)[-1] == asked(True)[-1] == "keep it short"


REVIEW_OFF = "auxiliary:\n  background_review:\n    enabled: false\n"
SAVE = {"tool_calls": [{"name": "memory", "arguments": {"target": "user", "operations": [
    {"action": "add", "content": "Likes green tea."}]}}]}
FOCUS_ASKED = "The user explicitly requested this review with the following focus"


def _refined(side: Side, log: Path) -> tuple[str, str, str, str]:
    """`/refine` before anything is said, then after one turn `/refine <focus>`: the two answers, the review's
    "💾 ..." line when it is done (main: `review.summary`; the rewrite: a notice), and the focus paragraph the
    review's request ends with."""
    server = side.server
    before = shown(server.main, side.command("/refine"))[0]
    side.turn("I like green tea.")
    side.settled()
    mark = len(server.events)
    started = shown(server.main, side.command("/refine remember my drinks"))[0]

    def summary() -> str | None:
        for event in server.events[mark:]:
            params = event.get("params") or {}
            if server.main and params.get("type") == "review.summary":
                return str(params["payload"]["text"])
            if not server.main and (params.get("event") or {}).get("kind") == "notice":
                text = str(params["event"]["text"])
                if text.startswith("💾"):
                    return text
        return None

    while (said := summary()) is None:
        server.read()
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    asked = [m["content"] for body in bodies for m in body.get("messages", [])
             if m.get("role") == "user" and FOCUS_ASKED in str(m.get("content"))]
    return before, started, said, str(asked[-1])[str(asked[-1]).index(FOCUS_ASKED):] if asked else ""


def test_refine_answers_as_mains_terminal_ui(sides: Any) -> None:
    """`/refine [focus]` reviews the conversation now, with automatic reviews turned off (main #87250: `enabled:
    false` stops only the automatic ones), the focus put ahead of the review's instructions in main's words; what it
    saved is reported when done. Before anything is said there is nothing to refine."""
    found = {}
    for main in (True, False):
        side, _home, log = sides(main, [{"text": "Noted."}, SAVE, {"text": "Saved."}], REVIEW_OFF)
        found[main] = _refined(side, log)
    assert found[True][1] == ("⚗ Reviewing this conversation in the background (focus: remember my drinks) — any "
                              "memory/skill updates will be reported when done.")
    assert found[True][2].startswith("💾 Self-improvement review: ")
    assert "focus — prioritize it over the general instructions above:\nremember my drinks" in found[True][3]
    assert found[False] == found[True]


def test_refine_while_a_turn_runs_answers_as_mains_terminal_ui(sides: Any) -> None:
    """`/refine` while the conversation's turn runs is refused until it ends, in main's words."""
    found = {}
    for main in (True, False):
        hold = threading.Event()
        side, _home, _log = sides(main, [{"text": "Held.", "until": hold}])
        server = side.server
        try:
            if main:
                server.send("prompt.submit", {"session_id": side.session, "text": "hello"})
            else:
                server.send("turn.send", {"session": side.session, "request": "t-held", "text": "hello", "create": {}})
                side.created = True
            until(lambda side=side: "Agent Running: Yes" in shown(side.server.main, side.command("/status"))[0],
                  timeout=60, why="the turn never started")
            found[main] = shown(server.main, side.command("/refine"))
        finally:
            hold.set()
        server.wait("message.complete" if main else "turn.finished")
    assert found[True] == ("Agent is running — wait for the turn to finish, then /refine.", None, None)
    assert found[False] == found[True]


def _alive(pid: int) -> bool:
    stat = Path(f"/proc/{pid}/stat")
    try:
        return stat.read_text().rsplit(")", 1)[1].split()[0] not in ("Z", "X")
    except (FileNotFoundError, IndexError):
        return False


def test_stop_ends_the_conversations_background_processes_as_mains_terminal_ui(sides: Any) -> None:
    """`/stop` between turns ends the background process the conversation started, as main's terminal UI does
    (its server's `_mirror_stop`); a second /stop finds none. The words differ on purpose: main's answer comes
    from its slash worker, a separate process that cannot see the server's processes, so it says "No running
    background processes." while its server kills one; the rewrite says what it stopped in main's own words
    for it (`_stop_background_work`: "Stopping 1 background process(es)...", "✅ Stopped 1 process(es).")."""
    script = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 300", "background": True}}]},
              {"text": "Started it."}, {"text": TITLE}]
    found = run(sides, ("start a sleeper",), ("/stop", "/stop"), script=script)
    (_, theirs, ours), (_, theirs_again, ours_again) = found
    for main in (True, False):
        bodies = [json.loads(line)["body"] for line in LOGS[main].read_text().splitlines()]
        result = next(m for body in bodies for m in body.get("messages", []) if m.get("role") == "tool")
        started = json.loads(result["content"])
        assert started["output"] == "Background process started"
        assert not _alive(int(started["pid"])), f"{'main' if main else 'the rewrite'} left the process running"
    assert theirs == ("  No running background processes.", None, None)
    assert ours == ("  Stopping 1 background process(es)...\n  ✅ Stopped 1 process(es).", None, None)
    assert ours_again == theirs_again == ("  No running background processes.", None, None)



def _workspace_files(stat: str) -> list[str]:
    """A diff stat's file rows, without the server's own files: the conversation works in the profile folder here,
    whose database and desktop state each side writes in its own way."""
    rows = [line.split("|")[0].strip() for line in stat.splitlines() if "|" in line]
    return [row for row in rows if not row.startswith(("state.db", "desktop/", "logs/", "sessions/"))]


@pytest.mark.parametrize("enabled", [True, False])
def test_rollback_list_and_diff_answer_as_mains_server(sides: Any, tmp_path: Path, enabled: bool) -> None:
    """`rollback.list` and `rollback.diff`, the methods main's terminal UI and desktop draw `/rollback` from: in a
    project folder (not the profile's) holding a file, after a turn that wrote a new one, the same checkpoint (its
    reason, a full hash, an ISO time) and the same changed file since it; with checkpoints off main's
    `enabled: false` and no rows."""
    found = {}
    for main in (True, False):
        work = tmp_path / ("main" if main else "new")
        work.mkdir()
        (work / "notes.txt").write_text("first\n")
        script = [{"tool_calls": [{"name": "write_file",
                                   "arguments": {"path": str(work / "added.txt"), "content": "second\n"}}]},
                  {"text": "Wrote it."}, {"text": TITLE}]
        side, _home, log = sides(main, script, "checkpoints:\n  enabled: true\n" if enabled else "",
                                  {"BENCH_CWD": str(work)} if main else None)
        if main:
            side.turn("rewrite the note")
        else:   # the rewrite's conversation is created in the project folder (main's: its process's folder)
            side.count += 1
            side.server.send("turn.send", {"session": side.session, "request": "t1", "text": "rewrite the note",
                                           "create": {"cwd": str(work)}})
            side.server.wait("turn.finished")
        side.settled()
        key = {"session_id": side.session} if main else {"session": side.session}
        listed = side.server.call("rollback.list", key)["result"]
        rows = listed["checkpoints"]
        diffed = side.server.call("rollback.diff", {**key, "hash": rows[0]["hash"]})["result"] if rows else None
        tool = [m for line in log.read_text().splitlines() for m in json.loads(line)["body"].get("messages", [])
                if m.get("role") == "tool"]
        assert (work / "added.txt").read_text() == "second\n", tool
        found[main] = (listed["enabled"], [(row["message"], bool(re.fullmatch(r"[0-9a-f]{40}", row["hash"])),
                                            bool(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d",
                                                              row["timestamp"]))) for row in rows],
                       None if diffed is None else _workspace_files(diffed["stat"]),
                       None if diffed is None else "+second" in diffed["diff"])
    assert found[False] == found[True]
    assert found[True][0] is enabled and (found[True][1] == [("before write_file", True, True)]) is enabled
    assert found[True][2:] == ((["added.txt"], True) if enabled else (None, None))


def test_rollback_restore_answers_as_mains_server(sides: Any, tmp_path: Path) -> None:
    """`rollback.restore`, what main's terminal UI and desktop run when a checkpoint is picked: in a project folder,
    after a turn that read and rewrote two files, one file is put back (the conversation keeps its turn), then the
    whole folder to the same checkpoint (the turn that made it is taken back with it, main's `history_removed`).
    The same files, the same checkpoint words, the same turn taken back."""
    found = {}
    for main in (True, False):
        work = tmp_path / ("main" if main else "new")
        work.mkdir()
        (work / "notes.txt").write_text("first\n")
        (work / "plan.txt").write_text("keep\n")
        script = [{"tool_calls": [{"name": "read_file", "arguments": {"path": str(work / name)}}
                                  for name in ("notes.txt", "plan.txt")]},
                  {"tool_calls": [{"name": "write_file", "arguments": {"path": str(work / "notes.txt"),
                                                                       "content": "second\n"}},
                                  {"name": "write_file", "arguments": {"path": str(work / "plan.txt"),
                                                                       "content": "changed\n"}}]},
                  {"text": "Rewrote them."}, {"text": TITLE}]
        side, _home, _log = sides(main, script, "checkpoints:\n  enabled: true\n",
                                  {"BENCH_CWD": str(work)} if main else None)
        if main:
            side.turn("rewrite the notes")
        else:   # the rewrite's conversation is created in the project folder (main's: its process's folder)
            side.count += 1
            side.server.send("turn.send", {"session": side.session, "request": "t1", "text": "rewrite the notes",
                                           "create": {"cwd": str(work)}})
            side.server.wait("turn.finished")
        side.settled()
        key = {"session_id": side.session} if main else {"session": side.session}
        target = side.server.call("rollback.list", key)["result"]["checkpoints"][0]["hash"]
        one = side.server.call("rollback.restore", {**key, "hash": target, "file_path": "notes.txt"})["result"]
        after_one = ((work / "notes.txt").read_text(), (work / "plan.txt").read_text())
        whole = side.server.call("rollback.restore", {**key, "hash": target})["result"]
        found[main] = (
            (one["success"], one["restored_to"] == target[:8], one["reason"], one["file"],
             one.get("history_removed", 0)),
            after_one,
            (whole["success"], whole["restored_to"] == target[:8], whole["reason"], whole["history_removed"] > 0),
            ((work / "notes.txt").read_text(), (work / "plan.txt").read_text()))
    assert found[True] == ((True, True, "before write_file", "notes.txt", 0), ("first\n", "changed\n"),
                           (True, True, "before write_file", True), ("first\n", "keep\n"))
    assert found[False] == found[True]


def _skill(home: Path, name: str, about: str) -> None:
    folder = home / "skills" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {about}\n---\n\n# {name}\n\nDo the thing.\n")


def _reloaded(side: Side) -> str:
    """`/reload skills` as each terminal UI sends it (`main`'s client calls `skills.reload` itself)."""
    if side.server.main:
        return shown(True, side.server.call("skills.reload", {"session_id": side.session}))[0]
    return shown(False, side.command("/reload skills"))[0]


def test_reload_skills_answers_as_mains_terminal_ui(sides: Any) -> None:
    """`/reload skills` compares a fresh scan with the skill commands the client was last offered (its command
    list at start, then each reload): a skill installed since is added, a deleted one removed, with the count."""
    found = {}
    for main in (True, False):
        side, home, _log = sides(main)
        side.turn("hello")
        side.settled()
        if main:   # `main`'s `hermes` launcher installs the bundled skills before it starts this server
            subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c",
                            "from tools.skills_sync import sync_skills; sync_skills(quiet=True)"],
                           env=side.server.env, cwd=home, check=True, capture_output=True)
        side.server.call(*(("commands.catalog", {"session_id": side.session}) if main
                           else ("commands.list", {"session": side.session})))
        _skill(home, "tea-brewer", "Brew green tea at the right heat.")
        found[main] = [_reloaded(side), _reloaded(side)]
        shutil.rmtree(home / "skills" / "tea-brewer")
        found[main].append(_reloaded(side))
    assert found[True] == ["Reloading skills...\nAdded skills:\n  - tea-brewer\n40 skill(s) available",
                           "Reloading skills...\nNo new skills detected.\n40 skill(s) available",
                           "Reloading skills...\nRemoved skills:\n  - tea-brewer\n39 skill(s) available"]
    assert found[False] == found[True]


def test_plugin_commands_are_listed_as_in_mains_terminal_ui(sides: Any) -> None:
    """An enabled plugin's slash commands are in the command list the terminal UI and the desktop complete from,
    under main's "Plugin commands" heading (main's `commands.catalog`; the rewrite's `commands.list`)."""
    listed = {}
    for main in (True, False):
        side, _home, _log = sides(main, config="plugins:\n  enabled: [disk-cleanup]\n")
        if main:
            catalog = side.server.call("commands.catalog", {"session_id": side.session})["result"]
            listed[main] = [tuple(pair) for category in catalog["categories"] if category["name"] == "Plugin commands"
                            for pair in category["pairs"]]
        else:
            commands = side.server.call("commands.list", {"session": side.session})["result"]["commands"]
            listed[main] = [(f"/{c['name']}", c["description"]) for c in commands if c["category"] == "Plugin commands"]
    assert listed[True] == [("/disk-cleanup", "Track and clean up ephemeral Hermes session files.")]
    assert listed[False] == listed[True]



def _merged_tree_again(repo: Path) -> None:
    """A second clean merged tree, `.worktrees/again`, for a conversation to work in."""
    subprocess.run(["git", "worktree", "add", "-q", "-b", "again", str(repo / ".worktrees" / "again")], cwd=repo,
                   check=True)


def _merged_tree(repo: Path) -> None:
    """A clean `.worktrees/feature` tree whose branch is merged into main: what a prune reclaims."""
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "stash", "-q", "--include-untracked"], cwd=repo, check=True)
    subprocess.run([*git, "worktree", "add", "-q", "-b", "feature", str(repo / ".worktrees" / "feature")], cwd=repo,
                   check=True)


WORKTREE_LINES = ("/worktree", "/worktree list", "/worktree bogus", "/worktree prune --dry-run", "/worktree prune",
                  "/worktree list")


def test_worktree_answers_as_mains_terminal_ui(sides: Any, tmp_path: Path) -> None:
    """`/worktree` status, list and prune in the conversation's repository, and outside one: main's terminal UI
    prints its slash worker's CLI text (`_handle_worktree_command`) for the folder it was launched in; the rewrite
    reads the conversation's folder. A clean merged tree is reclaimed; `/worktree new` is not built."""
    answers: dict[bool, list[str]] = {}
    status: dict[bool, str] = {}
    for main in (True, False):
        repo = _repository(tmp_path / ("main" if main else "new"))
        _merged_tree(repo)
        side, home, _log = sides(main, extra={"BENCH_CWD": str(repo)} if main else None)
        if main:
            side.turn("hello")
        else:
            side.count += 1
            side.server.send("turn.send", {"session": side.session, "request": "t1", "text": "hello",
                                           "create": {"cwd": str(repo)}})
            side.server.wait("turn.finished")
        answers[main] = [re.sub(r"\b[0-9a-f]{7,40}\b", "$SHA", normalized(
            shown(main, side.command(line))[0], home, side.session).replace(str(repo), "$REPO"))
            for line in WORKTREE_LINES]   # each side's repository has its own commit ids
        outside, ohome, _ = sides(main)
        outside.turn("hello")
        answers[main] += [normalized(shown(main, outside.command(line))[0], ohome, outside.session)
                          for line in ("/worktree", "/worktree list", "/worktree new")]
        # a conversation working inside a tree: a prune leaves that tree (main: in use by its worker's folder)
        _merged_tree_again(repo)
        inside, _ihome, _ = sides(main, extra={"BENCH_CWD": str(repo / ".worktrees" / "again")} if main else None)
        if main:
            inside.turn("hello")
        else:
            inside.count += 1
            inside.server.send("turn.send", {"session": inside.session, "request": "t1", "text": "hello",
                                             "create": {"cwd": str(repo / ".worktrees" / "again")}})
            inside.server.wait("turn.finished")
        status[main] = shown(main, inside.command("/worktree"))[0].replace(str(repo), "$REPO")
        answers[main].append(shown(main, inside.command("/worktree prune"))[0])
        assert (repo / ".worktrees" / "again").is_dir()
    assert answers[True][0] == ("  No active worktree for this session.\n  /worktree new [name] — create one and "
                                "move this session into it\n  /worktree prune      — reclaim stale trees and merged "
                                "branches")
    # UNDECIDED (contracts/intended/REASONS.md, `/worktree`): the merged branch of a removed tree is deleted on
    # both sides; main deletes it silently with the tree, the rewrite reports it as its own action. And a
    # conversation launched in a tree is told it is its active worktree (main names only a tree its own process
    # made with `hermes -w` or `/worktree new`).
    assert answers[True][-1] == answers[False][-1] == "  Nothing to reclaim — remaining trees/branches carry real work."
    assert status[True].startswith("  No active worktree for this session.\n")
    assert status[False].startswith("  Active worktree: $REPO/.worktrees/again\n  Branch: again\n")
    assert answers[True][4] == "  removed feature\n  1 action(s) done."
    assert answers[False][4] == "  removed feature\n  deleted branch feature\n  2 action(s) done."
    assert answers[False][:4] + answers[False][5:] == answers[True][:4] + answers[True][5:]


def test_save_writes_the_stored_record_mains_terminal_ui_writes(sides: Any) -> None:
    """`/save` after a turn taken back with `/undo`: the file holds the stored conversation as main's terminal UI
    server saves it (`session.save`: load_save_snapshot, json): the same fields, the same messages (the undone
    turn left out) with their active/compacted marks, and timings over the same rows. Row values that differ by
    run (ids, times, ports, prompt hashes) are not compared."""
    saved: dict[bool, dict[str, Any]] = {}
    for main in (True, False):
        side, _home, _log = sides(main, [*SCRIPT, {"text": "Fourth answer."}])
        side.turn("hello")
        side.turn("and again")
        side.settled()
        side.command("/undo")
        side.turn("third one")
        side.settled()
        if main:
            path = Path(side.server.call("session.save", {"session_id": side.session})["result"]["file"])
        else:
            text = shown(main, side.command("/save"))[0]
            assert text.startswith("conversation saved to: "), text
            path = Path(text.removeprefix("conversation saved to: "))
        saved[main] = json.loads(path.read_text())
    theirs, ours = saved[True], saved[False]
    assert sorted(ours) == sorted(theirs)

    def rows(record: dict[str, Any]) -> list[tuple[Any, ...]]:
        return [(m["role"], m["content"], m["active"], m["compacted"], sorted(m)) for m in record["messages"]]

    assert rows(ours) == rows(theirs)
    assert [m["content"] for m in ours["messages"]] == ["hello", "Hello there, friend.", "third one", "Third answer."]
    assert ours["message_count"] == theirs["message_count"] == 4
    counted = ("source", "available", "complete", "message_timestamps", "role_counts", "tool_result_count",
               "tool_calls_emitted")
    assert {k: ours["timings"][k] for k in counted} == {k: theirs["timings"][k] for k in counted}
    assert sorted(ours["timings"]) == sorted(theirs["timings"])

    def steps(record: dict[str, Any]) -> list[tuple[Any, ...]]:
        """Each interval by the saved messages it joins (row ids are each store's own numbering; the gaps are
        this run's clock)."""
        place = {m["id"]: n for n, m in enumerate(record["messages"])}
        return [(place[i["from_message_id"]], place[i["to_message_id"]], i["from_role"], i["to_role"], sorted(i))
                for i in record["timings"]["intervals"]]

    assert steps(ours) == steps(theirs)
    assert [step[:2] for step in steps(ours)] == [(0, 1), (1, 2), (2, 3)]   # the undone turn's rows are skipped


@pytest.fixture(scope="module")
def compressed_saves(sides: Any) -> dict[bool, dict[str, Any]]:
    """Six long turns, `/compress`, then each side's saved record (main: its terminal UI server's `session.save`)."""
    turns = tuple(f"turn {n} of a talk to compress: {LONG}" for n in range(6))
    script = [{"text": f"Answer {n}: " + "reply words " * 200} for n in range(8)]
    saved: dict[bool, dict[str, Any]] = {}
    for main in (True, False):
        side, _home, _log = sides(main, script)
        for text in turns:
            side.turn(text)
        side.settled()
        assert shown(main, side.command("/compress"))[0].startswith("✓ Compressed: 12 → 10 messages\n")
        side.settled()
        if main:
            path = Path(side.server.call("session.save", {"session_id": side.session})["result"]["file"])
        else:
            path = Path(shown(main, side.command("/save"))[0].removeprefix("conversation saved to: "))
        saved[main] = json.loads(path.read_text())
    return saved


def _seen(record: dict[str, Any], *, strip: bool = False) -> list[tuple[Any, ...]]:
    """The rows a person sees after the compaction (the summary by its place: its wrapper is INTENDED, see
    tests/differential/intended.py); *strip*: a reply's trailing spaces left out."""
    return [(m["role"], "SUMMARY" if n == 3 else m["content"].rstrip() if strip else m["content"], m["compacted"])
            for n, m in enumerate(m for m in record["messages"] if m["active"])]


def test_save_after_compress_keeps_the_conversation_as_main_does(compressed_saves: Any) -> None:
    """After `/compress`, the saved file holds the conversation the person sees in main's rows and order (protected
    head, summary, kept tail) and keeps the archived rows marked `compacted`, as main's snapshot does."""
    theirs, ours = compressed_saves[True], compressed_saves[False]
    assert _seen(ours, strip=True) == _seen(theirs, strip=True)   # exact text: the WAITING test below
    assert len(_seen(ours)) == 10
    assert all(m["compacted"] == 1 and not m["active"] for m in ours["messages"] if not m["active"])
    assert any(m["compacted"] for m in ours["messages"])


@pytest.mark.xfail(strict=True, reason="WAITING core: main stores a reply without its trailing spaces; after a "
                   "compaction it archives the protected head too (its re-inserted copies stay active) and stamps "
                   "message_count with the active rows (10); the rewrite keeps the spaces, archives only the folded "
                   "middle and counts every row written (22). plans/core-v1.md 'From slash' 19-12.")
def test_save_after_compress_archives_and_counts_as_main_does(compressed_saves: Any) -> None:
    theirs, ours = compressed_saves[True], compressed_saves[False]

    def archived(record: dict[str, Any]) -> list[tuple[Any, ...]]:
        return [(m["role"], m["content"]) for m in record["messages"] if m["compacted"]]

    assert _seen(ours) == _seen(theirs)
    assert (archived(ours), ours["message_count"]) == (archived(theirs), theirs["message_count"])



# Nothing reaches a paste service or Nous: uploads go through a proxy on a closed port (the fake model is reached
# directly) and Nous storage is a closed port (`HERMES_DIAGNOSTICS_BASE_URL`, main's override), so every upload
# fails the same way on both sides.
OFFLINE = {"HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "NO_PROXY": "127.0.0.1,localhost",
           "HERMES_DIAGNOSTICS_BASE_URL": "http://127.0.0.1:9"}
DEBUG_GATED = ("/debug", "/debug nous", "/debug do not upload", "/debug upload please", "/debug NOUS")
DEBUG_UPLOADS = ("/debug upload", "/debug nous upload")
INTENDED |= dict.fromkeys(DEBUG_UPLOADS, (
    "main's terminal UI runs `hermes debug share` inside its slash worker, whose `sys.exit(1)` on a failed upload "
    "ends the worker: the user reads 'slash worker closed pipe'. The rewrite runs `hermes debug share --yes` for "
    "the profile and shows what it printed: the notice, the failure in main's CLI words and the --local hint."))


@pytest.fixture(scope="module")
def debugged(sides: Any) -> list[tuple[str, Answer, Answer]]:
    return run(sides, ("hello",), (*DEBUG_GATED, *DEBUG_UPLOADS, "/debug local"), both=OFFLINE)


def test_debug_shows_the_notice_and_uploads_nothing_without_consent_as_mains_terminal_ui(debugged: Any) -> None:
    """Bare, `nous`, and any word beside `upload` (`/debug do not upload`) is not consent (main #94876): the notice
    for the destination named and the way to upload, as main's `run_debug_slash`."""
    gated = [(line, theirs, ours) for line, theirs, ours in debugged if line in DEBUG_GATED]
    assert "Nothing was uploaded. Run `/debug nous upload`" in gated[1][1][0]
    for line, theirs, ours in gated:
        assert ours == theirs, line


def test_debug_upload_is_the_clis_share_and_says_why_it_failed(debugged: Any) -> None:
    by_line = {line: (theirs, ours) for line, theirs, ours in debugged}
    for line in DEBUG_UPLOADS:
        theirs, _ours = by_line[line]
        assert theirs[0] == "slash worker closed pipe"   # main: the worker died on the failed upload
    public, nous = by_line["/debug upload"][1][0], by_line["/debug nous upload"][1][0]
    assert public.startswith(diagnostics.PRIVACY_NOTICE) and "\nUpload failed: Failed to upload to any paste " \
        "service:" in public and public.endswith("Run `hermes debug share --local` to print the report instead.")
    assert nous.startswith(diagnostics.NOUS_NOTICE) and "Nous upload failed: " in nous and \
        "The Nous diagnostics service may be unavailable or not yet provisioned." in nous


def test_debug_local_prints_the_report_as_mains_terminal_ui(debugged: Any) -> None:
    """`local` prints the report on this machine: the same sections in the same order, each log's tail headed as
    main heads it (the dump inside is each install's own, compared in test_cli_debug_vs_main.py)."""
    (_, theirs, ours), = [found for found in debugged if found[0] == "/debug local"]

    def sections(text: str) -> list[str]:
        report = text.split("\n" + "=" * 60 + "\n")[0]
        return [line for line in report.splitlines() if line.startswith(("--- ", "[hermes debug share"))
                or line == "Collecting debug report..."]

    assert sections(ours[0]) == sections(theirs[0]) and len(sections(ours[0])) > 5
