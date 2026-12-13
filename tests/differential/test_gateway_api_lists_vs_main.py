"""The API server's read-only listings against `main`'s, request for request: `GET /v1/skills` (main
`api_server.py` `_handle_skills`: the skills `/skills list` shows, by category then name).

Each side runs its real gateway on its own fresh home (the harness of `test_gateway_api_sessions_vs_main.py`);
the bundled skills both ship are what is listed. Skipped unless `HERMES_MAIN` names `main`'s checkout.
"""

from pathlib import Path

import pytest
from main_tree import requires_main
from test_gateway_api_sessions_vs_main import Exchange, Step, _call, _free_port, _seed, start, stop

pytestmark = [requires_main, pytest.mark.platforms("posix")]

SEQUENCE = (
    Step("skills", "GET", "/v1/skills"),
    Step("skills_noauth", "GET", "/v1/skills", auth=False),
)


def _run(side: str, root: Path) -> dict[str, Exchange]:
    root.mkdir(parents=True)
    api_port = _free_port()
    _seed(root / "home", 9, api_port)       # no model is asked: port 9 answers nothing
    proc = start(side, root / "home", root, api_port)
    try:
        return {step.name: _call(api_port, step, str(step.path)) for step in SEQUENCE}
    finally:
        stop(proc)


@pytest.fixture(scope="module")
def sides(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, Exchange]]:
    root = tmp_path_factory.mktemp("api-lists")
    return {side: _run(side, root / side) for side in ("main", "rewrite")}


@pytest.mark.parametrize("name", [step.name for step in SEQUENCE])
def test_answer_matches_main(sides: dict[str, dict[str, Exchange]], name: str) -> None:
    main, rewrite = sides["main"][name], sides["rewrite"][name]
    assert (rewrite.status, rewrite.body) == (main.status, main.body)
