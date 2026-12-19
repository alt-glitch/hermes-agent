"""Bare `hermes` (and `--tui`) through the real process in a pseudo-terminal, with `fake_provider.py` as
the model: the launcher starts the terminal UI (`apps/tui/dist/hermes-terminal.js` on node), the UI's
backend answers a message, and after the UI exits the last exchange stays on the normal screen, the
launcher prints main's resume epilogue and removes the active-session file the UI wrote. A launch
that names no usable session stops with main's error before the UI starts."""

import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from tests.integration.waiting import until

from hermes.plugins.installation.defaults import shipped_defaults

HERE = Path(__file__).resolve().parent
NEW = Path(sys.executable).parent / "hermes"
BUNDLE = HERE.parents[1] / "apps" / "tui" / "dist" / "hermes-terminal.js"
ALT_SCREEN = b"\x1b[?1049h"
PROMPT = "\u276f"  # the composer's glyph
READY = "\u25cf "  # the status line's solid dot: the backend answered

sys.path.insert(0, str(HERE))
from repl_pty import IDE_VARIABLES, Terminal  # noqa: E402

needs_ui = pytest.mark.skipif(not BUNDLE.is_file() or shutil.which("node") is None,
                              reason="the TUI bundle is built by `just tui build` (apps/tui) and runs on node")


def _fake():
    spec = importlib.util.spec_from_file_location("fake_provider", HERE / "fake_provider.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class World:
    def __init__(self, root: Path, steps: list[dict]) -> None:
        self.home, self.work, self.tmp = root / "home", root / "work", root / "tmp"
        for folder in (self.home, self.work, self.tmp):
            folder.mkdir()
        self.server = _fake().serve(steps, root / "requests.jsonl")
        port = self.server.server_address[1]
        (self.home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n"
            # the metrics-sharing offer already answered, so the classic REPL starts at its prompt
            "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n"
            # the default plugins were offered once and taken away, so a conversation's start (main's default-plugin
            # pass) leaves config.yaml as it is and the tests that compare it see only what the UI wrote
            + "".join(f"{line}\n" for line in ["_default_plugins_enabled:", *(f"  - {name}" for name in shipped_defaults())]))
        (self.home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON", *IDE_VARIABLES))}
        # TMPDIR: the active-session file is made here, so the test can see it come and go.
        self.env.update(HERMES_HOME=str(self.home), TMPDIR=str(self.tmp), TERM="xterm-256color", TZ="UTC",
                        LANG="C.UTF-8", LC_ALL="C.UTF-8", HERMES_NO_UPDATE_CHECK="1")

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def leftovers(self) -> list[str]:
        return sorted(p.name for p in self.tmp.glob("hermes-tui-active-session-*"))


@pytest.fixture
def world(tmp_path: Path):
    made = World(tmp_path, [{"text": "Hello from the fake model."}])
    yield made
    made.close()


@needs_ui
def test_a_message_through_the_ui_then_main_epilogue(world: World) -> None:
    with Terminal.spawn([str(NEW), "--tui"], env=world.env, cwd=world.work, columns=100, lines=30) as term:
        term.wait_text(PROMPT, timeout=30)
        assert world.leftovers(), "the UI runs with an active-session file"
        term.wait_text(READY, timeout=60)
        term.type("Hi there")
        term.press("enter")
        term.wait_text("Hello from the fake model.", timeout=60)
        term.wait_text("Fake title", timeout=30)  # the turn is stored once the title lands
        term.press("ctrl-c")
        code = term.wait_exit(30)
        after = term.raw[term.raw.rfind(b"\x1b[?1049l"):].decode("utf-8", "replace").replace("\r\n", "\n")
    assert code in (0, 130), after
    sid = re.search(r"--resume (\S+)", after)
    assert sid, after
    assert "\u276f Hi there\n\nHello from the fake model.\n" in after  # the last exchange stays
    assert after.endswith(
        f"Resume this session with:\n  hermes --tui --resume {sid[1]}\n  hermes --tui -c \"Fake title\"\n\n"
        f"Session:        {sid[1]}\nTitle:          Fake title\nMessages:       2\n"
        "Tokens:         15 (in 10, out 5, cache 0, reasoning 0)\n")
    assert world.leftovers() == []


@needs_ui
def test_setup_runs_this_installs_wizard_in_the_terminal_and_comes_back(world: World) -> None:
    """`/setup` (main's Ink setupHandoff): the UI hands the terminal to `hermes setup` of the install that started it
    (the launcher's HERMES_BIN), and takes it back when the wizard exits, saying how it ended."""
    with Terminal.spawn([str(NEW)], env=world.env, cwd=world.work, columns=100, lines=30) as term:
        term.wait_text(READY, timeout=60)
        term.type("/setup")
        term.press("enter")
        term.wait_text("How do you want to power Hermes?", timeout=60)  # the wizard's own first question
        term.press("esc")  # the wizard's cancel
        term.wait_text(re.compile(r"hermes setup exited with code \d+|setup complete"), timeout=60)
        term.press("ctrl-d")
        assert term.wait_exit(30) in (0, 130)


@needs_ui
def test_update_leaves_the_ui_and_runs_this_installs_hermes_update(world: World) -> None:
    """`/update` (main's Ink core.ts `update` + main_tui_launch's exit 42): the UI says it is leaving, exits 42, and the
    launcher prints main's line and becomes `hermes update` with no chat flags; no resume epilogue. The home says it
    is managed, so the update refuses (main's words) instead of touching this checkout."""
    (world.home / ".managed").write_text("nixos\n")
    with Terminal.spawn([str(NEW), "--tui"], env=world.env, cwd=world.work, columns=100, lines=30) as term:
        term.wait_text(READY, timeout=60)
        term.type("/update")
        term.press("enter")
        term.wait_text("exiting TUI to run update...", timeout=30)
        code = term.wait_exit(60)
        after = term.raw[term.raw.rfind(b"\x1b[?1049l"):].decode("utf-8", "replace").replace("\r\n", "\n")
    assert "\n\u2624 Launching update...\n" in after, after
    assert after.rstrip().endswith("Cannot update Hermes Agent: this Hermes installation is managed by nixos.\n"
                                   "Use your package manager to upgrade or reinstall Hermes."), after
    assert "Resume this session" not in after
    assert code == 2, "the launcher became `hermes update`: this is its refusal's exit code, not the UI's 42"
    assert world.leftovers() == []


def _no_ui(world: World, *argv: str) -> tuple[int, str]:
    with Terminal.spawn([str(NEW), *argv], env=world.env, cwd=world.work, columns=100, lines=30) as term:
        code = term.wait_exit(30)
        raw = bytes(term.raw)
    assert ALT_SCREEN not in raw, "the UI must not start"
    assert world.leftovers() == []
    return code, raw.decode().replace("\r\n", "\n")


def test_a_title_that_names_no_session_stops_before_the_ui(world: World) -> None:
    code, out = _no_ui(world, "--tui", "-c", "no such chat")
    assert (code, out) == (1, "No session found matching 'no such chat'.\nUse 'hermes sessions list' to see "
                              "available sessions, or pass --create-if-missing to start a new session with that "
                              "title.\n")


def test_resume_latest_with_no_tui_session_stops_before_the_ui(world: World) -> None:
    code, out = _no_ui(world, "--tui", "--resume", "latest")
    assert (code, out) == (1, "No previous TUI session found to resume.\n"
                              "Use 'hermes sessions list' to see available sessions.\n")
    code, out = _no_ui(world, "--tui", "-c")
    assert (code, out) == (1, "No previous TUI session to continue. Start a new one with `hermes`, or list "
                              "sessions with `hermes sessions list`.\n")


def _lines(world: World, *argv: str, text: str = "Hi there\n") -> subprocess.CompletedProcess[str]:
    """`hermes ARGV` with stdin a pipe: the line fallback (no terminal), answering *text*."""
    if not BUNDLE.is_file() or shutil.which("node") is None:
        pytest.skip("the TUI bundle is not built")
    return subprocess.run([str(NEW), *argv], env=world.env, cwd=world.work, input=text, capture_output=True,
                          text=True, timeout=90, check=False)


def _requests(log: Path) -> list[dict]:
    import json

    return [json.loads(line) for line in log.read_text().splitlines() if line] if log.exists() else []


def test_the_launch_endpoint_key_and_reasoning_reach_the_session(world: World, tmp_path: Path) -> None:
    """main's classic chat takes `--base-url`, `--api-key` and `--reasoning` for this launch (`_explicit_*`);
    the one UI carries them into the session it creates: the request goes to that endpoint with that key."""
    other = _fake().serve([{"text": "From the other endpoint."}], tmp_path / "other.jsonl")
    try:
        done = _lines(world, "chat", "--base-url", f"http://127.0.0.1:{other.server_address[1]}/v1",
                      "--api-key", "sk-launch-only", "--reasoning", "high")
    finally:
        other.shutdown()
        other.server_close()
    assert done.returncode == 0, done.stderr
    assert "From the other endpoint." in done.stdout
    sent = [r for r in _requests(tmp_path / "other.jsonl") if "messages" in r["body"]]
    assert sent and all(r["headers"].get("authorization") == "Bearer sk-launch-only" for r in sent)
    assert _requests(tmp_path / "requests.jsonl") == []  # the profile's endpoint saw nothing
    assert "sk-launch-only" not in (world.home / "state.db").read_bytes().decode("latin1")


@pytest.mark.parametrize("argv", [[], ["--tui"], ["--cli"], ["chat"]])
def test_without_a_terminal_the_ui_is_plain_lines(world: World, argv: list[str]) -> None:
    """A pipe, CI or a script: the line fallback answers each line as plain text (main's classic prompt
    read the pipe; this tree used to exit 69), and `--cli` is the same launch, not another program."""
    done = _lines(world, *argv)
    assert done.returncode == 0, done.stderr
    assert "Hello from the fake model." in done.stdout and "\x1b" not in done.stdout
    assert "Resume this session" not in done.stdout  # stdout is the replies alone off a terminal
    assert world.leftovers() == []


def test_the_run_budget_is_refused_before_anything_starts(world: World) -> None:
    done = _lines(world, "chat", "--run-budget", "5")
    assert (done.returncode, done.stdout) == (69, "")
    assert done.stderr == "`hermes --run-budget` is not in this build of Hermes yet.\n"


@needs_ui
def test_a_dumb_terminal_keeps_the_line_prompt_even_with_a_pty(world: World) -> None:
    env = {**world.env, "TERM": "dumb"}
    with Terminal.spawn([str(NEW), "--tui"], env=env, cwd=world.work, columns=100, lines=30) as term:
        term.wait_text(">", timeout=30)
        term.type("Hi there")
        term.press("enter")
        term.wait_text("Hello from the fake model.", timeout=30)
        assert ALT_SCREEN not in bytes(term.raw)
        term.press("ctrl-d")
        assert term.wait_exit(30) == 0
    assert world.leftovers() == []


@needs_ui
@pytest.mark.parametrize("argv", [[], ["--tui"], ["--cli"], ["chat", "--cli"]])
def test_bare_hermes_and_its_old_aliases_open_the_one_ui(world: World, argv: list[str]) -> None:
    with Terminal.spawn([str(NEW), *argv], env=world.env, cwd=world.work, columns=100, lines=30) as term:
        term.wait_text(READY, timeout=60)
        assert ALT_SCREEN in bytes(term.raw)
        term.press("ctrl-c")
        assert term.wait_exit(30) in (0, 130)


@needs_ui
def test_a_query_on_a_terminal_seeds_the_conversation(world: World, tmp_path: Path) -> None:
    """main: `-q` on a real terminal is "submitted literally as the first turn" of an interactive session;
    a leading slash is text, not a command."""
    with Terminal.spawn([str(NEW), "chat", "-q", "/help me with this"], env=world.env, cwd=world.work, columns=100,
                        lines=30) as term:
        term.wait_text("Hello from the fake model.", timeout=60)
        # The turn ended (its end row): Ctrl+C now quits instead of interrupting.
        term.wait_text(re.compile(r"\u2713 [\d.]+s"), timeout=60)
        term.press("ctrl-c")
        term.wait_exit(30)
    sent = [r["body"] for r in _requests(tmp_path / "requests.jsonl") if "messages" in r["body"]]
    assert sent[0]["messages"][-1] == {"role": "user", "content": "/help me with this"}


@needs_ui
def test_a_closed_terminal_leaves_no_active_session_file(world: World) -> None:
    with Terminal.spawn([str(NEW), "--tui"], env=world.env, cwd=world.work, columns=100, lines=30) as term:
        term.wait_text(READY, timeout=60)
        assert world.leftovers()
        launcher = term.proc
    # leaving the block hung up the terminal (SIGHUP to its process group)
    launcher.wait(10)
    assert world.leftovers() == []


@needs_ui
@pytest.mark.parametrize(("flags", "expected"), [
    (["--model", "m"], "m"),
    (["--model", "vendor/other:beta"], "vendor/other:beta"),
    (["--provider", "custom:lab"], "fake-model"),
    (["--provider", "custom:lab", "-m", "other"], "other"),
    (["-m", "custom:lab:other:beta"], "other:beta"),
])
def test_tui_model_selection_reaches_only_the_chosen_provider(world: World, flags: list[str], expected: str) -> None:
    config = world.home / "config.yaml"
    log = world.home.parent / "requests.jsonl"
    named = "custom:lab" in " ".join(flags)
    port = world.server.server_address[1]
    base = config.read_text()
    if named:
        base = base.replace(f":{port}/v1", ":1/v1")
    settings = base + (f"providers:\n  lab:\n    base_url: http://127.0.0.1:{port}/v1\n"
                       "    api_key: synthetic-lab-key\n")
    config.write_text(settings)
    done = subprocess.run([str(NEW), "--tui", *flags], env={**world.env, "HERMES_TUI_PROVIDER": "stale"},
                          cwd=world.work, input="Hi there\n", capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert "Hello from the fake model." in done.stdout
    first = _fake().requests(log)[0]
    assert first["body"]["model"] == expected
    if named:
        assert first["headers"]["authorization"] == "Bearer synthetic-lab-key"
    assert config.read_text() == settings


@pytest.fixture
def other_provider(tmp_path: Path):
    log = tmp_path / "other.jsonl"
    server = _fake().serve([{"text": "Wrong endpoint."}], log)
    try:
        yield server.server_address[1], log
    finally:
        server.shutdown()
        server.server_close()


@needs_ui
@pytest.mark.parametrize("named", [False, True])
def test_open_terminal_shows_launch_model_and_resumes_the_saved_route(
    world: World, named: bool, other_provider: tuple[int, Path],
) -> None:
    other_port, other_log = other_provider
    config = world.home / "config.yaml"
    flags = ["--model", "picked-here"]
    settings = config.read_text()
    if named:
        port = world.server.server_address[1]
        settings = settings.replace(f":{port}/v1", f":{other_port}/v1") + (
            f"providers:\n  lab:\n    base_url: http://127.0.0.1:{port}/v1\n    api_key: synthetic-lab-key\n")
        config.write_text(settings)
        flags.extend(["--provider", "custom:lab"])
    log = world.home.parent / "requests.jsonl"
    with Terminal.spawn([str(NEW), "--tui", *flags], env=world.env, cwd=world.work,
                        columns=100, lines=30) as term:
        term.wait_text(READY, timeout=60)
        term.wait_text("picked-here", timeout=30)
        term.type("first user message")
        term.press("enter")
        term.wait_text("Hello from the fake model.", timeout=60)
        term.wait_text("Fake title", timeout=30)
        term.press("ctrl-c")
        assert term.wait_exit(30) in (0, 130)
        sid = re.search(r"--resume (\S+)", term.raw.decode("utf-8", "replace"))
    assert sid
    done = subprocess.run([str(NEW), "--tui", "--resume", sid[1], "--model", "fresh-only"], env=world.env,
                          cwd=world.work, input="second user message\n", capture_output=True, text=True,
                          timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert not _fake().requests(other_log)
    assert "done" in done.stdout
    requests = [r["body"] for r in _fake().requests(log) if r["body"].get("stream")]
    assert [body["model"] for body in requests] == ["picked-here", "picked-here"]
    assert config.read_text() == settings


@needs_ui
@pytest.mark.parametrize("flags", [["--native"], ["chat", "--tui-native"], ["--tui"]])
def test_native_mode_leaves_scrollback_and_mouse_to_the_terminal(world: World, flags: list[str]) -> None:
    if flags == ["--tui"]:
        with (world.home / "config.yaml").open("a") as config:
            config.write("display:\n  tui_native: true\n")
    with Terminal.spawn([str(NEW), *flags], env=world.env, cwd=world.work, columns=92, lines=24) as term:
        term.wait_text(READY, timeout=60)
        term.type("Use my terminal")
        term.press("enter")
        term.wait_text("Hello from the fake model.", timeout=60)
        term.wait_text(re.compile(r"\u2713 [\d.]+s"), timeout=30)  # the turn's end row
        term.press("ctrl-c")
        assert term.wait_exit(30) in (0, 130)
        output = bytes(term.raw)
    assert ALT_SCREEN not in output
    assert not re.search(rb"\x1b\[\?(?:1000|1002|1003|1006)h", output)
    assert b"Hello from the fake model." in output


def counters(database: Path) -> list[tuple[str, str, int]]:
    with sqlite3.connect(database) as db:
        return db.execute("SELECT metric_name, dimensions_json, value FROM counter_aggregates").fetchall()


@needs_ui
def test_the_ui_reports_its_slash_commands_and_ready_time_for_shared_metrics(world: World) -> None:
    """With collection on, a command typed in the UI and the UI's launch-to-ready time are counted for the
    terminal UI (`main`'s Ink TUI calls `shared_metrics.slash_command` and `.startup_latency`), the
    command by its registry name only."""
    config = world.home / "config.yaml"
    config.write_text(config.read_text().replace("enabled: false", "enabled: true"))
    with Terminal.spawn([str(NEW), "--tui"], env=world.env, cwd=world.work, columns=100, lines=30) as term:
        term.wait_text(READY, timeout=60, screen_only=True)
        term.wait_idle(1000)   # the backend answered and the UI's boot settled
        term.type("/help zqsecret")
        term.press("enter")
        term.wait_text("Filtered by", timeout=30)   # it ran
        # The status dot shows when the backend answers; the UI reports its ready time once its first screen's
        # reads finish, which a loaded host can take past the /help above: quit once it has, not before.
        database = world.home / "telemetry" / "shared_metrics" / "metrics.sqlite3"
        until(lambda: database.exists() and any(row[0] == "hermes.startup.latency" for row in counters(database)),
              timeout=60,
              why=lambda: counters(database) if database.exists() else "no metrics database")
        term.press("ctrl-c")
        term.wait_exit(30)
    rows = counters(database)
    counted = {(name, dims): value for name, dims, value in rows}
    assert counted.get(("hermes.slash_command.count", '{"command":"help","execution_surface":"tui"}')) == 1, rows
    assert [json.loads(dims)["surface"] for name, dims, _ in rows if name == "hermes.startup.latency"] == ["tui"]
    assert "zqsecret" not in database.read_bytes().decode("utf-8", "replace")


@needs_ui
def test_the_context_gauge_counts_against_the_models_own_window(tmp_path: Path) -> None:
    """The status line's context gauge counts against the model's own window (the model tables, as
    compaction counts it, from `session.info`), not the fallback every unknown model gets: main's
    `15/1M` for gpt-4.1-nano's 1,047,576 tokens, where an unknown model counts 256K. Moved here from the
    classic REPL's test (tests/e2e/test_cli_repl_status.py) before the REPL is deleted."""
    made = World(tmp_path, [{"text": "Hello there, friend."}])
    try:
        config = made.home / "config.yaml"
        config.write_text(config.read_text().replace("default: fake-model", "default: openai/gpt-4.1-nano"))
        with Terminal.spawn([str(NEW)], env=made.env, cwd=made.work, columns=100, lines=30) as term:
            term.wait_text(READY, timeout=60)
            term.type("hello")
            term.press("enter")
            term.wait_text("Hello there, friend.", timeout=60)
            # The gauge reads the finished turn's context (prompt and reply), against the 1M window.
            term.wait_text(re.compile(r"\b[1-9]\d*/1M 0%"), timeout=30, screen_only=True)
            status = next(row for row in term.screen_lines() if row.startswith(READY))
            assert re.search(r"\b15/1M 0%", status), status   # main's REPL reads 15/1M here
    finally:
        made.close()


@needs_ui
def test_completion_offers_the_trusted_projects_skills(world: World) -> None:
    """Launched in a trusted project, the terminal UI's completion offers the project's own skills: it lists its
    commands for the conversation's folder (`main`'s client lists `commands.catalog` for its session)."""
    (world.work / ".git").write_text("gitdir: ../tree")
    folder = world.work / ".hermes" / "skills" / "kettle-timer"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: kettle-timer\ndescription: Time the kettle for oolong.\n---\n\n"
                                     "# kettle-timer\n\nDo the thing.\n")
    with (world.home / "config.yaml").open("a") as config:
        config.write(f"skills:\n  trusted_project_dirs: [{json.dumps(str(world.work))}]\n")
    with Terminal.spawn([str(NEW), "--tui"], env=world.env, cwd=world.work, columns=100, lines=30) as term:
        term.wait_text(READY, timeout=60, screen_only=True)
        term.wait_idle(1000)   # the backend answered and the UI listed its commands
        term.type("/kettle-t")
        term.wait_text("Time the kettle", timeout=30, screen_only=True)
        term.press("ctrl-c")
        term.press("ctrl-c")
        term.wait_exit(30)


def test_reload_skills_offers_a_skill_installed_while_the_ui_runs(world: World) -> None:
    """A skill installed while the terminal UI runs: `/reload skills` reports it added, and the UI lists the
    commands again so completion offers it (`main`'s client re-reads its catalog after `skills.reload`)."""
    with Terminal.spawn([str(NEW), "--tui"], env=world.env, cwd=world.work, columns=100, lines=30) as term:
        term.wait_text(READY, timeout=60, screen_only=True)
        term.wait_idle(1000)   # the backend answered and the UI listed its commands
        folder = world.home / "skills" / "tea-brewer"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("---\nname: tea-brewer\ndescription: Brew green tea at the right heat.\n"
                                         "---\n\n# tea-brewer\n\nDo the thing.\n")
        term.type("/reload skills")
        term.press("enter")
        term.wait_text("tea-brewer", timeout=30, screen_only=True)
        term.wait_idle(1000)
        term.type("/tea-br")
        term.wait_text("Brew green tea", timeout=30, screen_only=True)
        term.press("ctrl-c")
        term.press("ctrl-c")
        term.wait_exit(30)
