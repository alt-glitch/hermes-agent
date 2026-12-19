"""`hermes -z` with the launch options around it, differential: `--continue`, `-c` and `--resume latest`
continue the latest stored conversation for one turn, and the options a one-shot
turn cannot take are refused with main's words, through `main` and through this tree, each in its own
home with the scripted provider. Compared: exit code, stdout, stderr, and the user messages each request
carried (a continued turn sends the earlier exchange).

Not covered: `--in` (it only changes the directory first), the resume policy check of repeated creation
flags (main compares them with the session's frozen launch request, which this tree does not keep).
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import environment, hermes, launcher, requires_main
from tests.differential.pty_pair import stop_daemons
from tests.e2e import fake_provider

pytestmark = [requires_main, pytest.mark.platforms("linux")]

NEW = Path(sys.executable).parent / "hermes"


class Home:
    """One side's home, working directory and scripted provider, kept across several runs."""

    def __init__(self, root: Path, main: bool, steps: list[dict]) -> None:
        self.main, self.root = main, root
        self.home, self.work, self.log = root / "home", root / "work", root / "requests.jsonl"
        self.home.mkdir(parents=True)
        self.work.mkdir()
        self.server = fake_provider.serve(steps, self.log, "Fake title")
        port = self.server.server_address[1]
        (self.home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n")
        (self.home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")

    def run(self, *argv: str) -> tuple[int, str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON"))}
        if self.main:
            env.update(environment())
        env.update(HERMES_HOME=str(self.home), BENCH_HOME=str(self.home), BENCH_CWD=str(self.work), TZ="UTC",
                   NO_COLOR="1", TERM="dumb", HERMES_NO_UPDATE_CHECK="1")
        command = [str(launcher()), str(hermes())] if self.main else [str(NEW)]
        done = subprocess.run([*command, *argv], env=env, cwd=self.work, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=300, check=False)
        return done.returncode, done.stdout, done.stderr

    def user_messages(self) -> list[list[str]]:
        bodies = [json.loads(line)["body"] for line in self.log.read_text().splitlines() if line] \
            if self.log.exists() else []
        return [[m["content"] for m in body["messages"] if m["role"] == "user" and isinstance(m["content"], str)]
                for body in bodies if "messages" in body and body.get("tools")]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        stop_daemons(self.root)


def both(tmp_path: Path, steps: list[dict], script: list[tuple[str, ...]]) -> tuple[list, list]:
    results = []
    for main in (True, False):
        side = Home(tmp_path / ("main" if main else "new"), main, steps)
        try:
            runs = [side.run(*argv) for argv in script]
        finally:
            side.close()
        results.append(([(code, out) for code, out, _err in runs], side.user_messages()))
    return results[0], results[1]


SCRIPT = [{"text": "First answer."}, {"text": "Second answer."}, {"text": "Third answer."}]


@pytest.mark.parametrize("again", [("--continue",), ("--resume", "latest"), ("-c",)])
def test_a_one_shot_turn_continues_the_latest_chat(tmp_path: Path, again: tuple[str, ...]) -> None:
    main, new = both(tmp_path, SCRIPT, [("-z", "first question"), ("-z", "second question", *again)])
    assert new == main
    assert new[1][-1] == ["first question", "second question"]


@pytest.mark.parametrize("argv", [
    ("-z", "hi", "--continue"),
    ("-z", "hi", "-c", "no such chat"),
    ("-z", "hi", "--resume", "no-such-id"),
])
def test_a_one_shot_turn_with_nothing_to_continue_says_so_like_main(tmp_path: Path, argv: tuple[str, ...]) -> None:
    sides = []
    for main in (True, False):
        side = Home(tmp_path / ("main" if main else "new"), main, SCRIPT)
        try:
            sides.append(side.run(*argv))
        finally:
            side.close()
    assert sides[1] == sides[0]


@pytest.mark.parametrize("argv", [
    ("-z", "hi", "--worktree"),
    ("-z", "hi", "--image", "/nonexistent.png"),
    ("-z", "hi", "--no-restore-cwd"),
    ("-z", "hi", "-w", "--image", "/nonexistent.png"),
])
def test_options_a_one_shot_turn_cannot_take_are_refused_like_main(tmp_path: Path, argv: tuple[str, ...]) -> None:
    sides = []
    for main in (True, False):
        side = Home(tmp_path / ("main" if main else "new"), main, SCRIPT)
        try:
            sides.append(side.run(*argv))
        finally:
            side.close()
    assert sides[1] == sides[0]
    assert sides[1][0] == 2


def _rooted(tmp_path: Path, side: tuple[list, list]) -> tuple[list, list]:
    """*side* with each home's root spelled `<root>` (`hermes pause` names the sentinel under the home)."""
    runs, messages = side
    roots = (str(tmp_path / "main"), str(tmp_path / "new"))
    return [(code, out.replace(roots[0], "<root>").replace(roots[1], "<root>")) for code, out in runs], messages


HELD = "⏸️ Hermes is paused (maintenance). New work is on hold; run `hermes resume` to pick things back up."


@pytest.mark.parametrize("turn", [("-z", "hi"), ("chat", "-Q", "-q", "hi")])
def test_a_one_shot_turn_waits_while_hermes_is_paused(tmp_path: Path, turn: tuple[str, ...]) -> None:
    """`hermes pause` holds new turns on every surface (main's GW-1 #134889): the one-shot turn says so (-z: the
    notice on stdout, exit 2; -Q: on stderr, exit 1), sends nothing to the provider, and runs after `hermes
    resume`."""
    main, new = both(tmp_path, SCRIPT, [("pause", "--reason", "maintenance"), turn, ("resume",), turn])
    main, new = (_rooted(tmp_path, side) for side in (main, new))
    assert new == main
    assert new[0][1] == ((2, HELD + "\n") if turn[0] == "-z" else (1, "")) and new[1] == [["hi"]]


def test_a_single_query_waits_while_hermes_is_paused(tmp_path: Path) -> None:
    """`chat -q` while paused: exit 1 with the notice where the turn's failure goes, nothing sent (main wraps it
    in its model-failure copy inside the answer box; this tree's -q prints a failed turn's error as a line)."""
    side = Home(tmp_path / "new", False, SCRIPT)
    try:
        side.run("pause", "--reason", "maintenance")
        code, out, err = side.run("chat", "-q", "hi")
        side.run("resume")
        again = side.run("chat", "-q", "hi")
    finally:
        side.close()
    assert (code, err) == (1, "") and out.startswith("Query: hi\n") and HELD in out
    assert again[0] == 0 and "First answer." in again[1]
    assert side.user_messages() == [["hi"]]


def _held_turn(tmp_path: Path, turn: tuple[str, ...], reports: list | None = None) -> list[tuple[int, str, str]]:
    """*turn* run while paused on each side (main, then this tree), the home root and session ids masked; a
    `<usage>` word is the side's usage report path, its JSON appended to *reports*."""
    sides = []
    for main in (True, False):
        side = Home(tmp_path / ("main" if main else "new"), main, SCRIPT)
        try:
            side.run("pause", "--reason", "maintenance")
            usage = side.root / "usage.json"
            code, out, err = side.run(*(str(usage) if word == "<usage>" else word for word in turn))
            assert side.user_messages() == []
            if reports is not None:
                reports.append(json.loads(usage.read_text()) if usage.exists() else None)
        finally:
            side.close()
        ids = set(re.findall(r"local-[0-9a-f]+", out + err))
        mask = [(str(side.root), "<root>"), *((found, "<id>") for found in ids)]
        for old, new in mask:
            out, err = out.replace(old, new), err.replace(old, new)
        sides.append((code, out, re.sub(r"Duration: +\S+", "Duration: <t>", err)))
    return sides


def test_a_quiet_single_query_while_paused_says_so_on_stderr_like_main(tmp_path: Path) -> None:
    main, new = _held_turn(tmp_path, ("chat", "-Q", "-q", "hi"))
    assert new == main == (1, "", f"Error: {HELD}\n\nsession_id: <id>\n")


def test_a_stream_json_query_while_paused_matches_main(tmp_path: Path) -> None:
    main, new = _held_turn(tmp_path, ("chat", "-q", "hi", "--format", "stream-json"))
    records = [[{k: v for k, v in json.loads(line).items() if k not in ("timestamp", "duration_ms")}
                for line in out.splitlines()] for _code, out, _err in (main, new)]
    assert (new[0], records[1], new[2]) == (main[0], records[0], main[2])


def test_a_one_shot_usage_report_while_paused_matches_main(tmp_path: Path) -> None:
    reports: list = []
    main, new = _held_turn(tmp_path, ("-z", "hi", "--usage-file", "<usage>"), reports)
    assert all(str(report["session_id"]).startswith("local-") for report in reports)
    assert new == main and [{**report, "session_id": "<id>"} for report in reports][1] == {**reports[0],
                                                                                            "session_id": "<id>"}


@pytest.mark.xfail(strict=True, reason="main's `chat -q` wraps a failed turn in its model-failure copy inside the "
                   "answer box and stores the user's message (summary 'Messages: 1'); this tree's -q prints the "
                   "failure as one error line and stores nothing (plans/terminal-v1.md 'From cli' 09:55)")
def test_a_single_query_while_paused_matches_main(tmp_path: Path) -> None:
    main, new = _held_turn(tmp_path, ("chat", "-q", "hi"))
    assert new == main


def test_a_stream_json_query_names_its_new_session_on_stderr_like_main(tmp_path: Path) -> None:
    sides = []
    for main in (True, False):
        side = Home(tmp_path / ("main" if main else "new"), main, SCRIPT)
        try:
            code, _out, err = side.run("chat", "-q", "hi", "--format", "stream-json")
        finally:
            side.close()
        sides.append((code, re.sub(r"local-[0-9a-f]+", "<id>", err)))
    assert sides[1] == sides[0] == (0, "Session: <id>\n\nsession_id: <id>\n")


def test_a_continued_stream_json_query_says_on_stderr_what_main_does(tmp_path: Path) -> None:
    sides = []
    for main in (True, False):
        side = Home(tmp_path / ("main" if main else "new"), main, SCRIPT)
        try:
            side.run("-z", "first question")
            code, _out, err = side.run("chat", "-q", "again", "--continue", "--format", "stream-json")
        finally:
            side.close()
        sides.append((code, re.sub(r"local-[0-9a-f]+", "<id>", err)))
    assert sides[1] == sides[0]
