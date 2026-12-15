"""The cron jobs API (`/api/jobs*`) against `main`'s API server, request for request.

`main` (`gateway/platforms/api_server.py` `_handle_*_job`, `api_server_cron_jobs.py`, over `cron/jobs.py`):
list (enabled only unless `include_disabled`), create (name, schedule and prompt checked first; the job's origin
is the API, `deliver` local unless given), get, patch (a whitelist of fields), delete, pause, resume and run
now; a job id that is not 12 hex characters is a 400, an unknown one a 404.

Each side runs its real gateway on its own home (the harness of `test_gateway_api_sessions_vs_main.py`).
Generated ids and instants are folded to placeholders. Skipped unless `HERMES_MAIN` names `main`'s checkout.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from test_gateway_api_sessions_vs_main import Step, _call, _free_port, _seed, start, stop
from tests.e2e import fake_provider

pytestmark = [requires_main, pytest.mark.platforms("posix")]


def _norm(value: Any, ids: dict[str, str]) -> Any:
    text = json.dumps(value, sort_keys=True)
    for found in re.findall(r"\b[0-9a-f]{12}\b", text):
        ids.setdefault(found, f"<job{len(ids)}>")
        text = text.replace(found, ids[found])
    text = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?([+-]\d\d:\d\d|Z)?", "<t>", text)
    return json.loads(text)


def _run(side: str, root: Path) -> tuple[list[tuple[str, int, Any]], dict[str, Any]]:
    root.mkdir(parents=True)
    server = fake_provider.serve([{"text": "ok"}] * 4, root / "requests.jsonl")
    port = _free_port()
    _seed(root / "home", server.server_address[1], port)
    proc = start(side, root / "home", root, port)
    seen: list[tuple[str, int, Any]] = []
    ids: dict[str, str] = {}
    raw: dict[str, Any] = {}

    def call(name: str, method: str, path: str, body: Any = None) -> Any:
        exchange = _call(port, Step(name, method, path, body), path)
        seen.append((name, exchange.status, _norm(exchange.body, ids)))
        raw[name] = exchange.body
        return exchange.body

    try:
        call("empty", "GET", "/api/jobs")
        call("no_name", "POST", "/api/jobs", {"schedule": "every 1h", "prompt": "x"})
        call("no_schedule", "POST", "/api/jobs", {"name": "n", "prompt": "x"})
        call("long_name", "POST", "/api/jobs", {"name": "n" * 201, "schedule": "every 1h", "prompt": "x"})
        call("bad_repeat", "POST", "/api/jobs", {"name": "n", "schedule": "every 1h", "prompt": "x", "repeat": 0})
        call("bad_schedule", "POST", "/api/jobs", {"name": "n", "schedule": "whenever", "prompt": "x"})
        call("long_prompt", "POST", "/api/jobs", {"name": "n", "schedule": "every 1h", "prompt": "p" * 5001})
        created = call("create", "POST", "/api/jobs", {"name": "digest", "schedule": "every 2h",
                                                       "prompt": "Summarise the news"})
        job_id = created.get("job", {}).get("id", "0123456789ab") if isinstance(created, dict) else "0123456789ab"
        call("create_full", "POST", "/api/jobs", {"name": "once", "schedule": "30m", "prompt": "ping",
                                                  "deliver": "origin", "repeat": 3, "skills": ["arxiv"]})
        call("list", "GET", "/api/jobs")
        call("get", "GET", f"/api/jobs/{job_id}")
        call("bad_id", "GET", "/api/jobs/nope")
        call("unknown", "GET", "/api/jobs/0123456789ab")
        call("patch", "PATCH", f"/api/jobs/{job_id}", {"name": "digest 2", "id": "zzz", "prompt": "Read it"})
        call("patch_nothing", "PATCH", f"/api/jobs/{job_id}", {"bogus": 1})
        call("patch_type", "PATCH", f"/api/jobs/{job_id}", {"name": 5})
        call("patch_schedule", "PATCH", f"/api/jobs/{job_id}", {"schedule": "every 3h"})
        call("patch_bad", "PATCH", f"/api/jobs/{job_id}", {"schedule": "whenever"})
        call("pause", "POST", f"/api/jobs/{job_id}/pause")
        call("list_paused", "GET", "/api/jobs")
        call("list_all", "GET", "/api/jobs?include_disabled=true")
        call("resume", "POST", f"/api/jobs/{job_id}/resume")
        call("run", "POST", f"/api/jobs/{job_id}/run", {"prompt": "just this once"})
        call("run_unknown", "POST", "/api/jobs/0123456789ab/run")
        call("delete", "DELETE", f"/api/jobs/{job_id}")
        call("delete_again", "DELETE", f"/api/jobs/{job_id}")
        call("after", "GET", "/api/jobs?include_disabled=1")
    finally:
        stop(proc)
        server.shutdown()
        server.server_close()
    return seen, raw


NAMES = ("empty", "no_name", "no_schedule", "long_name", "bad_repeat", "bad_schedule", "long_prompt", "create",
         "create_full", "list", "get", "bad_id", "unknown", "patch", "patch_nothing", "patch_type", "patch_schedule",
         "patch_bad", "pause", "list_paused", "list_all", "resume", "run", "run_unknown", "delete", "delete_again",
         "after")


@pytest.fixture(scope="module")
def sides(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    root = tmp_path_factory.mktemp("api-jobs")
    out = {}
    for side in ("main", "rewrite"):
        seen, raw = _run(side, root / side)
        out[side] = ({name: (status, body) for name, status, body in seen}, raw)
    return out


@pytest.mark.parametrize("name", NAMES)
def test_answer_matches_main(sides: dict[str, tuple[dict[str, Any], dict[str, Any]]], name: str) -> None:
    assert sides["rewrite"][0][name] == sides["main"][0][name]


@pytest.mark.parametrize("side", ["main", "rewrite"])
def test_run_now_is_due_now_and_keeps_the_slot(sides: dict[str, tuple[dict[str, Any], dict[str, Any]]],
                                               side: str) -> None:
    """Run now makes the job due at once and remembers the occurrence it displaced (the instants the
    comparison above folds)."""
    raw = sides[side][1]
    ran, resumed = raw["run"]["job"], raw["resume"]["job"]
    assert ran["next_run_at"] == ran["manual_run_at"]
    assert ran["manual_run_restore_at"] == resumed["next_run_at"]
