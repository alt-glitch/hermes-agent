"""Run one `hermes -z` conversation against the scripted provider, through `main` and through this
tree, and return what each printed and the chat requests each sent, normalized for comparison
(paths, port, dates, durations). `main` runs through `b.sh` (`HERMES_MAIN_BSH`, default the one
beside `_refs`), this tree through its own `hermes` in the current interpreter's environment.
"""

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from tests.e2e import fake_provider

BSH = Path(os.environ.get("HERMES_MAIN_BSH", "/home/dev/workspaces/_refs/b.sh"))
MAIN_BIN = Path(os.environ.get(
    "HERMES_MAIN_BIN", "/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/"
    "7157f3a74a714911bda81c415b8b479c/venv/bin/hermes"))
_DATE = re.compile(r"Conversation started: .*")
_DURATION = re.compile(r'("(?:duration|elapsed|duration_ms|elapsed_ms|took)[a-z_]*": )[0-9.]+')


def available() -> bool:
    return BSH.exists() and MAIN_BIN.exists()


def run(side: str, root: Path, prompt: str, steps: list[dict] | dict[str, list[dict]], config: str = "",
        prepare: Callable[[Path], None] | None = None) -> tuple[str, list[dict]]:
    """*side* is "main" or "ours"; *prepare* fills the working directory first. *steps* as a mapping
    gives each conversation its own script (`routed_provider`: delegated children). `$PORT` in
    *config* is the scripted provider's port (a second endpoint on the same server)."""
    _code, out, bodies = invoke(side, root, prompt, steps, config, prepare)
    return out, bodies


def invoke(side: str, root: Path, prompt: str, steps: list[dict] | dict[str, list[dict]], config: str = "",
           prepare: Callable[[Path], None] | None = None, args: tuple[str, ...] = (),
           *, clock: Path | None = None, configured: Callable[[Path, int], None] | None = None,
           ) -> tuple[int, str, list[dict]]:
    """`run` with extra *args* after the prompt (`$HOME_DIR` and `$WORK` expand to the side's home and
    working directory), returning the exit code too. *configured* gets the home and the scripted provider's
    port once the home's config is written (a second profile that needs the same endpoint)."""
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    if prepare is not None:
        prepare(work)
    if isinstance(steps, dict):
        from tests.differential import routed_provider

        server = routed_provider.serve(steps, log, "Fake title", measured=True)
    else:
        server = fake_provider.serve(steps, log, "Fake title", measured=True)
    port = server.server_address[1]
    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{port}/v1\n"
                                          + config.replace("$PORT", str(port)))
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        if configured is not None:
            configured(home, port)
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC",
                   NO_COLOR="1", TERM="dumb", HERMES_NO_UPDATE_CHECK="1")
        argv = [str(BSH), str(MAIN_BIN)] if side == "main" else [str(Path(sys.executable).parent / "hermes")]
        if clock is not None:
            # b.sh establishes its own PYTHONPATH. Install the test clock after it,
            # for this CLI and any local gateway it starts, in either tree.
            exe = argv.pop()
            bootstrap = ("import os,sys; "
                         "os.environ['PYTHONPATH']=os.pathsep.join(filter(None, "
                         "[sys.argv[1],os.environ.get('PYTHONPATH')])); "
                         "os.execv(sys.argv[2],sys.argv[2:])")
            argv.extend([str(Path(exe).parent / "python"), "-c", bootstrap, str(clock), exe])
        extra = [a.replace("$HOME_DIR", str(home)).replace("$WORK", str(work)) for a in args]
        proc = subprocess.run([*argv, "-z", prompt, *extra], env=env, cwd=work, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=300)
    finally:
        server.shutdown()
        server.server_close()

    def clean(text: str) -> str:
        for raw, token in ((str(work), "$WORK"), (str(home), "$HERMES_HOME"), (f"127.0.0.1:{port}", "$PORT")):
            text = text.replace(raw, token)
        return _DURATION.sub(r"\g<1>0", _DATE.sub("Conversation started: $DATE", text))

    def tree(node: object) -> object:
        if isinstance(node, str):
            return clean(node)
        if isinstance(node, list):
            return [tree(item) for item in node]
        if isinstance(node, dict):
            return {key: tree(value) for key, value in node.items()}
        return node

    bodies = [json.loads(line)["body"] for line in log.read_text().split("\n") if line] if log.exists() else []
    requests = []
    for body in bodies:
        if "messages" in body:
            request = tree(body)
            assert isinstance(request, dict)
            requests.append(request)
    return proc.returncode, clean(proc.stdout), requests
