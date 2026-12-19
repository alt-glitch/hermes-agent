"""Slash commands in a Telegram chat, against `main`'s gateway.

Each side is its real gateway process (`main`'s `hermes gateway run` from its checkout, as
`main_home.py` runs it; the rewrite's `hermes gateway run`) connected to the Telegram Bot API
stand-in, with `tests/e2e/fake_provider.py` as the model and a home generated here. One user writes
the same messages in the same order in a private chat; after each, the test waits for the gateway's
answer. Answers are compared as Telegram shows them (`telegram_parse.render`: `main` sends
MarkdownV2, the rewrite HTML), so markup that displays the same counts as the same.
"""

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from intended import as_intended
from main_home import Gateway as MainGateway
from main_home import TelegramStandIn, ensure_sites, main_python
from main_tree import launcher, requires_main
from telegram_parse import Rejected, render
from tests.e2e import fake_provider
from tests.integration.waiting import until

pytestmark = [requires_main, pytest.mark.platforms("posix")]

TOKEN = "123456:slash-diff"
USER = 111
SCRIPT = [{"text": "Hello there, friend."}, {"text": "Second answer."}, {"text": "Third answer."}]
HERMES = str(Path(sys.executable).parent / "hermes")


class Chat:
    """One side: its gateway, its stand-in, and what the user was shown in the private chat."""

    def __init__(self, standin: TelegramStandIn, stop: Callable[[], None], log: Path) -> None:
        self.standin, self.stop, self.log = standin, stop, log
        self.home = log.parent / "home"

    def asked(self) -> list[str]:
        """The newest user message of each turn the model was asked (requests with tools)."""
        bodies = [json.loads(line)["body"] for line in self.log.read_text().splitlines()] if self.log.exists() else []
        return [next(m["content"] for m in reversed(b["messages"]) if m["role"] == "user")
                for b in bodies if b.get("tools")]

    def shown(self) -> list[str]:
        texts = []
        for params in self.standin.sent():
            if str(params.get("chat_id")) != str(USER):
                continue
            rendered = render(str(params["text"]), params.get("parse_mode"))
            texts.append(f"REJECTED: {rendered.reason}" if isinstance(rendered, Rejected) else rendered.text)
        return texts

    def idle(self) -> None:
        """Until the chat's turn and its afterwork are over (`main` holds the chat busy while it titles
        the conversation and saves memory after the reply): `/status` changes nothing stored."""
        until(lambda: any("Agent Running:** No" in text or "Agent Running: No" in text
                          for text in self.say("/status")), timeout=120, why="the chat stayed busy")

    def say(self, text: str, answers: int = 1) -> list[str]:
        """*text* from the user; the *answers* messages the chat shows for it."""
        before = len(self.shown())
        self.standin.user_says(text, chat=USER, user=USER)
        until(lambda: len(self.shown()) >= before + answers, timeout=120, why=f"no answer to {text!r}")
        return self.shown()[before:before + answers]


def _config(provider: Any, standin: TelegramStandIn, main: bool, extra: dict[str, Any] | None = None,
            block: dict[str, Any] | None = None) -> str:
    """The side's config.yaml; *block* goes into its Telegram block (`main`'s `platforms.telegram.extra`)."""
    port = provider.server_address[1]
    model = {"provider": "custom", "default": "fake-model", "base_url": f"http://127.0.0.1:{port}/v1"}
    telegram = ({"platforms": {"telegram": {"enabled": True, "extra": {
        "base_url": f"{standin.url}/bot", "base_file_url": f"{standin.url}/file/bot", **(block or {})}}}} if main
        else {"telegram": {"base_url": standin.url, **(block or {})}})
    return json.dumps({"model": model, **telegram, **(extra or {})}, indent=2) + "\n"   # JSON is YAML


@contextlib.contextmanager
def started(tmp_path: Path) -> Iterator[Callable[..., Chat]]:
    """Start a side per call, on its own home under *tmp_path*; every side stops on leaving."""
    sides: list[Chat] = []
    closers: list[Callable[[], None]] = []

    def start(main: bool, script: list[dict[str, Any]] = SCRIPT, config: dict[str, Any] | None = None,
              environ: dict[str, str] | None = None, *, block: dict[str, Any] | None = None,
              home_channel: bool = True, soul: str | None = None, files: dict[str, str] | None = None) -> Chat:
        base = tmp_path / ("main" if main else "new")
        home = base / "home"
        home.mkdir(parents=True)
        standin = TelegramStandIn(TOKEN)
        closers.append(standin.close)
        provider = fake_provider.serve([dict(step) for step in script], base / "requests.jsonl")
        closers.append(lambda: (provider.shutdown(), provider.server_close()))
        (home / "config.yaml").write_text(_config(provider, standin, main, config, block))
        if soul is not None:
            (home / "SOUL.md").write_text(soul + "\n", encoding="utf-8")
        for name, text in (files or {}).items():   # left in the home before the gateway starts
            (home / name).write_text(text, encoding="utf-8")
        (home / ".env").write_text(f"OPENAI_API_KEY=sk-fake-key-for-tests\nTELEGRAM_BOT_TOKEN={TOKEN}\n"
                                   f"TELEGRAM_ALLOWED_USERS={USER}\nTELEGRAM_REQUIRE_MENTION=false\n"
                                   + (f"TELEGRAM_HOME_CHANNEL={USER}\n" if home_channel else "")
                                   + "HERMES_TELEGRAM_DISABLE_FALLBACK_IPS=1\n")
        if main:
            ensure_sites()
            gateway = MainGateway(base, home, environ or {})
            gateway.start()
            chat = Chat(standin, gateway.stop, base / "requests.jsonl")
        else:
            env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "TELEGRAM_", "BENCH_"))}
            env |= {**(environ or {}), "HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(base / "locks"),
                    "TZ": "UTC"}
            proc = subprocess.Popen([HERMES, "gateway", "run"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)

            def stop() -> None:
                proc.terminate()
                proc.wait(timeout=60)

            chat = Chat(standin, stop, base / "requests.jsonl")
        sides.append(chat)
        until(lambda: any(name == "getUpdates" for name, _ in standin.calls), timeout=180,
              why=f"{'main' if main else 'new'}'s gateway never polled Telegram")
        return chat

    try:
        yield start
    finally:
        _stop(sides, closers, tmp_path)


def _stop(sides: list[Chat], closers: list[Callable[[], None]], tmp_path: Path) -> None:
    for chat in sides:
        chat.stop()
    for close in reversed(closers):
        close()
    shutil.rmtree(tmp_path / "main" / "sandbox", ignore_errors=True)


@pytest.fixture
def chats(tmp_path: Path) -> Iterator[Callable[..., Chat]]:
    with started(tmp_path) as start:
        yield start


def _conversation(chat: Chat) -> list[tuple[str, list[str]]]:
    """Two turns, then the rewind commands, each destructive one approved; per message, what the chat
    showed for it."""
    steps = ("hello", "and again", "/undo", "/approve", "/undo x", "/approve", "/retry", "/undo 5", "/cancel",
             "/undo 5", "/approve", "/undo", "/approve", "/retry")
    shown = []
    for text in steps:
        chat.idle()
        shown.append((text, chat.say(text)))
    return shown


def test_undo_and_retry_answer_as_mains_gateway(chats: Callable[..., Chat]) -> None:
    """`/undo` takes the newest turn back without asking and echoes it to copy; a count it cannot read
    is refused; `/retry` takes the last turn back and the chat is answered again; with nothing left
    both say so."""
    assert main_python()
    theirs = _conversation(chats(True))
    ours = _conversation(chats(False))
    assert theirs[2][1][0].startswith("⚠️ Confirm /undo\n\nThis removes the last user/assistant exchange")
    assert theirs[3][1] == ['↩️ Undid 1 turn(s) (2 message(s)).\nBacked up to: "and again"\n'
                            "Copy/edit the text above and send it to re-prompt from here."]
    assert theirs[6][1] == ["Third answer."]
    # INTENDED: after a rewind `main` rebuilds the chat's agent, which stores a hidden `session_meta` row
    # after the next turn, and `/undo` counts that row as a removed message. The rewrite counts what the
    # user wrote and was answered.
    hidden = theirs[10][1][0].replace("(3 message(s))", "(2 message(s))")
    assert hidden != theirs[10][1][0]
    assert ours == [*theirs[:10], (theirs[10][0], [hidden]), *theirs[11:]]


def test_approvals_and_plan_answer_as_mains_gateway(chats: Callable[..., Chat]) -> None:
    """`/approvals` shows and saves the profile's mode; `/plan` acknowledges, then the chat's next turn
    is main's plan-mode prompt and its answer comes back."""
    shown: dict[bool, list[list[str]]] = {}
    asked: dict[bool, list[str]] = {}
    for main in (True, False):
        chat = chats(main)
        shown[main] = []
        for text, answers in (("hello", 1), ("/approvals", 1), ("/approvals off", 1), ("/approvals", 1),
                              ("/approvals bogus", 1), ("/plan add tests", 2)):
            chat.idle()
            shown[main].append(chat.say(text, answers))
        asked[main] = chat.asked()
    assert shown[True][2] == ["Approval mode: off (persistent profile setting)."]
    assert shown[True][5] == ["Planning: add tests", "Second answer."]
    assert shown[False] == shown[True]
    # Every turn, the first with main's first-message onboarding note (agent/onboarding.py) in the intended envelope.
    assert asked[False] == [as_intended(text) for text in asked[True]]
    assert asked[True][-1].startswith("[/plan — plan mode]")


LONG = "words to fold " * 300   # long turns, so a summary is smaller than what it replaces (as main_home.py does)


def test_compress_answers_as_mains_gateway(chats: Callable[..., Chat]) -> None:
    """Too short a chat is not compressed; `--aggressive` is refused; `/compress <focus>` and `/compact`
    summarize the older turns and say what changed, in main's words."""
    shown: dict[bool, list[list[str]]] = {}
    script = [{"text": f"Answer {n}: " + "reply words " * 200} for n in range(8)]
    for main in (True, False):
        chat = chats(main, script)
        shown[main] = []
        steps = [("hello", 1), ("/compress", 1)] + [(f"turn {n} of a talk to compress: {LONG}", 1) for n in range(4)]
        steps += [("/compress --aggressive", 1), ("/compress the deadlines", 1), ("one more: " + LONG, 1),
                  ("/compact", 1)]
        for text, answers in steps:
            chat.idle()
            shown[main].append(chat.say(text, answers))
    assert shown[True][1] == ["Not enough conversation to compress (need at least 4 messages)."]
    assert shown[True][7][0].startswith("🗜️ Compressed: 10 → 8 messages\nFocus: \"the deadlines\"\n")
    # INTENDED: main's gateway estimates the request with a temporary agent that never built its system
    # prompt, so its "Approx request size" leaves the prompt out, which main's own estimator says understates
    # the request (agent/conversation_compression_manual.py `estimate_request_tokens`). The rewrite counts it.
    sizes = re.compile(r"Approx request size: ~[\d,]+ (→ ~[\d,]+ tokens|tokens \(unchanged\))")

    def masked(answers: list[list[str]]) -> list[list[str]]:
        return [[sizes.sub("Approx request size: N", text) for text in step] for step in answers]

    assert masked(shown[False]) == masked(shown[True])


def test_compress_preview_and_here_answer_as_mains_gateway(chats: Callable[..., Chat]) -> None:
    """`/compress --preview` says what would be compressed (counting what was said, as main's gateway counts it)
    and changes nothing; `/compress here [N]` keeps the last N exchanges verbatim and summarizes the rest."""
    shown: dict[bool, list[list[str]]] = {}
    script = [{"text": f"Answer {n}: " + "reply words " * 200} for n in range(14)]
    for main in (True, False):
        chat = chats(main, script)
        shown[main] = []
        steps = [(f"turn {n} of a talk to compress: {LONG}", 1) for n in range(5)]
        steps += [("/compress --preview", 1), ("/compress here 2 --dry-run", 1), ("/compress here 99 --preview", 1),
                  ("/compress --preview --aggressive the deadlines", 1), ("/compress here 2", 1)]
        steps += [(f"turn {n} of a talk to compress: {LONG}", 1) for n in range(5, 14)]
        steps += [("/compress here 3", 1), ("/compress --preview", 1)]
        for text, answers in steps:
            chat.idle()
            shown[main].append(chat.say(text, answers))
    assert shown[True][5] == ["🗜️ Preview — no changes made.\n🗜️ Would compress 10 of 10 message(s) (~8,385 tokens "
                              "currently in context).\n🗜️ Run the command again without --preview to apply."], \
        shown[True][5]
    assert "Boundary: keeping the last 2 exchange(s) (4 message(s)) verbatim." in shown[True][6][0]
    assert "falling back to full compression" in shown[True][7][0]
    # `here 2` of five exchanges leaves three rows to summarize: nothing to do; `here 3` of fourteen summarizes eight
    # exchanges, and this scripted summarizer's reply is longer than them, so both refuse it as growing the chat
    assert shown[True][9][0].startswith("🗜️ No changes from compression: 10 messages")
    assert shown[True][-2][0].startswith("🗜️ Compression refused (summary would grow the conversation): 28 messages")
    sizes = re.compile(r"Approx request size: ~[\d,]+ (→ ~[\d,]+ tokens|tokens \(unchanged\))")  # INTENDED, as above

    def masked(answers: list[list[str]]) -> list[list[str]]:
        return [[sizes.sub("Approx request size: N", text) for text in step] for step in answers]

    assert masked(shown[False]) == masked(shown[True])


def test_personality_answers_as_mains_gateway(chats: Callable[..., Chat]) -> None:
    """`/personality` lists the built-ins with the active one marked; a name is saved and marked; an unknown
    one lists what exists; `none` clears it. `/whoami` names the platform, scope, id and tier."""
    shown: dict[bool, list[list[str]]] = {}
    for main in (True, False):
        chat = chats(main)
        shown[main] = [chat.say(text) for text in ("hello", "/personality", "/personality pirate", "/personality",
                                                  "/personality bogus", "/personality none", "/whoami")]
    assert shown[True][2] == ["🎭 Personality set to pirate\n_(takes effect on next message)_"]
    assert "pirate ✓" in shown[True][3][0]
    assert shown[False] == shown[True]


# WAITING (agent, W7; also tests/differential/test_slash_terminal_vs_main.py WAITING): the category estimates (main
# sends other system instructions and counts its gateway's persisted metadata rows in the conversation, so its
# occupancy is "provider usage + estimated new messages" where the rewrite's is the provider's reading), the context
# files the breakdown names (main lists the home's SOUL.md, the rewrite's chat session none) and `/context all`'s
# skills (main reads them from the prompt's stable tier, which holds none in its gateway; the rewrite lists the
# index lines). Masked here; the whole answers are compared by the strict xfail below.
_ESTIMATES = re.compile(r"(?m)^(• [^:]+: )~[\d,]+ \(~\d+%\)$|^([■▣▩▤▥▦▧▨·] .+?)~ +[\d,]+ tokens ~ +[\d.]+%$")
_WINDOW = re.compile(r"(?ms)^Context window: .+?\nSource: [^\n]+$")
_TAIL = re.compile(r"(?s)\n\n(Context files|Skills by cost)\b.*$")


def _estimates_masked(text: str) -> str:
    text = _ESTIMATES.sub(lambda m: (m.group(1) or m.group(2)) + "N", text)
    return _TAIL.sub("", _WINDOW.sub("Context window: W", text))


@pytest.fixture(scope="module")
def reports(tmp_path_factory: pytest.TempPathFactory) -> dict[bool, list[list[str]]]:
    root = tmp_path_factory.mktemp("slash-gateway-reports")
    shown: dict[bool, list[list[str]]] = {}
    for main in (True, False):
        with started(root / ("main" if main else "new")) as start:
            chat = start(main)
            shown[main] = [chat.say(text) for text in ("/usage", "/context", "hello")]
            chat.idle()
            after = ("/usage", "/context", "/context all", "/version", "/usage bogus", "/usage reset")
            shown[main] += [chat.say(text) for text in after]
            printed = _version_printed(main, chat.home)
            shown[main].append(printed.splitlines()[:1])
    return shown


# The network cut (a dead proxy), so `--version`'s update status is unknown instead of waiting on GitHub.
OFFLINE = {"HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9",
           "http_proxy": "http://127.0.0.1:9", "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}


def _version_printed(main: bool, home: Path) -> str:
    """`hermes --version` on the side's own install and home."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "BENCH_"))} | OFFLINE
    if main:
        argv = [str(launcher()), main_python(), "-m", "hermes_cli.main", "--version"]
        env |= {"BENCH_HOME": str(home)}
    else:
        argv = [HERMES, "--version"]
        env |= {"HERMES_HOME": str(home)}
    return subprocess.run(argv, env=env, cwd=home, capture_output=True, text=True, timeout=120).stdout


def test_usage_and_context_answer_as_mains_gateway(reports: dict[bool, list[list[str]]]) -> None:
    """Before the first message `/usage` and `/context` say there is no data; after a turn `/usage` shows the
    conversation's tokens and its context breakdown, `/context` the window gauge, the compaction threshold, the
    session's totals and the breakdown (`all`: per toolset too); an unknown subcommand and a reset off Codex are
    refused in main's words."""
    theirs, ours = reports[True], reports[False]
    assert theirs[0] == ["No usage data available for this session."]
    assert theirs[3][0].startswith("📊 Session Token Usage\nModel: fake-model\nInput tokens: 10\n")
    assert "Auto-compresses at: 192,000 (75%)" in theirs[4][0]
    assert "Toolsets by schema cost (largest first)" in theirs[5][0]
    reads = [*range(6), 7, 8]   # /version: the next test
    assert [[_estimates_masked(text) for text in ours[n]] for n in reads] == \
        [[_estimates_masked(text) for text in theirs[n]] for n in reads]


@pytest.fixture(scope="module")
def cached(tmp_path_factory: pytest.TempPathFactory) -> dict[bool, list[str]]:
    """One turn whose provider reports cache reads and writes (an Anthropic-like prompt cache), then `/usage`."""
    root = tmp_path_factory.mktemp("slash-gateway-cached")
    shown: dict[bool, list[str]] = {}
    for main in (True, False):
        with started(root / ("main" if main else "new")) as start:
            chat = start(main, [{"text": "Hello there, friend.", "cached": 3, "cache_write": 5}])
            chat.say("hello")
            chat.idle()
            shown[main] = chat.say("/usage")
    return shown


def test_usage_counts_the_whole_prompt_with_cache_writes_as_main(cached: dict[bool, list[str]]) -> None:
    """The prompt total and the session total hold the cache's reads and writes (`main`'s session_prompt_tokens);
    the uncached input alone is the input row."""
    theirs, ours = cached[True], cached[False]
    assert "\nInput tokens: 2\nOutput tokens: 5\nTotal: 15\n" in theirs[0]   # 10 prompt (3 read, 5 written) + 5
    assert [_estimates_masked(text) for text in ours] == [_estimates_masked(text) for text in theirs]


@pytest.mark.xfail(reason="WAITING (agent): the context estimates, files and skills listed above", strict=True)
def test_usage_and_context_estimates_match_mains_gateway(reports: dict[bool, list[list[str]]]) -> None:
    assert reports[False][:6] == reports[True][:6]


def test_version_in_a_chat_is_the_version_label(reports: dict[bool, list[list[str]]]) -> None:
    """`/version` in a chat is the first line `hermes --version` prints on the same side (main's gateway answers
    `format_banner_version_label`, the line `print_fast_version_info` starts with). The installs differ, so each
    side is compared with its own command; the label itself is compared with main's on generated installs in
    tests/differential/test_cli_version_vs_main.py."""
    for main, answers in reports.items():
        label, printed = answers[6], answers[9]
        assert len(label) == 1 and label[0].startswith("Hermes Agent v")
        assert label == printed, "main" if main else "new"


@pytest.fixture(scope="module")
def rollback(tmp_path_factory: pytest.TempPathFactory) -> dict[bool, list[str]]:
    """With checkpoints on, a turn that writes a file leaves a snapshot; then `/rollback`, a number past the list,
    `/diff session` (the folder against that snapshot), `/rollback 1`; then a hand edit, the list again and
    `/rollback 2 --all` (main's full restore over hand edits). The directory, hashes and times differ per
    side and are masked."""
    root = tmp_path_factory.mktemp("slash-gateway-rollback")
    script = [{"tool_calls": [{"name": "write_file", "arguments": {"path": "notes.txt", "content": "hello\n"}}]},
              {"text": "Wrote it."}]
    shown: dict[bool, list[str]] = {}
    for main in (True, False):
        work = root / ("work-main" if main else "work-new")
        work.mkdir()
        (work / "readme.txt").write_text("kept\n")   # main snapshots nothing of an empty tree
        with started(root / ("main" if main else "new")) as start:
            chat = start(main, script, {"checkpoints": {"enabled": True}, "terminal": {"cwd": str(work)}},
                         {"TERMINAL_CWD": str(work)})
            answers = [chat.say("write a note", 1)]
            chat.idle()
            answers += [chat.say(text) for text in ("/rollback", "/rollback 9", "/diff session", "/rollback 1")]
            (work / "notes.txt").write_text("edited by hand\n")
            answers += [chat.say(text) for text in ("/rollback", "/rollback 2 --all")]
            shown[main] = [_rollback_masked(text.replace(str(work), "$DIR")) for step in answers for text in step]
    return shown


def test_rollback_answers_as_mains_gateway(rollback: dict[bool, list[str]]) -> None:
    """The list, the refused number, `/diff session` and the restore read as main's: a chat works in main's
    `TERMINAL_CWD` (`gateway.config.chat_cwd`), so its snapshots are of that folder, never the profile's."""
    assert rollback[True][1].startswith("📸 Checkpoints for $DIR:\n\n  1. $HASH  $TIME  before write_file")
    assert rollback[True][2] == "Invalid checkpoint number. Use 1-1."
    assert "notes.txt" in rollback[True][3]
    assert rollback[True][4].startswith("✅ Restored to checkpoint $HASH: before write_file\n")
    assert rollback[True][6].startswith("✅ Restored to checkpoint $HASH")
    assert rollback[False] == rollback[True]


def _rollback_masked(text: str) -> str:
    text = re.sub(r"\b[0-9a-f]{7,8}\b", "$HASH", text)
    return re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d", "$TIME", text)


@pytest.fixture(scope="module")
def diffs(tmp_path_factory: pytest.TempPathFactory) -> dict[bool, list[list[str]]]:
    """`/diff` in a chat whose working folder (`TERMINAL_CWD`) is a repository with changes, as the chat's first
    messages (no conversation stored yet); the folder's path differs per side and is masked."""
    from test_slash_chat_diff_vs_main import LINES, _repository

    root = tmp_path_factory.mktemp("slash-gateway-diff")
    shown: dict[bool, list[list[str]]] = {}
    for main in (True, False):
        work = _repository(root / ("work-main" if main else "work-new"), untracked=3)
        with started(root / ("main" if main else "new")) as start:
            chat = start(main, SCRIPT, {"terminal": {"cwd": str(work)}}, {"TERMINAL_CWD": str(work)})
            said = [chat.say(f"/diff {line}".strip()) for line in LINES if line != "session"]
            shown[main] = [[text.replace(str(work), "$DIR") for text in step] for step in said]
    return shown


def test_diff_in_a_chat_reads_its_folder_as_main_does(diffs: dict[bool, list[list[str]]]) -> None:
    assert "notes.txt" in diffs[True][0][0]
    assert diffs[False] == diffs[True]


@pytest.fixture(scope="module")
def paused(tmp_path_factory: pytest.TempPathFactory) -> dict[bool, list[list[str]]]:
    root = tmp_path_factory.mktemp("slash-gateway-pause")
    steps = ("/pause", "/pause", "/pause maintenance", "hello", "/pause off", "/pause off", "and again")
    shown: dict[bool, list[list[str]]] = {}
    for main in (True, False):
        with started(root / ("main" if main else "new")) as start:
            chat = start(main)
            shown[main] = [chat.say(text) for text in steps]
    return shown


def test_pause_answers_as_mains_gateway(paused: dict[bool, list[list[str]]]) -> None:
    """`/pause` in a chat engages the emergency stop, again says it already is, with a reason replaces it;
    `/pause off` lifts it and again says it was not on; then a message is answered."""
    assert paused[True][0][0].startswith("⏸️ Paused. New cron/kanban/gateway work is on hold")
    assert paused[True][6] == ["Hello there, friend."]
    slash = [0, 1, 2, 4, 5]
    assert [paused[False][n] for n in slash] == [paused[True][n] for n in slash]


def test_a_message_while_paused_is_held_as_in_main(paused: dict[bool, list[list[str]]]) -> None:
    assert paused[True][3][0].startswith("⏸️ Hermes is paused (maintenance).")
    assert paused[False] == paused[True]


@pytest.fixture(scope="module")
def initialised(tmp_path_factory: pytest.TempPathFactory) -> dict[bool, tuple[list[str], list[str], Path]]:
    """`/init` in a chat whose working folder (main's `TERMINAL_CWD`) is a project: per side, what the chat
    showed, the prompts the model was asked, and the folder the side's conversation works in."""
    root = tmp_path_factory.mktemp("slash-gateway-init")
    shown: dict[bool, tuple[list[str], list[str], Path]] = {}
    for main in (True, False):
        work = root / ("work-main" if main else "work-new")
        work.mkdir()
        with started(root / ("main" if main else "new")) as start:
            chat = start(main, SCRIPT, {"terminal": {"cwd": str(work)}}, {"TERMINAL_CWD": str(work)})
            said = chat.say("/init", 2)
            chat.idle()
            shown[main] = (said, chat.asked(), work)
    return shown


def test_init_in_a_chat_asks_as_main_does(initialised: Any) -> None:
    """main acknowledges and asks the model to write the AGENTS.md of the chat's working folder (`TERMINAL_CWD`),
    even as the chat's first message; so does the rewrite, with the folder its conversation runs in."""
    (said, asked, work), (ours, ours_asked, ours_work) = initialised[True], initialised[False]
    assert said[0] == "Generating AGENTS.md from a project scan…"
    assert f"generate an AGENTS.md project-instructions file for the project at: {work}\n" in asked[0]
    assert ours[0] == said[0]
    assert [prompt.replace(str(ours_work), "$DIR") for prompt in ours_asked] == \
        [as_intended(prompt).replace(str(work), "$DIR") for prompt in asked]


# main appends its first-contact note to a chat's very first message (gateway/run_turn_prepare.py
# `_hmwa_first_contact_notes`, agent/onboarding.py); the rewrite carries it in the notice envelope (`intended`).
FIRST_CONTACT = "\n\n[System note: This is the user's very first message ever."


def test_init_as_a_chats_first_message_carries_mains_first_contact_note(initialised: Any) -> None:
    (_, asked, _), (_, ours_asked, _) = initialised[True], initialised[False]
    assert FIRST_CONTACT in asked[0]
    assert '<hermes-notice kind="first-contact"' in ours_asked[0]


@pytest.fixture(scope="module")
def boards(tmp_path_factory: pytest.TempPathFactory) -> dict[bool, tuple[list[list[str]], list[str]]]:
    """Each side's chat runs /kanban and /curator on its own generated home (each board lives there)."""
    root = tmp_path_factory.mktemp("slash-gateway-kanban")
    steps = ("/kanban", '/kanban create "Walk the coast"', "/kanban list", "/kanban show", "/curator")
    shown: dict[bool, tuple[list[list[str]], list[str]]] = {}
    for main in (True, False):
        with started(root / ("main" if main else "new")) as start:
            chat = start(main)
            said = [chat.say(text) for text in steps]
            listed = chat.say("/kanban notify-list")
            shown[main] = said, listed
            assert (chat.home / "kanban.db").is_file()
    return shown


def _card(text: str) -> str:
    return re.sub(r"\bt_[0-9a-f]+\b", "t_$ID", text)


def test_kanban_in_a_chat_answers_as_mains_gateway(boards: Any) -> None:
    """The curated help; a card created from the chat subscribes the chat to it (main's suffix) and is listed."""
    (theirs, _), (ours, _) = boards[True], boards[False]
    assert theirs[1][0].endswith("(subscribed — you'll be notified when " + theirs[1][0].split()[1] +
                                 " completes or blocks)")
    for n in (0, 1, 2):
        assert [_card(text) for text in ours[n]] == [_card(text) for text in theirs[n]], n


def test_a_card_created_from_a_chat_notifies_and_wakes_it_as_in_main(boards: Any) -> None:
    (_, theirs), (_, ours) = boards[True], boards[False]
    assert "telegram:111" in theirs[0] and "mode=notify+wake" in theirs[0]
    assert [_card(text) for text in ours] == [_card(text) for text in theirs]


def test_kanban_usage_errors_in_a_chat_are_marked_as_in_main(boards: Any) -> None:
    """INTENDED (tests/differential/test_slash_terminal_vs_main.py USAGE_WORDS): the words are `hermes kanban`'s."""
    (theirs, _), (ours, _) = boards[True], boards[False]
    assert theirs[3][0].startswith("⚠ /kanban usage error\n") and ours[3][0].startswith("⚠ /kanban usage error\n")


def test_curator_in_a_chat_reads_as_mains_gateway(boards: Any) -> None:
    assert boards[False][0][4] == boards[True][0][4]


def test_a_profile_that_turned_auto_subscribe_off_is_not_subscribed_as_in_main(tmp_path: Path) -> None:
    """main f16614f53a: `kanban.auto_subscribe_on_create: false` keeps a card created from a chat unsubscribed."""
    shown: dict[bool, list[list[str]]] = {}
    for main in (True, False):
        with started(tmp_path / ("main" if main else "new")) as start:
            chat = start(main, config={"kanban": {"auto_subscribe_on_create": False}})
            shown[main] = [chat.say('/kanban create "Walk the coast"'), chat.say("/kanban notify-list")]
    assert "subscribed" not in shown[True][0][0] and shown[True][1] == ["(no subscriptions)"]
    assert [[_card(text) for text in said] for said in shown[False]] == \
           [[_card(text) for text in said] for said in shown[True]]


# Both sides point their Nous portal at a closed local port: nothing here may reach the real portal.
CLOSED_PORTAL = "http://127.0.0.1:9"
BILLING = ("/billing", "/billing topup", "/billing upgrade", "/BILLING  Upgrade ", "/billing now", "/billing topup 5")


GROUP = -4001


def _portal_side(tmp_path: Path, main: bool, signed_in: bool, start: Callable[..., Chat]) -> Chat:
    chat = start(main, environ={"HERMES_PORTAL_BASE_URL": CLOSED_PORTAL, "NOUS_PORTAL_BASE_URL": CLOSED_PORTAL})
    if signed_in:
        (chat.home / "auth.json").write_text(json.dumps({"version": 1, "active_provider": "nous", "providers": {
            "nous": {"portal_base_url": CLOSED_PORTAL, "client_id": "hermes-cli", "token_type": "Bearer",
                     "access_token": "nous-at-1", "refresh_token": "nous-rt-1",
                     "obtained_at": "2026-12-01T00:00:00+00:00", "expires_at": "2099-01-01T00:00:00+00:00"}}}))
    return chat


def _billing(tmp_path: Path, signed_in: bool) -> dict[bool, list[list[str]]]:
    shown: dict[bool, list[list[str]]] = {}
    for main in (True, False):
        with started(tmp_path / ("main" if main else "new")) as start:
            chat = _portal_side(tmp_path, main, signed_in, start)
            shown[main] = [chat.say(line) for line in BILLING]
    return shown


def _in_group(chat: Chat, text: str) -> str:
    """*text* from the user in a group chat; the chat's answer there."""
    def answers() -> list[str]:
        texts = []
        for params in chat.standin.sent():
            if str(params.get("chat_id")) == str(GROUP):
                rendered = render(str(params["text"]), params.get("parse_mode"))
                texts.append(f"REJECTED: {rendered.reason}" if isinstance(rendered, Rejected) else rendered.text)
        return texts

    before = len(answers())
    chat.standin.user_says(text, chat=GROUP, chat_type="group", user=USER)
    until(lambda: len(answers()) > before, timeout=120, why=f"no answer to {text!r} in the group")
    return answers()[before]


def _login(tmp_path: Path, signed_in: bool) -> dict[bool, tuple[str, list[str]]]:
    shown: dict[bool, tuple[str, list[str]]] = {}
    for main in (True, False):
        with started(tmp_path / ("main" if main else "new")) as start:
            chat = _portal_side(tmp_path, main, signed_in, start)
            shown[main] = (_in_group(chat, "/login"), chat.say("/login"))
    return shown


def test_login_answers_as_mains_gateway_without_a_sign_in_attempt(tmp_path: Path) -> None:
    """A group chat is sent to a direct message; a profile already holding a signed-in account says so."""
    assert main_python()
    shown = _login(tmp_path, signed_in=True)
    assert shown[True] == ("Sign in from a direct message with Hermes.", ["Already signed in."])
    assert shown[False] == shown[True]


@pytest.mark.xfail(strict=True, reason="WAITING core: starting a Nous sign-in from a chat needs a start/wait/cancel "
                   "attempt API a server can drive (plans/core-v1.md, 'From slash' /login); the rewrite answers the "
                   "not-built words there")
def test_login_from_a_signed_out_dm_answers_as_mains_gateway(tmp_path: Path) -> None:
    shown = _login(tmp_path, signed_in=False)
    assert shown[False] == shown[True]


def test_billing_signed_out_answers_as_mains_gateway(tmp_path: Path) -> None:
    """Without a Nous sign-in every form says so (main reads the stored token before any portal call); a word
    that is not `topup` or `upgrade` gets the usage line."""
    assert main_python()
    shown = _billing(tmp_path, signed_in=False)
    assert shown[True][4] == ["Usage: /billing [topup|upgrade]"]
    assert shown[True][0] == ["Not logged into Nous Portal. Log in to see your credit balance and top up."]
    assert shown[False] == shown[True]


@pytest.mark.xfail(strict=True, reason="WAITING core: a signed-in account's balance and plan replies need the Nous "
                   "credits view and subscription state below the CLI (plans/core-v1.md, 'From slash' /billing); "
                   "the rewrite answers the not-built words there")
def test_billing_signed_in_answers_as_mains_gateway(tmp_path: Path) -> None:
    shown = _billing(tmp_path, signed_in=True)
    assert shown[False][4] == ["Usage: /billing [topup|upgrade]"]
    assert shown[False] == shown[True]


def _agents_masked(text: str) -> str:
    """A process row's id and uptime are each side's own (`proc_...`, seconds since it started; the chat shows
    them without the code marks); the async job count is cut (below)."""
    text = re.sub(r"^- \S+ · (\d+h )?(\d+m )?\d+[sm] · ", "- ID · UPTIME · ", text, flags=re.MULTILINE)
    return re.sub(r"\n\nGateway async jobs: \d+(\n\nNo active agents or running tasks\.)?$", "", text)


def _sleepers(command: str) -> list[int]:
    """Live processes running *command* (a zombie has ended)."""
    found = []
    for proc in Path("/proc").iterdir():
        try:
            if proc.name.isdigit() and (proc / "cmdline").read_bytes().split(b"\0")[:2] == command.encode().split() \
                    and (proc / "stat").read_text().rsplit(")", 1)[1].split()[0] not in ("Z", "X"):
                found.append(int(proc.name))
        except OSError:
            continue
    return found


def _sleeper_chat(chats: Callable[..., Chat], main: bool, command: str) -> tuple[Chat, list[str]]:
    """A chat whose one turn left *command* running in the background; what `/agents` showed before it."""
    sleeper = {"name": "terminal", "arguments": {"command": command, "background": True}}
    chat = chats(main, [{"tool_calls": [sleeper]}, {"text": "Started it."}, {"text": "Sleeper"}])
    before = chat.say("/agents")
    chat.say("start a sleeper")
    chat.idle()
    return chat, before


def test_agents_in_a_chat_answers_as_mains_gateway(chats: Callable[..., Chat]) -> None:
    """`/agents` (`/tasks`) lists what runs on the gateway: before anything ran, no agent and no process; after a
    turn that left a background process running, that process (its command), no running agent once the chat is
    idle. INTENDED: `main` counts its own housekeeping asyncio tasks as "Gateway async jobs" (17 here), so it never
    says "No active agents or running tasks."; the rewrite counts the side jobs a person started (`/btw`, `/bg`)."""
    shown = {}
    try:
        for main in (True, False):
            chat, before = _sleeper_chat(chats, main, "sleep 3133")
            shown[main] = [before, chat.say("/agents"), chat.say("/tasks")]
    finally:
        for pid in _sleepers("sleep 3133"):
            os.kill(pid, signal.SIGKILL)
    assert shown[True][0][0].startswith("🤖 Active Agents & Tasks\n\nActive agents: 0\n\n"
                                        "Running background processes: 0\n\nGateway async jobs: ")
    assert shown[False][0] == ["🤖 Active Agents & Tasks\n\nActive agents: 0\n\nRunning background processes: 0"
                               "\n\nGateway async jobs: 0\n\nNo active agents or running tasks."]
    assert re.search(r"Running background processes: 1\n- proc_\w+ · \d+s · sleep 3133\n", shown[True][1][0])
    masked = {main: [[_agents_masked(text) for text in texts] for texts in found] for main, found in shown.items()}
    assert masked[False] == masked[True]


@pytest.mark.xfail(strict=True, reason="WAITING (gateway): the chat's own /stop arm (inbound/chat_commands.py) does "
                   "not stop the chat's background processes; ServerHost.stop_work does (asked in gateway-v1.md)")
def test_stop_in_a_chat_ends_its_background_processes_as_main_does(chats: Callable[..., Chat]) -> None:
    """main's chat /stop between turns ends the background processes the chat started and says so."""
    shown = {}
    try:
        for main in (True, False):
            chat, _ = _sleeper_chat(chats, main, "sleep 3134")
            shown[main] = (chat.say("/stop"), _sleepers("sleep 3134"))
    finally:
        for pid in _sleepers("sleep 3134"):
            os.kill(pid, signal.SIGKILL)
    assert shown[True] == (["⚡ Stopped. You can continue this session.\nAlso stopped 1 background process(es) this "
                            "chat started."], [])
    assert shown[False] == shown[True]


SAVE = {"tool_calls": [{"name": "memory", "arguments": {"target": "user", "operations": [
    {"action": "add", "content": "Likes green tea."}]}}]}


def test_refine_in_a_chat_answers_as_mains_gateway(chats: Callable[..., Chat]) -> None:
    """`/refine [focus]` in a chat: before anything is said there is nothing to refine; after a turn the review
    starts at once, with automatic reviews off (main #87250), and what it saved comes to the chat when done."""
    shown = {}
    for main in (True, False):
        chat = chats(main, [{"text": "Noted."}, SAVE, {"text": "Saved."}],
                     {"auxiliary": {"background_review": {"enabled": False}}})
        shown[main] = [chat.say("/refine")]
        chat.say("I like green tea.")
        chat.idle()
        shown[main].append(chat.say("/refine remember my drinks", answers=2))
    assert shown[True][1][0] == ("⚗ Reviewing this conversation in the background (focus: remember my drinks) — any "
                                 "memory/skill updates will be reported when done.")
    assert shown[True][1][1].startswith("💾 Self-improvement review: ")
    assert shown[False] == shown[True]


def test_btw_in_a_chat_answers_as_mains_gateway(chats: Callable[..., Chat]) -> None:
    """`/btw <question>` in a chat: without a question its usage; before anything is said, send it as a message
    instead; after a turn it is acknowledged at once and answered from a snapshot of the conversation, as a message
    of its own (`main`'s `_handle_btw_command`)."""
    shown = {}
    for main in (True, False):
        chat = chats(main, [{"text": "Noted."}, {"text": "It was in main.py."}])
        shown[main] = [chat.say("/btw"), chat.say("/btw which file was it?")]
        chat.say("The error is in main.py.")
        chat.idle()
        shown[main].append(chat.say("/btw which file was it?", answers=2))
    assert shown[True][2][0] == ('💬 Side question: "which file was it?"\nAnswering from a snapshot of this '
                                 "conversation — the current work continues.")
    assert shown[True][2][1].startswith('💬 /btw: "which file was it?"\n\n')
    assert shown[False] == shown[True]


def test_bg_in_a_chat_answers_as_mains_gateway(chats: Callable[..., Chat]) -> None:
    """`/bg <prompt>` (`/background`) in a chat: without a prompt its usage; with one, the task starts at once as a
    conversation of its own and its answer comes to the chat under main's header (`_handle_background_command`,
    gateway/run_background.py). The task's id is each side's own."""
    shown = {}
    for main in (True, False):
        chat = chats(main, [{"text": "The logs are quiet."}])
        shown[main] = [chat.say("/bg"), chat.say("/bg summarize the logs", answers=2)]
        shown[main][1][0] = re.sub(r"(?m)^Task ID: bg_\w+$", "Task ID: $TASK", shown[main][1][0])
    assert shown[True][1] == ['🔄 Background task started: "summarize the logs"\nTask ID: $TASK\nYou can keep '
                              "chatting — results will appear when done.",
                              '✅ Background task complete\nPrompt: "summarize the logs"\n\nThe logs are quiet.']
    assert shown[False] == shown[True]


def _skill(home: Path, name: str, about: str) -> None:
    folder = home / "skills" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {about}\n---\n\n# {name}\n\nDo the thing.\n")


def test_reload_skills_in_a_chat_answers_as_mains_gateway(chats: Callable[..., Chat]) -> None:
    """`/reload skills` rescans the profile's skills and says what was added or removed since the gateway last
    looked, and the count; the next message carries main's "[USER INITIATED SKILLS RELOAD: ...]" note to the model
    (in the notice envelope, words kept). Bare `/reload` lists its subcommands."""
    shown, asked = {}, {}
    for main in (True, False):
        chat = chats(main, [{"text": "Noted."}, {"text": "Again."}])
        shown[main] = [chat.say("/reload"), chat.say("hello")]
        chat.idle()
        shown[main].append(chat.say("/reload skills"))
        _skill(chat.home, "tea-brewer", "Brew green tea at the right heat.")
        shown[main].append(chat.say("/reload skills"))
        shown[main].append(chat.say("/reload skills"))
        shutil.rmtree(chat.home / "skills" / "tea-brewer")
        shown[main].append(chat.say("/reload skills"))
        chat.say("and now?")
        chat.idle()
        asked[main] = chat.asked()[-1]
    assert shown[True][3] == ["🔄 Skills Reloaded\n\n\u2795 Added Skills:\n    - tea-brewer: Brew green tea at the "
                              "right heat.\n\n📚 40 skill(s) available"]
    assert asked[True].startswith("[USER INITIATED SKILLS RELOAD:\n\nRemoved Skills:\n    - tea-brewer: ")
    assert shown[False] == shown[True]
    assert asked[False] == as_intended(asked[True])


@pytest.mark.xfail(strict=True, reason="WAITING (gateway, plans/gateway-v1.md 'From slash' 2026-12-19): main's "
                   "Telegram menu lists the skill commands when the gateway connects (telegram_menu_commands), and "
                   "that scan is what a first /reload skills compares with; the rewrite's menu lists no skills, so "
                   "nothing was offered and the first reload finds no change")
def test_a_first_reload_finds_a_skill_added_since_the_gateway_started(chats: Callable[..., Chat]) -> None:
    """A skill installed while the gateway runs is found by the first `/reload skills`: it compares with the
    commands the gateway offered when it started, not with the reload's own scan."""
    shown = {}
    for main in (True, False):
        chat = chats(main, [{"text": "Noted."}])
        chat.say("hello")
        chat.idle()
        _skill(chat.home, "tea-brewer", "Brew green tea at the right heat.")
        shown[main] = chat.say("/reload skills")
    assert shown[True] == ["🔄 Skills Reloaded\n\n\u2795 Added Skills:\n    - tea-brewer: Brew green tea at the right "
                           "heat.\n\n📚 40 skill(s) available"]
    assert shown[False] == shown[True]


def test_a_reload_before_the_chats_first_message_reaches_the_model(chats: Callable[..., Chat]) -> None:
    """`/reload skills` before the chat has said anything: the note still rides on its first message (main keeps
    it by the chat, not by a conversation)."""
    shown, asked = {}, {}
    for main in (True, False):
        chat = chats(main, [{"text": "Noted."}])
        shown[main] = [chat.say("/reload skills")]
        _skill(chat.home, "tea-brewer", "Brew green tea at the right heat.")
        shown[main].append(chat.say("/reload skills"))
        chat.say("hello")
        chat.idle()
        asked[main] = chat.asked()[-1]   # main's first-contact note rides on it too (intended.py)
    assert asked[True].startswith("[USER INITIATED SKILLS RELOAD:\n\nAdded Skills:\n    - tea-brewer: ")
    assert shown[False] == shown[True]
    assert asked[False] == as_intended(asked[True])


# Only https goes through the dead proxy: the paste services are https, the Telegram stand-in and the model are not
# (the rewrite's Telegram adapter takes `HTTPS_PROXY` itself: gateway-platforms.md, 19-12).
PASTES_CUT = {"https_proxy": "http://127.0.0.1:9", "no_proxy": "127.0.0.1,localhost"}
DEBUG = ("/debug", "/debug nous", "/debug do not upload", "/debug local", "/debug local upload", "/debug nous upload",
         "/debug upload")


def test_debug_in_a_chat_answers_as_mains_gateway(chats: Callable[..., Chat]) -> None:
    """The chat form of the notice until `/debug upload` (main #94876); `local` and `nous` refused in words; the
    upload, here through a dead proxy, failing in main's words with the error redacted."""
    shown = {}
    for main in (True, False):
        chat = chats(main, environ=PASTES_CUT)
        shown[main] = [chat.say(line) for line in DEBUG]
    assert shown[True][-1][0].startswith("✗ Failed to upload debug report: Failed to upload to any paste service:")
    assert shown[False] == shown[True]



# Only the rewrite's gateway is asked. Asked with HERMES_MANAGED=homebrew, a value both builds ignore (Homebrew's
# Hermes updates through `hermes update`), main's gateway started `hermes update --gateway` on main's checkout
# (19-12, stopped at its snapshot, nothing changed; plans/slash.md): a test must never let main reach that step.
# Two refusals stand between the rewrite's side and an update of this tree: the managed install and a fresh marker
# of a running update.
MANAGED = {"HERMES_MANAGED": "nixos"}


def test_update_in_a_managed_install_is_refused_in_mains_words(chats: Callable[..., Chat]) -> None:
    """A package manager's install answers chat `/update` with main's managed refusal (`"✗ " +
    format_managed_message(t("gateway.update.managed_action"))`), before any marker or process."""
    chat = chats(False, environ=MANAGED)
    marker = chat.home / ".update_pending.json"
    first = json.dumps({"platform": "telegram", "chat_id": "999", "timestamp": datetime.now().isoformat()})
    marker.write_text(first, encoding="utf-8")
    assert chat.say("/update") == ["✗ Cannot update Hermes Agent: this Hermes installation is managed by nixos.\n"
                                   "Use your package manager to upgrade or reinstall Hermes."]
    assert marker.read_text(encoding="utf-8") == first and not (chat.home / ".update_output.txt").exists()


def test_yolo_in_a_chat_answers_as_mains_gateway(tmp_path: Path) -> None:
    """Chat `/yolo` turns this chat's bypass the other way: on and off in a DM; in a group (its conversation shared
    unless sessions are per user: they are by default, so the group's is the sender's own) as main decides; a
    sender main does not count as admin, allowed the command, may not turn it on."""
    shown: dict[bool, list[str]] = {}
    for main in (True, False):
        with started(tmp_path / ("open-main" if main else "open-new")) as start:
            chat = start(main)
            shown[main] = [*(chat.say(line)[0] for line in ("/yolo", "/yolo", "/yolo")), _in_group(chat, "/yolo")]
        with started(tmp_path / ("gated-main" if main else "gated-new")) as start:
            chat = start(main, block={"allow_admin_from": ["999"], "user_allowed_commands": ["yolo"]})
            shown[main].append(chat.say("/yolo")[0])
    assert shown[True][:2] == ["⚡ YOLO mode ON for this session — all commands auto-approved. Use with caution.",
                               "⚠️ YOLO mode OFF for this session — dangerous commands will require approval."]
    assert shown[True][-1] == "Only gateway admins can turn on YOLO mode."
    assert shown[False] == shown[True]


SAVES = ("/save", "/save yaml", "/save md ../../elsewhere/notes.md", "/save json", "/save html redact", "/save md .",
         "/save md ..")


def _documents(chat: Chat) -> list[tuple[str, str, bytes]]:
    return [(str(params["document"][0]), str(params.get("caption")), params["document"][1])
            for params in chat.standin.sent("sendDocument")]


def test_save_in_a_chat_sends_the_export_as_mains_gateway(chats: Callable[..., Chat], tmp_path: Path) -> None:
    """Chat `/save`: bare is the usage; an unknown format says so above it; each export comes as a document named as
    typed (folders dropped) or `hermes_session_<id>.<format>`, captioned, before "Export complete."; the copy it was
    sent from is gone afterwards."""
    shown, sent = {}, {}
    for main in (True, False):
        scratch = tmp_path / f"tmp-{'main' if main else 'new'}"
        scratch.mkdir()
        chat = chats(main, environ={"TMPDIR": str(scratch)})
        chat.say("hello")
        chat.idle()
        shown[main] = [re.sub(r"'[^']*hermes_save_[^']*'", "'$TMP'", chat.say(line)[0]) for line in SAVES]
        until(lambda c=chat: len(_documents(c)) == 3, why="three documents")
        sent[main] = _documents(chat)
        order = [name for name, _ in chat.standin.calls if name in ("sendDocument", "sendMessage")]
        assert order[-4:-2] == ["sendDocument", "sendMessage"]   # the last export, then its "Export complete."
        if not main:   # main leaves the folder of a ".." it could not write; the rewrite removes both
            assert list(scratch.iterdir()) == []
    assert shown[True][0].startswith("/save — export the current session to a file\nUsage: /save <format>")
    assert shown[True][1].startswith("Unknown format 'yaml' — expected one of: json, md, html\n\n/save — export")
    assert shown[True][2:5] == ["Export complete."] * 3
    assert shown[True][5:] == ["Error exporting session: [Errno 21] Is a directory: '$TMP'"] * 2
    assert shown[False] == shown[True]
    named = {main: [tuple(re.sub(r"hermes_session_\w+\.", "hermes_session_ID.", text) for text in (name, caption))
                    for name, caption, _ in sent[main]] for main in (True, False)}
    assert [name for name, _ in named[True]] == ["notes.md", "hermes_session_ID.json", "hermes_session_ID.html"]
    assert named[False] == named[True]
    assert all(b"Hello there, friend." in body for main in (True, False) for _, _, body in sent[main])


def test_bg_in_a_chat_sends_the_files_its_answer_names_as_mains_gateway(chats: Callable[..., Chat],
                                                                        tmp_path: Path) -> None:
    """A background answer that names a file (`MEDIA:<path>`) comes as its words under the header, then the file as
    its kind (a picture: a photo), as main's background delivery sends it (run_background.py)."""
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
    shown, photos = {}, {}
    for main in (True, False):
        chat = chats(main, [{"text": f"Here is the chart.\nMEDIA:{chart}"}])
        shown[main] = chat.say("/bg draw the chart", answers=2)[1]
        until(lambda c=chat: c.standin.sent("sendPhoto"), why="the chart as a photo")
        photos[main] = len(chat.standin.sent("sendPhoto"))
    assert shown[True] == '✅ Background task complete\nPrompt: "draw the chart"\n\nHere is the chart.'
    assert shown[False] == shown[True] and photos[False] == photos[True] == 1


VERBOSE = ("/verbose", "/verbose", "/verbose loud", "/verbose off", "/verbose")


def test_verbose_in_a_chat_answers_as_mains_gateway(tmp_path: Path) -> None:
    """Chat `/verbose`: refused until the profile opts in (`display.tool_progress_command`); then it cycles from the
    mode in force, refuses a mode it does not know with the list, sets one by name, and saves it for this platform
    (`display.platforms.telegram.tool_progress`), as main does."""
    shown: dict[bool, list[str]] = {}
    saved: dict[bool, object] = {}
    for main in (True, False):
        with started(tmp_path / ("closed-main" if main else "closed-new")) as start:
            shown[main] = [start(main).say("/verbose")[0]]
        with started(tmp_path / ("open-main" if main else "open-new")) as start:
            chat = start(main, config={"display": {"tool_progress_command": True}})
            shown[main] += [chat.say(line)[0] for line in VERBOSE]
            written = yaml.safe_load((chat.home / "config.yaml").read_text())
            saved[main] = written["display"]["platforms"]["telegram"]["tool_progress"]
    assert shown[True][0].startswith("The /verbose command is not enabled for messaging platforms.")
    assert [text.split(" — ")[0] for text in shown[True][1:]] == [
        "⚙️ Tool progress: NEW", "⚙️ Tool progress: ALL",
        "Usage: /verbose cycles tool progress; /verbose off|new|all|verbose|log sets it.", "⚙️ Tool progress: OFF",
        "⚙️ Tool progress: NEW"]
    assert shown[False] == shown[True] and saved[False] == saved[True] == "new"


FOOTER = ("/footer status", "/footer", "/footer bogus", "/footer status", "/footer off", "/footer on")


def test_footer_in_a_chat_answers_as_mains_gateway(chats: Callable[..., Chat]) -> None:
    """Chat `/footer`: the state in force on `status`; bare turns it the other way; an unknown word gets the usage;
    on shows a preview of the line (the model the next turn runs, the folder it runs in); saved as main's chats save
    it (`display.runtime_footer.enabled`). The folder is each side's own."""
    shown, saved = {}, {}
    for main in (True, False):
        chat = chats(main)
        shown[main] = [re.sub(r"(Example: fake-model · )\S+", r"\1$CWD", chat.say(line)[0]) for line in FOOTER]
        saved[main] = yaml.safe_load((chat.home / "config.yaml").read_text())["display"]["runtime_footer"]
    assert shown[True][1] == ("📎 Runtime footer: ON\nExample: fake-model · $CWD\n"
                              "_(saved globally — takes effect on next message)_")
    assert shown[False] == shown[True] and saved[False] == saved[True] == {"enabled": True}
