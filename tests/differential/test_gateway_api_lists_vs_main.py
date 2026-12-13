"""The API server's read-only listings against `main`'s, request for request: `GET /v1/skills` (main
`api_server.py` `_handle_skills`: the skills `/skills list` shows, by category then name).

Each side runs its real gateway on its own fresh home (the harness of `test_gateway_api_sessions_vs_main.py`);
the bundled skills both ship are what is listed. Skipped unless `HERMES_MAIN` names `main`'s checkout.
"""

import os
import signal
import subprocess
import time
from pathlib import Path

import pytest
from main_tree import requires_main
from test_gateway_api_sessions_vs_main import Exchange, Step, _call, _command, _free_port, _seed

pytestmark = [requires_main, pytest.mark.platforms("posix")]

SEQUENCE = (
    Step("skills", "GET", "/v1/skills"),
    Step("skills_noauth", "GET", "/v1/skills", auth=False),
)


def _run(side: str, root: Path) -> dict[str, Exchange]:
    root.mkdir(parents=True)
    api_port = _free_port()
    _seed(root / "home", 9, api_port)       # no model is asked: port 9 answers nothing
    argv, env = _command(side, root / "home", root)
    with (root / "gateway.out").open("wb") as out:
        proc = subprocess.Popen(argv, env=env, cwd=root / "home", stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=True)
    try:
        deadline = time.monotonic() + 120
        while True:
            try:
                if _call(api_port, Step("health", "GET", "/health", auth=False), "/health").status == 200:
                    break
            except OSError:
                pass
            assert proc.poll() is None and time.monotonic() < deadline, f"{side}'s API never answered"
            time.sleep(0.2)
        return {step.name: _call(api_port, step, str(step.path)) for step in SEQUENCE}
    finally:
        os.killpg(proc.pid, signal.SIGINT)
        try:
            proc.wait(60)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(10)


@pytest.fixture(scope="module")
def sides(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, Exchange]]:
    root = tmp_path_factory.mktemp("api-lists")
    return {side: _run(side, root / side) for side in ("main", "rewrite")}


@pytest.mark.parametrize("name", [step.name for step in SEQUENCE])
def test_answer_matches_main(sides: dict[str, dict[str, Exchange]], name: str) -> None:
    main, rewrite = sides["main"][name], sides["rewrite"][name]
    assert (rewrite.status, rewrite.body) == (main.status, main.body)
