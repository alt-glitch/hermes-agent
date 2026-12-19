"""The terminal and process_manage tools on the local backend: real bash, real process trees, a real
home on disk. Every conversation is closed at the end, which must leave no process behind."""

import json
import os
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.proc import ProcessId, pid_alive
from hermes.model.cancel import Stop
from hermes.tools.exec import completions, next_completion
from hermes.tools.exec.processes_tool import process_manage
from hermes.tools.exec.terminal import terminal
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("posix")


def _context(tmp: Path, *, session: str = "conv", extra_env: dict[str, str] | None = None,
             config_yaml: str = "", **fields: object) -> ToolContext:
    work, home_dir = tmp / "work", tmp / "home"
    work.mkdir(exist_ok=True)
    home_dir.mkdir(exist_ok=True)
    if config_yaml:
        (home_dir / "config.yaml").write_text(config_yaml, encoding="utf-8")
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp), "TMPDIR": str(tmp), **(extra_env or {})}
    home = Home.at(home_dir)
    config = ConfigStore(Path(os.fspath(home))).load(lookup=environ.get)
    return ToolContext(home=home, cwd=work.resolve(), environ=environ, config=config, session_id=session,
                       platform="cli", state=ConversationState(), **fields)  # type: ignore[arg-type]


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[ToolContext]:
    context = _context(tmp_path)
    yield context
    context.state.close()


def run(ctx: ToolContext, **args: object) -> dict:
    return json.loads(terminal(args, ctx))


def manage(ctx: ToolContext, **args: object) -> dict:
    return json.loads(process_manage(args, ctx))


def test_foreground_exit_codes_and_the_directory_carries(ctx: ToolContext) -> None:
    assert run(ctx, command="mkdir -p a/b && cd a/b && export X=1")["cwd"] == str(ctx.cwd / "a" / "b")
    assert run(ctx, command='echo "$X $PWD"')["output"] == f"1 {ctx.cwd / 'a' / 'b'}"
    assert run(ctx, command="exit 7")["exit_code"] == 7
    assert run(ctx, command="true", workdir="missing")["exit_code"] == 126
    late = run(ctx, command="sleep 30", timeout=1)
    assert (late["exit_code"], late["output"]) == (124, "[Command timed out after 1s]")


def test_an_interrupt_kills_the_tree_and_answers_130(ctx: ToolContext) -> None:
    import threading

    threading.Timer(0.5, lambda: ctx.cancel.set(Stop("stop"))).start()
    started = time.monotonic()
    answer = run(ctx, command="bash -c 'sleep 30 & wait'; echo never")
    assert answer["exit_code"] == 130 and "[Command interrupted]" in answer["output"]
    assert time.monotonic() - started < 10


def test_a_deleted_directory_falls_back_and_says_so(ctx: ToolContext) -> None:
    run(ctx, command="mkdir gone && cd gone")
    os.rmdir(ctx.cwd / "gone")
    answer = run(ctx, command="pwd")
    assert answer["output"] == str(ctx.cwd) and "no longer exists" in answer["cwd_fallback"]


def test_no_credential_reaches_a_child_unless_granted(tmp_path: Path) -> None:
    secret_env = {"ANTHROPIC_AUTH_TOKEN": "a" * 20, "OPENROUTER_API_KEY": "b" * 20, "MY_TOOL_TOKEN": "c" * 20,
                  "LANG": "C.UTF-8", "SSH_AUTH_SOCK": "/tmp/agent.sock"}
    ctx = _context(tmp_path, extra_env=secret_env, config_yaml="terminal:\n  env_passthrough: [MY_TOOL_TOKEN]\n")
    try:
        names = set(run(ctx, command="env | cut -d= -f1")["output"].split())
        assert {"LANG", "SSH_AUTH_SOCK", "MY_TOOL_TOKEN", "PATH"} <= names
        assert not {"ANTHROPIC_AUTH_TOKEN", "OPENROUTER_API_KEY"} & names
    finally:
        ctx.state.close()


def test_terminal_grants_exclude_profile_credentials(tmp_path: Path) -> None:
    managed = {"OPENAI_API_KEY", "anthropic_auth_token", "TELEGRAM_BOT_TOKEN", "PRIVATE_PROVIDER_3",
               "HERMES_MODEL_API_KEY", "AUXILIARY_TEST_API_KEY", "GATEWAY_RELAY_X_SECRET", "USER_SELECTED"}
    names = sorted(managed | {"MY_TOOL_TOKEN"})
    config = ("model:\n  key_env: PRIVATE_PROVIDER\nproviders:\n  local:\n    api_key: ${USER_SELECTED}\n"
              f"terminal:\n  env_passthrough: {json.dumps(names)}\n")
    ctx = _context(tmp_path, extra_env=dict.fromkeys(names, "fake"), config_yaml=config)
    try:
        seen = set(run(ctx, command="env | cut -d= -f1")["output"].split())
        assert "MY_TOOL_TOKEN" in seen
        assert not seen & managed
    finally:
        ctx.state.close()


def test_background_poll_log_wait_and_one_completion(ctx: ToolContext) -> None:
    started = run(ctx, command="for i in 1 2 3; do echo line$i; sleep 0.2; done", background=True, notify=True)
    assert list(started) == ["output", "session_id", "pid", "exit_code", "error", "notify_on_complete"]
    sid = started["session_id"]
    assert manage(ctx, action="poll", session_id=sid[5:11])["session_id"] == sid
    notice = next_completion(ctx.state, 10)
    assert notice is not None and notice.kind == "completion" and notice.session_id == sid
    assert notice.text.startswith(f"Background process {sid} completed normally (exit code 0).")
    assert completions(ctx.state) == []
    log = manage(ctx, action="log", session_id=sid, offset=1, limit=1)
    assert (log["output"], log["total_lines"], log["showing"]) == ("line2", 3, "1 lines")
    assert manage(ctx, action="wait", session_id=sid)["status"] == "exited"


def test_a_consumed_result_is_not_announced(ctx: ToolContext) -> None:
    sid = run(ctx, command="echo done", background=True, notify=True)["session_id"]
    assert manage(ctx, action="wait", session_id=sid, timeout=10)["output"] == "done\n"
    assert completions(ctx.state) == []


def test_kill_proves_the_tree_is_gone(ctx: ToolContext) -> None:
    sid = run(ctx, command="trap '' TERM; setsid sleep 300 & sleep 300", background=True)["session_id"]
    time.sleep(0.3)
    killed = manage(ctx, action="kill", session_id=sid)
    assert (killed["status"], killed["termination_source"]) == ("killed", "process.kill")
    assert manage(ctx, action="poll", session_id=sid)["exit_code"] == -15
    assert manage(ctx, action="kill", session_id=sid)["status"] == "already_exited"


def test_trailing_ampersand_and_over_cap_timeout_run_in_the_background(ctx: ToolContext) -> None:
    auto = run(ctx, command="sleep 0.1 &")
    assert "auto_backgrounded" in auto and "hint" not in auto
    promoted = run(ctx, command="sleep 0.1", timeout=601)
    assert promoted["notify_on_complete"] is True
    assert "601s exceeds the 600s cap" in promoted["promoted_from_foreground"]
    refused = run(ctx, command="sleep 1 & sleep 2")
    assert refused["status"] == "error" and "'&' backgrounding" in refused["error"]


def test_opted_in_a_command_still_running_at_its_timeout_goes_on_in_the_background(tmp_path: Path) -> None:
    """Harness item 53: with `terminal.background_on_timeout: true`, a foreground command still running when its
    timeout comes is handed to the background (not killed, as `main` and the default do): the result says so, shows
    what it printed so far and names the process, which ends on its own and is waited on like any other. Off (the
    default), the same command is cut at its timeout."""
    ctx = _context(tmp_path, config_yaml="terminal:\n  background_on_timeout: true\n")
    work = tmp_path / "work"
    try:
        moved = run(ctx, command="echo start; until [ -f go ]; do sleep 0.05; done; echo end", timeout=1)
        assert moved["status"] == "backgrounded_on_timeout" and moved["exit_code"] is None, moved
        assert moved["output"] == "start" and moved["notify_on_complete"] is True, moved
        assert "1s timeout" in moved["note"] and "WITHOUT being killed" in moved["note"], moved
        (work / "go").touch()
        waited = manage(ctx, action="wait", session_id=moved["session_id"], timeout=30)
        assert (waited["status"], waited["exit_code"]) == ("exited", 0), waited
        assert waited["output"].split() == ["start", "end"], waited
    finally:
        ctx.state.close()
    (work / "go").unlink()
    default = _context(tmp_path, config_yaml="terminal:\n  background_on_timeout: false\n")
    try:
        cut = run(default, command="echo start; until [ -f go ]; do sleep 0.05; done; echo end", timeout=1)
        assert cut["exit_code"] == 124 and "timed out after 1s" in cut["output"], cut
    finally:
        default.state.close()


def test_a_pty_process_takes_input(ctx: ToolContext) -> None:
    sid = run(ctx, command="read -r line; echo got:$line", background=True, pty=True)["session_id"]
    assert manage(ctx, action="submit", session_id=sid, data="hi") == {"status": "ok", "bytes_written": 3}
    assert manage(ctx, action="wait", session_id=sid, timeout=10)["output"].endswith("got:hi\r\n")
    plain = run(ctx, command="sleep 5", background=True)["session_id"]
    assert "started without stdin" in manage(ctx, action="write", session_id=plain, data="x")["error"]


def test_close_kills_all_but_persisting_processes_and_results_outlive_it(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    plain = run(ctx, command="sleep 300", background=True)
    kept = run(ctx, command="sleep 300", background=True, persist_on_release=True)
    checkpoint = json.loads((tmp_path / "home" / "processes.json").read_text())
    assert {row["session_id"] for row in checkpoint} == {plain["session_id"], kept["session_id"]}
    ctx.state.close()
    assert not pid_alive(ProcessId.read(plain["pid"]) or ProcessId(plain["pid"]))
    survivor = ProcessId.read(kept["pid"])
    assert survivor is not None and pid_alive(survivor)
    assert manage(ctx, action="kill", session_id=kept["session_id"])["status"] == "killed"   # still ours to end
    later = _context(tmp_path)          # the same conversation resumed by a new process
    answer = manage(later, action="poll", session_id=plain["session_id"])
    assert (answer["status"], answer["completion_reason"], answer["termination_source"]) == (
        "exited", "killed", "agent_close")
    later.state.close()


def test_auto_notify_after_two_quiet_checks(ctx: ToolContext) -> None:
    sid = run(ctx, command="sleep 30", background=True)["session_id"]
    manage(ctx, action="poll", session_id=sid)
    second = manage(ctx, action="poll", session_id=sid)
    assert second["notify_on_complete"] is True and "Do NOT call process_manage wait or poll" in second["note"]


def test_running_process_manager_masks_new_skill_grants(ctx: ToolContext) -> None:
    from hermes.tools.exec.environment import grant

    def event() -> dict:
        started = run(ctx, command='echo "${DEMO_SECRET-unset}"', background=True)
        return manage(ctx, action="wait", session_id=started["session_id"], timeout=10)

    assert event()["output"] == "unset\n"
    grant(ctx.state, {"DEMO_SECRET": "synthetic-private"})
    assert event()["output"] == "«redacted-secret»\n"
    assert "synthetic-private" not in repr(ctx.state)


def test_one_wait_on_a_slow_job_returns_its_end_and_exit_code(ctx: ToolContext) -> None:
    """Waiting on a job by id instead of polling in a loop (harness 54): a single `wait` on a job still running
    blocks until it ends and answers its status and exit code (main's process(action="wait"),
    tools/process_registry wait)."""
    sid = run(ctx, command="sleep 0.5; exit 3", background=True)["session_id"]
    assert manage(ctx, action="poll", session_id=sid)["status"] == "running"
    ended = manage(ctx, action="wait", session_id=sid, timeout=30)
    assert (ended["status"], ended["exit_code"]) == ("exited", 3)


def test_finished_processes_leave_memory_past_mains_cap_and_stay_readable(ctx: ToolContext) -> None:
    """Harness item 55: a long conversation kept every finished process (and its 200 000-character tail) in memory.
    As `main` (`MAX_PROCESSES` 64, `_prune_if_needed`), the oldest finished one is forgotten when 64 are held; a
    forgotten one whose saved result is still kept (the 64 newest, `RESULT_KEEP_N`) is still answered by id, and a
    running one is never forgotten."""
    from hermes.tools.exec.environment import existing_processes

    keeper = run(ctx, command="sleep 30", background=True)["session_id"]
    started = []
    for n in range(70):
        started.append(sid := run(ctx, command=f"echo done-{n}", background=True)["session_id"])
        assert manage(ctx, action="wait", session_id=sid, timeout=10)["exit_code"] == 0
    procs = existing_processes(ctx.state)
    assert procs is not None
    held = {p.id for p in procs.all()}
    assert len(held) == 64 and keeper in held
    gone = [n for n, sid in enumerate(started) if sid not in held]
    assert gone == list(range(len(gone))) and len(gone) == 7, gone   # the oldest finished ones, in order
    assert manage(ctx, action="poll", session_id=keeper)["status"] == "running"
    newest_gone = gone[-1]
    assert f"done-{newest_gone}" in json.dumps(manage(ctx, action="log", session_id=started[newest_gone]))


@pytest.mark.parametrize("yielding", [False, True])
def test_sudo_gets_the_configured_password_on_stdin_and_it_never_shows(tmp_path: Path, yielding: bool) -> None:
    """main's `sudo -S -p ''` rewrite with SUDO_PASSWORD (terminal_backends/sudo.py): one password line per sudo
    ahead of the command's stdin, on either way a foreground command runs here (to its end, or yieldable to the
    background); the password is masked wherever the command prints it."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    sudo = bin_dir / "sudo"
    sudo.write_text('#!/bin/sh\n[ "$1" = -S ] || { echo "sudo: a terminal is required" >&2; exit 1; }\n'
                    'shift 3; IFS= read -r pw; [ "$pw" = "s3cret-pass" ] || { echo "sudo: wrong" >&2; exit 1; }\n'
                    'exec "$@"\n')
    sudo.chmod(0o755)
    ctx = _context(tmp_path, extra_env={"PATH": f"{bin_dir}:{os.environ['PATH']}", "SUDO_PASSWORD": "s3cret-pass"},
                   config_yaml="terminal:\n  background_on_timeout: true\n" if yielding else "")
    try:
        assert run(ctx, command="sudo echo one && sudo echo two; cat; echo end")["output"] == "one\ntwo\nend"
        shown = run(ctx, command="printf '%s\\n' s3cret-pass")["output"]
        assert "s3cret-pass" not in shown
    finally:
        ctx.state.close()


_ASKING_SUDO = """#!/bin/sh
here=$(dirname "$0")
if [ "$1" = -n ]; then [ -e "$here/nopasswd" ] && exit 0; echo "sudo: a password is required" >&2; exit 1; fi
if [ "$1" != -S ]; then
  [ -e "$here/nopasswd" ] && exec "$@"
  echo "sudo: a terminal is required to read the password" >&2; exit 1
fi
shift 3; IFS= read -r pw; echo "$pw" >> "$here/auth.log"
[ "$pw" = right ] || { printf 'Sorry, try again.\\nsudo: 1 incorrect password attempt\\n' >&2; exit 1; }
exec "$@"
"""


def test_sudo_asks_the_person_once_per_conversation_and_forgets_a_rejected_password(tmp_path: Path) -> None:
    """main's interactive sudo (terminal_backends/sudo.py): with no SUDO_PASSWORD, a person at the keyboard is asked
    once (not when sudo needs no password there, ab6c629ccc), the answer is kept for the conversation (de03a332f7)
    and used once per command (5801b270e2); a password sudo rejects is forgotten and asked again next time."""
    from hermes.tools.questions.types import Secret, SecretReply

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "sudo").write_text(_ASKING_SUDO)
    (bin_dir / "sudo").chmod(0o755)
    asked: list[Secret] = []
    answers = iter(["right", "typo", "right"])

    def ask(question: object) -> SecretReply:
        assert isinstance(question, Secret)
        asked.append(question)
        return SecretReply(next(answers))

    ctx = _context(tmp_path, extra_env={"PATH": f"{bin_dir}:{os.environ['PATH']}"}, ask=ask)
    try:
        assert run(ctx, command="sudo echo one")["output"] == "one"
        assert run(ctx, command="sudo echo two")["output"] == "two"
        assert len(asked) == 1 and "sudo echo one" in asked[0].description
        ctx.state.extra.pop("exec.sudo")                # a new conversation: asked again, and the typo is caught
        rejected = run(ctx, command="sudo echo three")
        assert rejected["exit_code"] == 1 and "cached password cleared" in rejected["output"], rejected
        assert rejected["sudo_auth_failed"] is True and rejected["sudo_cache_cleared"] is True
        assert "typo" not in json.dumps(rejected)
        assert run(ctx, command="sudo echo four")["output"] == "four" and len(asked) == 3
        assert (bin_dir / "auth.log").read_text().split() == ["right", "right", "typo", "right"]
        (bin_dir / "nopasswd").touch()
        ctx.state.extra.pop("exec.sudo")
        assert run(ctx, command="sudo echo five")["output"] == "five" and len(asked) == 3
    finally:
        ctx.state.close()


@pytest.mark.parametrize("started_before", [False, True])
def test_a_typed_sudo_password_is_masked_in_background_output_too(tmp_path: Path, started_before: bool) -> None:
    """The password a person typed is masked wherever the conversation's commands print it: a background job's
    output as well as a foreground result (main redacts it in every terminal output, 84c79670f8), whether the jobs
    were already running when it was typed or not."""
    from hermes.tools.questions.types import SecretReply

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "sudo").write_text(
        '#!/bin/sh\n[ "$1" = -n ] && exit 1\nshift 3; IFS= read -r pw; [ "$pw" = Kq7-typed ] || exit 1\nexec "$@"\n')
    (bin_dir / "sudo").chmod(0o755)
    ctx = _context(tmp_path, extra_env={"PATH": f"{bin_dir}:{os.environ['PATH']}"},
                   ask=lambda question: SecretReply("Kq7-typed"))
    try:
        if started_before:
            first = run(ctx, command="true", background=True)["session_id"]
            assert manage(ctx, action="wait", session_id=first, timeout=10)["status"] == "exited"
        assert run(ctx, command="sudo echo ok")["output"] == "ok"
        sid = run(ctx, command="echo Kq7-typed", background=True)["session_id"]
        waited = manage(ctx, action="wait", session_id=sid, timeout=10)
        assert waited["status"] == "exited" and "Kq7-typed" not in json.dumps(waited), waited
        assert "Kq7-typed" not in json.dumps(manage(ctx, action="log", session_id=sid))
    finally:
        ctx.state.close()


def test_a_skill_grant_keeps_a_typed_sudo_password_masked_in_background_output(tmp_path: Path) -> None:
    """A skill's settings granted while jobs run join the masks; the masks before it (a typed password) stay."""
    from hermes.tools.exec.environment import grant
    from hermes.tools.questions.types import SecretReply

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "sudo").write_text(
        '#!/bin/sh\n[ "$1" = -n ] && exit 1\nshift 3; IFS= read -r pw; [ "$pw" = Kq7-typed ] || exit 1\nexec "$@"\n')
    (bin_dir / "sudo").chmod(0o755)
    ctx = _context(tmp_path, extra_env={"PATH": f"{bin_dir}:{os.environ['PATH']}"},
                   ask=lambda question: SecretReply("Kq7-typed"))
    try:
        first = run(ctx, command="true", background=True)["session_id"]
        assert manage(ctx, action="wait", session_id=first, timeout=10)["status"] == "exited"
        assert run(ctx, command="sudo echo ok")["output"] == "ok"
        grant(ctx.state, {"SKILL_TOKEN": "tok-skill-7731"})
        sid = run(ctx, command="echo Kq7-typed tok-skill-7731", background=True)["session_id"]
        log = json.dumps(manage(ctx, action="wait", session_id=sid, timeout=10))
        assert "Kq7-typed" not in log and "tok-skill-7731" not in log, log
    finally:
        ctx.state.close()


def test_an_environment_idle_past_terminal_lifetime_seconds_is_closed_by_its_own_timer(tmp_path: Path) -> None:
    """The reaper runs by itself (main's cleanup thread): with `terminal.lifetime_seconds: 0` the conversation's
    environment is closed a second after its last command, and the next command gets a new one."""
    from hermes.tools.exec import environment

    ctx = _context(tmp_path, config_yaml="terminal:\n  lifetime_seconds: 0\n")
    try:
        assert run(ctx, command="export X=1; echo one")["output"] == "one"
        env = environment.active(ctx.state)
        assert env is not None and env.idle is not None
        env.idle.join(timeout=30)   # the timer's own thread: it has run the reaper once it ends
        assert environment.active(ctx.state) is None
        assert run(ctx, command="echo X=$X")["output"] == "X="
    finally:
        ctx.state.close()


def test_the_reaper_keeps_watching_after_a_job_outlived_its_first_look(ctx: ToolContext) -> None:
    """A job still running when the timer fires puts the next look 60 s later (main's pass); that look finds the
    environment idle for only 60 s, and must arm the look that closes it once the lifetime has passed."""
    from hermes.tools.exec import environment

    gate = ctx.cwd / "gate"
    os.mkfifo(gate)
    try:
        job = run(ctx, command=f"read -r _ < {gate}", background=True)["session_id"]
        env = environment.active(ctx.state)
        assert env is not None
        start = time.monotonic()
        assert not environment.reap(ctx.state, start + 301)   # the job runs: looked at again in 60 s
        with gate.open("w") as writer:
            writer.write("go\n")
        assert manage(ctx, action="wait", session_id=job, timeout=10)["status"] == "exited"
        armed = env.idle
        assert not environment.reap(ctx.state, start + 361)   # idle 60 s of 300: not yet
        assert env.idle is not armed and env.idle is not None and env.idle.is_alive()
        assert environment.reap(ctx.state, start + 301 + 301)
        assert environment.active(ctx.state) is None
    finally:
        ctx.state.close()


def test_the_idle_reaper_never_takes_an_environment_a_call_holds_or_a_running_job_needs(ctx: ToolContext) -> None:
    """main's reaper skips a key with a call in flight (lifecycle `_call_in_flight`) and refreshes one whose
    background processes still run (`has_running_in_env`); the idle time counts from the end of the last call."""
    from hermes.tools.exec import environment
    from hermes.tools.exec.policy import policy

    gate = ctx.cwd / "gate"
    os.mkfifo(gate)
    try:
        job = run(ctx, command=f"read -r _ < {gate}; echo released", background=True)["session_id"]
        env = environment.active(ctx.state)
        assert env is not None
        assert not environment.reap(ctx.state, time.monotonic() + 301)   # its job still runs
        assert environment.active(ctx.state) is env
        with gate.open("w") as writer:
            writer.write("go\n")
        assert manage(ctx, action="wait", session_id=job, timeout=10)["status"] == "exited"
        with environment.held(ctx, policy(ctx.config, ctx.environ)) as same:
            assert same is env
            assert not environment.reap(ctx.state, time.monotonic() + 10_000)   # a call holds it
        assert not environment.reap(ctx.state, time.monotonic() + 299)   # idle < 300 s since that call ended
        assert environment.reap(ctx.state, time.monotonic() + 301)
        assert environment.active(ctx.state) is None
        assert run(ctx, command="echo again")["output"] == "again"
    finally:
        ctx.state.close()


@pytest.mark.parametrize(("fields", "tip"), [
    ({"oneshot": True}, "This session cannot prompt for a sudo password. Add SUDO_PASSWORD to"),
    ({"platform": "telegram"}, "To enable sudo over messaging, add SUDO_PASSWORD to"),
    ({"delegated_for": "cli"}, "This session cannot prompt for a sudo password."),
])
def test_where_nobody_can_type_a_password_sudo_is_never_asked_and_the_tip_names_sudo_password(
        tmp_path: Path, fields: dict[str, object], tip: str) -> None:
    """main never prompts in `chat -q`, a delegated child (081cdd9911) or a messaging chat: sudo fails plainly and
    the result names SUDO_PASSWORD (`_handle_sudo_failure`)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "sudo").write_text(_ASKING_SUDO)
    (bin_dir / "sudo").chmod(0o755)

    def ask(question: object) -> object:
        raise AssertionError(f"asked {question!r}")

    platform = str(fields.pop("platform", "cli"))
    ctx = replace(_context(tmp_path, extra_env={"PATH": f"{bin_dir}:{os.environ['PATH']}"}, ask=ask, **fields),
                  platform=platform)
    try:
        failed = run(ctx, command="sudo echo x")
        assert failed["exit_code"] == 1 and tip in failed["output"], failed
    finally:
        ctx.state.close()
