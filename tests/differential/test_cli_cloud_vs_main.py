"""`hermes cloud` and `hermes cloud list`, differential: this install's Hermes Cloud agents through `main` and
through this build, on generated homes, with the Portal's `/api/agents` a local stand-in answering each case.
`transfer` and `undo` are not built here (plans/cli-v1.md)."""

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from test_model_auth_logins_vs_main import both, ok
from test_model_auth_vs_main import StandIn, jwt, prepare

pytestmark = requires_main
AGENTS = ("portal.nousresearch.com", "/api/agents")
SCOPE = "inference:invoke cloud_agents:manage"


def signed_in(**claims: Any) -> dict[str, Any]:
    now = time.time()
    token = jwt({"exp": int(now + 7200), "iat": int(now), "scope": SCOPE, "sub": "user-1", "org_id": "org-1",
                 "email": "ada@example.com", **claims})
    return {"home/auth.json": {"version": 1, "active_provider": "nous", "providers": {"nous": {
        "access_token": token, "refresh_token": "nous-rt-0", "client_id": "hermes-cli",
        "portal_base_url": "https://portal.nousresearch.com", "scope": SCOPE,
        "inference_base_url": "https://inference-api.nousresearch.com/v1", "token_type": "Bearer",
        "obtained_at": "2026-12-10T00:00:00+00:00",
        "expires_at": datetime.fromtimestamp(now + 7200, UTC).isoformat()}}}}


TWO = {"agents": [{"id": "ag_1", "name": "Ada's agent", "status": "RUNNING", "health": "OK"},
                  {"id": "ag_2", "status": "SLEEPING"}, {"name": "no id"}],
       "org": {"id": "org-1", "name": "Ada"}}
ANSWERS: dict[str, Any] = {
    "two agents": ok(TWO),
    "none": ok({"agents": []}),
    "a team to choose": ok({"error": "org_selection_required", "orgs": [{"id": "o1"}, {"id": "o2"}]}, 409),
    "no cloud scope": ok({"error": "insufficient_scope", "message": "This sign-in cannot manage Hermes Cloud."}, 403),
    "not allowed, no words": ok({"error": "rollout_capacity"}, 403),
    "a server error": ok({"error": "boom", "message": "internal"}, 500),
    "the sign-in expired": ok({"error": "invalid_token"}, 401),
}


@pytest.mark.parametrize("argv", [["cloud"], ["cloud", "list"]], ids=" ".join)
@pytest.mark.parametrize("answer", list(ANSWERS))
def test_cloud_list_as_main(tmp_path: Path, answer: str, argv: list[str]) -> None:
    prepare(tmp_path, signed_in())
    stand_in = StandIn()
    stand_in.routes[AGENTS] = ANSWERS[answer]
    both(tmp_path, argv, stand_in)


def test_signed_out(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    both(tmp_path, ["cloud", "list"], StandIn())


def test_the_portal_does_not_answer(tmp_path: Path) -> None:
    """No route: the stand-in answers 503 without an error code."""
    prepare(tmp_path, signed_in())
    both(tmp_path, ["cloud", "list"], StandIn())


def test_a_profile_lists_with_the_installs_sign_in(tmp_path: Path) -> None:
    """The sign-in is the install's (the default profile's): a profile without its own lists the same agents."""
    prepare(tmp_path, {**signed_in(), "home/profiles/work/config.yaml": "model:\n  provider: openrouter\n"})
    stand_in = StandIn()
    stand_in.routes[AGENTS] = ok(TWO)
    both(tmp_path, ["-p", "work", "cloud", "list"], stand_in)
