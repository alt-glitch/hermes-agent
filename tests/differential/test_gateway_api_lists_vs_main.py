"""The API server's read-only listings against `main`'s, request for request: `GET /v1/skills` (main
`api_server.py` `_handle_skills`: the skills `/skills list` shows, by category then name) and `GET
/v1/capabilities` (`_handle_capabilities`), which must equal `main`'s but for the features this server does not
have: each is false and its endpoint is left out, as `main` leaves out an endpoint whose feature is off.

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
    Step("capabilities", "GET", "/v1/capabilities"),
)
# Not built here (plans/gateway-v1.md): (feature, its endpoints). Idempotency records are kept as long as the
# ledger keeps rows (14 days; main's run store keeps them a day).
ABSENT = {"run_approval_response": ("run_approval",), "approval_events": (), "model_options": ("model_options",),
          "run_unknown_resolution": ("run_unknown_resolution",), "toolsets": ("toolsets",)}


def _fold(doc: dict) -> dict:
    """*doc* (main's) as this server must answer it."""
    features = dict(doc["features"])
    features |= {name: False for name in ABSENT if name in features}
    features["runs_idempotency"] = {**features["runs_idempotency"], "retention_seconds": 14 * 86400}
    gone = {endpoint for endpoints in ABSENT.values() for endpoint in endpoints}
    return {**doc, "features": features, "endpoints": {k: v for k, v in doc["endpoints"].items() if k not in gone}}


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
    expected = _fold(main.body) if name == "capabilities" else main.body
    assert (rewrite.status, rewrite.body) == (main.status, expected)
