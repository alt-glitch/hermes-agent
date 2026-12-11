"""One contract, every backend: the terminal tool, the process tool and the backend object judged by
the same properties wherever commands run (`tests/integration/backends/rigs.py` builds each place).

Properties: output streams and arrives complete; a timeout ends the whole tree and says `main`'s words;
an interrupt (the user's stop) ends it; the directory and exported variables carry between commands;
a background job starts, is polled, logged, waited on and killed; files go in and come out byte for
byte; `ConversationState.close()` leaves nothing behind (container, scratch directory, process); and
TS12, the security pin: no shell the agent starts sees a provider credential, from the session's
environment or the profile's `.env`, and no file in the scratch directory holds one.

`HERMES_CONFORMANCE_BREAK=<property>` swaps in a deliberately broken variant of the backends for one
property (see `backends/broken.py`); each property's tests must then fail. Evidence:
`_refs/tmp/tools4/backends/broken/`."""

import hashlib
import json
import os
import random
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.backends import broken, hosted, rigs
from tests.integration.backends.rigs import Rig, backend_of, processes, settle
from tests.integration.waiting import until

from hermes.tools.exec.backends import FileFetchError
from hermes.tools.exec.processes_tool import process_manage
from hermes.tools.exec.terminal import terminal
from hermes.tools.registry.types import ToolContext

pytestmark = pytest.mark.platforms("linux")

LOCAL, DOCKER, SSH, SINGULARITY = "local", "docker", "ssh", "singularity"
REAL = (LOCAL, DOCKER, SSH, SINGULARITY)        # run for real here
HOSTED = hosted.HOSTED                          # the rewrite's own backends over the SDK stand-ins


@pytest.fixture(scope="module")
def image() -> None:
    if not rigs.docker_ready():
        pytest.skip("docker or its daemon is not available")
    rigs.build_image()


@pytest.fixture(scope="module")
def sshd(image: None, tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, int, Path]]:
    with rigs.sshd(tmp_path_factory.mktemp("sshd")) as server:
        yield server


@pytest.fixture(scope="module")
def sandbox(image: None, tmp_path_factory: pytest.TempPathFactory) -> tuple[str, Path]:
    cli = rigs.apptainer()
    if cli is None:
        pytest.skip("no apptainer or singularity here (set HERMES_TEST_APPTAINER)")
    return cli, rigs.apptainer_sandbox(cli, tmp_path_factory.mktemp("apptainer"))


@pytest.fixture(params=(*REAL, *HOSTED))
def rig(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    broken.apply(monkeypatch)
    if request.param == LOCAL:
        yield rigs.local(tmp_path)
        return
    if request.param in HOSTED and os.environ.get("HERMES_CONFORMANCE_LIVE"):
        live = hosted.live(request.param, tmp_path)
        if not live.secrets:
            pytest.skip(f"no {request.param} credentials in the environment")
        yield live
        return
    request.getfixturevalue("image")
    if request.param in HOSTED:
        made, wire = hosted.rig(request.param, tmp_path, monkeypatch)
        yield made
        getattr(made, "teardown", lambda: None)()
        for box in wire.boxes:
            if box.alive:
                box.remove()
        return
    if request.param == DOCKER:
        made = rigs.docker(tmp_path)
    elif request.param == SINGULARITY:
        made = rigs.singularity(tmp_path, *request.getfixturevalue("sandbox"))
    else:
        made = rigs.ssh(tmp_path, request.getfixturevalue("sshd"))
    try:
        yield made
    finally:  # a failed test, or a broken variant's close, still leaves no container or instance running
        made.sweep(made)


@pytest.fixture
def ctx(rig: Rig) -> Iterator[ToolContext]:
    context = rig.context()
    yield context
    context.state.close()


def run(rig: Rig, ctx: ToolContext, **args: object) -> dict:
    out = json.loads(terminal(args, ctx))
    assert "exec.environment" in ctx.state.extra, out
    rig.current = backend_of(ctx)
    return out


def proc(ctx: ToolContext, action: str, sid: str, **args: object) -> dict:
    return json.loads(process_manage({"action": action, "session_id": sid, **args}, ctx))


def token() -> int:
    """A sleep length no other process on the machine is likely to use: the process's signature."""
    return random.randint(100_000, 999_999)


# --- output ---------------------------------------------------------------------------------------

def test_output_is_complete(rig: Rig, ctx: ToolContext) -> None:
    run(rig, ctx, command="true")
    done = backend_of(ctx).run("seq 1 200000; echo err >&2", cwd="/", timeout=60, stop=lambda: False)
    expected = "".join(f"{i}\n" for i in range(1, 200001)).encode()
    assert (done.returncode, done.output.replace(b"err\n", b"")) == (0, expected)
    assert b"err\n" in done.output
    shown = run(rig, ctx, command="printf 'x%.0s' $(seq 1 30000); echo; echo END; exit 7")
    assert (shown["exit_code"], shown["output"]) == (7, "x" * 30000 + "\nEND")


def test_background_output_streams_before_the_end(rig: Rig, ctx: ToolContext) -> None:
    sid = run(rig, ctx, command="for i in $(seq 1 12); do echo tick$i; sleep 0.5; done", background=True)["session_id"]

    def ticked() -> dict[str, object] | None:
        seen = proc(ctx, "poll", sid)
        return seen if "tick1\n" in str(seen["output_preview"]) else None

    early = until(ticked, 5.5, 0.2)
    assert early is not None and early["status"] == "running", early
    assert "tick12" not in str(early["output_preview"])
    done = proc(ctx, "wait", sid, timeout=30)
    assert (done["status"], done["output"]) == ("exited", "".join(f"tick{i}\n" for i in range(1, 13)))


# --- timeout and interrupt ------------------------------------------------------------------------

def test_a_timeout_ends_the_whole_tree_in_mains_words(rig: Rig, ctx: ToolContext) -> None:
    n = token()
    late = run(rig, ctx, command=f"sleep {n} | sleep {n + 1}", timeout=2)
    assert (late["exit_code"], late["output"], late["error"]) == (124, "[Command timed out after 2s]", None)
    assert settle(rig, f"sleep {n}") == 0 and settle(rig, f"sleep {n + 1}") == 0
    assert run(rig, ctx, command="echo next")["output"] == "next"


def test_an_interrupt_ends_the_command(rig: Rig, ctx: ToolContext) -> None:
    run(rig, ctx, command="true")
    n = token()
    timer = threading.Timer(2.0, ctx.cancel.set)
    timer.start()
    started = time.monotonic()
    try:
        stopped = run(rig, ctx, command=f"echo begun; sleep {n} | sleep {n + 1}", timeout=45)
    finally:
        timer.cancel()
    assert time.monotonic() - started < 30
    assert stopped["output"].endswith("[Command interrupted]"), stopped
    if rig.name in REAL:        # a hosted exec returns its output only when it ends (main loses it there too)
        assert stopped["output"].startswith("begun"), stopped
    assert settle(rig, f"sleep {n}") == 0 and settle(rig, f"sleep {n + 1}") == 0


# --- shell state ----------------------------------------------------------------------------------

def test_directory_and_exports_carry_between_commands(rig: Rig, ctx: ToolContext) -> None:
    where = run(rig, ctx, command="mktemp -d")["output"].strip()
    moved = run(rig, ctx, command=f"mkdir -p {where}/a\\ b && cd {where}/a\\ b && export K='v w' && J=unexported")
    assert moved["cwd"] == f"{where}/a b"
    after = run(rig, ctx, command='echo "$K|$J|$PWD"; exit 4')
    assert (after["output"], after["exit_code"]) == (f"v w||{where}/a b", 4)
    run(rig, ctx, command="unset K; cd /")
    assert run(rig, ctx, command='echo "[$K]$PWD"')["output"] == "[]/"


# --- background jobs ------------------------------------------------------------------------------

def test_background_job_start_poll_log_wait_kill(rig: Rig, ctx: ToolContext) -> None:
    run(rig, ctx, command="cd / && export FROM_FG=carried")
    sid = run(rig, ctx, command='echo "$FROM_FG $PWD"; sleep 1; echo two; exit 3', background=True)["session_id"]
    assert proc(ctx, "poll", sid)["status"] in ("running", "exited")
    done = proc(ctx, "wait", sid, timeout=30)
    assert (done["status"], done["exit_code"], done["output"]) == ("exited", 3, "carried /\ntwo\n")
    log = proc(ctx, "log", sid)
    assert (log["status"], log["output"], log["total_lines"]) == ("exited", "carried /\ntwo", 2)
    n = token()
    sleeper = run(rig, ctx, command=f"sleep {n} | sleep {n + 1}", background=True)["session_id"]
    until(lambda: processes(rig, f"sleep {n + 1}"), 10, 0.2)
    assert proc(ctx, "poll", sleeper)["status"] == "running"
    assert proc(ctx, "kill", sleeper)["status"] == "killed"
    assert settle(rig, f"sleep {n}") == 0 and settle(rig, f"sleep {n + 1}") == 0
    assert proc(ctx, "poll", sleeper)["status"] == "exited"


# --- files in and out -----------------------------------------------------------------------------

FILES = {"all-bytes.bin": bytes(range(256)) * 4, "dír ñ/ü 名前.txt": "héllo wörld\n名前\n".encode(),
         "empty": b"", "five-mb.bin": random.Random(7).randbytes(5 * 1024 * 1024)}


def test_files_go_in_and_come_out_byte_identical(rig: Rig, ctx: ToolContext) -> None:
    root = run(rig, ctx, command="mktemp -d")["output"].strip()
    backend = backend_of(ctx)
    for name, data in FILES.items():
        backend.put(data, f"{root}/{name}")
    for name, data in FILES.items():
        assert backend.fetch(f"{root}/{name}", 6 * 1024 * 1024) == data, name
        seen = run(rig, ctx, command=f"sha256sum < '{root}/{name}' | cut -d' ' -f1; stat -c %s '{root}/{name}'")
        assert seen["output"].split() == [hashlib.sha256(data).hexdigest(), str(len(data))], name
    run(rig, ctx, command=f"printf 'from the shell' > '{root}/made'")
    assert backend.fetch(f"{root}/made", 100) == b"from the shell"
    with pytest.raises(FileFetchError, match="could not read"):
        backend.fetch(f"{root}/missing", 100)
    with pytest.raises(FileFetchError, match="could not read"):
        backend.fetch(root, 100)
    with pytest.raises(FileFetchError, match="delivery limit"):
        backend.fetch(f"{root}/five-mb.bin", 1024 * 1024)


# --- cleanup --------------------------------------------------------------------------------------

def test_close_leaves_nothing_behind(rig: Rig) -> None:
    ctx = rig.context()
    n = token()
    try:
        run(rig, ctx, command="export LEFT=1; cd /")
        done = run(rig, ctx, command="echo short", background=True)["session_id"]
        proc(ctx, "wait", done, timeout=30)
        run(rig, ctx, command=f"sleep {n}", background=True)
        until(lambda: processes(rig, f"sleep {n}"), 10, 0.2)
        assert processes(rig, f"sleep {n}") >= 1
        backend = backend_of(ctx)
    finally:
        ctx.state.close()
    assert rig.gone(backend) == []
    if rig.name in (LOCAL, SSH):                # a removed container or instance has no processes to look at
        assert settle(rig, f"sleep {n}") == 0


# --- TS12: the security pin -----------------------------------------------------------------------

CREDENTIALS = ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GEMINI_API_KEY",
               "GITHUB_TOKEN", "HF_TOKEN", "SUDO_PASSWORD", "AWS_SECRET_ACCESS_KEY", "LC_SECRET_TOKEN")
DOTENV = ("DEEPSEEK_API_KEY", "XAI_API_KEY", "TELEGRAM_BOT_TOKEN", "OPENROUTER_API_KEY_2")


def _canary(name: str) -> str:
    return f"canary-{name.lower().replace('_', '-')}-c0f7"


def _leaks(text: str) -> list[str]:
    lines = text.splitlines()
    return [n for n in (*CREDENTIALS, *DOTENV) if _canary(n) in text or any(ln.startswith(f"{n}=") for ln in lines)]


def test_no_credential_reaches_a_shell_or_a_file(rig: Rig) -> None:
    ctx = rig.context(extra={n: _canary(n) for n in CREDENTIALS}, dotenv={n: _canary(n) for n in DOTENV})
    try:
        fg = run(rig, ctx, command="export KEEP=1; env; printenv")["output"]
        again = run(rig, ctx, command="echo $KEEP; env")["output"]
        sid = run(rig, ctx, command="env; sleep 0.3", background=True)["session_id"]
        waited = proc(ctx, "wait", sid, timeout=30)
        log = proc(ctx, "log", sid)["output"]
        from hermes.tools.exec.code.handler import execute_code

        code = execute_code({"code": "import os\nprint(dict(os.environ))"}, ctx)
        assert "PATH=" in fg and again.startswith("1") and "PATH=" in log and "PATH" in code, code[:300]
        for text in (fg, again, json.dumps(waited), log, code):
            assert _leaks(text) == [], text[:600]
        scratch = backend_of(ctx).scratch
        found = rig.outside(f"grep -rlF -e canary- {scratch} 2>/dev/null; true").split()
        assert found == []
        if rig.name == LOCAL:
            files = [p for p in rig.tmp.rglob("*") if p.is_file() and not p.is_symlink() and p.name != ".env"]
            assert [str(p) for p in files if _leaks(p.read_bytes().decode("utf-8", "replace"))] == []
    finally:
        ctx.state.close()
