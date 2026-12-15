"""`browser.real_profile`, differential: whether `browser.use_real_profile` can work on this machine, and why not, as
`main`'s `/api/status` reports it (`real_browser_profile`, `real_browser_profile_blocker`, from
hermes_cli/browser_connect.real_profile_blocker) for the Desktop's Settings row.

The same user's machine for both sides (a default browser named by `xdg-settings`, its binary on PATH, its profile
folder present or not); `main`'s function under b.sh, this build's method over a real `hermes.rpc --stdio`.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import environment, launcher, requires_main, venv

pytestmark = [requires_main, pytest.mark.platforms("linux")]
MAIN_PROBE = ("from hermes_cli.browser_connect import real_profile_blocker as b; import json; "
              "why = b(); print(json.dumps({'available': why is None, 'blocker': why}))")


def _machine(tmp: Path, default: str, *, launched: bool) -> dict[str, str]:
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    (bin_dir / "xdg-settings").write_text(f"#!/bin/sh\n[ \"$1 $2\" = 'get default-web-browser' ] && echo {default}\n")
    (bin_dir / "chromium").write_text("#!/bin/sh\nexit 0\n")
    for script in bin_dir.iterdir():
        script.chmod(0o755)
    if launched:
        (tmp / "config" / "chromium" / "Default").mkdir(parents=True)
    return {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp), "XDG_CONFIG_HOME": str(tmp / "config")}


def _main(tmp: Path, machine: dict[str, str]) -> dict[str, object]:
    home = tmp / "main-home"
    home.mkdir()
    argv = [str(launcher()), "/usr/bin/env", f"PATH={machine['PATH'].split(':')[0]}:{environment()['PATH']}",
            f"HOME={machine['HOME']}", f"XDG_CONFIG_HOME={machine['XDG_CONFIG_HOME']}",
            str(venv() / "bin" / "python"), "-c", MAIN_PROBE]
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"BENCH_HOME": str(home)}
    done = subprocess.run(argv, env=env, cwd=tmp, capture_output=True, text=True, timeout=120, check=True)
    return json.loads(done.stdout.strip().splitlines()[-1])


def _ours(tmp: Path, machine: dict[str, str]) -> dict[str, object]:
    home = tmp / "new-home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "XDG_"))} | machine | {
        "PATH": f"{machine['PATH']}:{os.environ['PATH']}", "HERMES_HOME": str(home), "TZ": "UTC"}
    server = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], env=env, cwd=tmp, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert server.stdin is not None and server.stdout is not None
    try:
        for n, (method, params) in enumerate((("hello", {"protocol": 1, "client": "test"}),
                                              ("browser.real_profile", {})), 1):
            server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params}) + "\n")
            server.stdin.flush()
            answer: dict = {}
            while answer.get("id") != n:
                line = server.stdout.readline()
                assert line, server.stderr.read() if server.stderr else "eof"
                answer = json.loads(line)
    finally:
        server.stdin.close()
        server.wait(30)
    assert "result" in answer, answer
    return answer["result"]


@pytest.mark.parametrize(("default", "launched", "blocker"), [
    ("chromium.desktop", True, None),
    ("chromium.desktop", False, "no_profile"),                 # installed and default, never launched
    ("firefox.desktop", True, "no_default_browser"),           # not a Chromium
])
def test_whether_the_real_profile_can_work_reads_as_mains_status(tmp_path: Path, default: str, launched: bool,
                                                                  blocker: str | None) -> None:
    machine = _machine(tmp_path, default, launched=launched)
    theirs, ours = _main(tmp_path, machine), _ours(tmp_path, machine)
    assert {"available": ours["available"], "blocker": ours.get("blocker")} == theirs, (theirs, ours)
    assert ours["blocker"] == blocker and ours["available"] is (blocker is None)
