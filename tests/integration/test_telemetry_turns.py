"""A conversation's turns, model calls and tokens counted from a real `Session` against the scripted
provider over real HTTP, and nothing at all for a profile that never opted in."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jsonschema
from tests.e2e.fake_provider import serve

from hermes.agent import EndReason, Session, SessionOptions
from hermes.core.home import Home
from hermes.telemetry.record import Telemetry
from hermes.telemetry.store import Store

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "contracts/telemetry/hermes.shared_metrics.v4.schema.json").read_text())
ON = "telemetry:\n  shared_metrics:\n    enabled: true\n    send: false\n    offer_version: 2\n"


def run(tmp_path: Path, telemetry: str, steps: list[dict], options: SessionOptions | None = None, *,
        provider: str = "openrouter", model: str = "anthropic/claude-sonnet-4") -> Home:
    home_dir, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home_dir.mkdir(exist_ok=True)
    work.mkdir(exist_ok=True)
    server = serve(steps, log, "Fake title")
    try:
        (home_dir / "config.yaml").write_text(
            f"model:\n  provider: {provider}\n  default: {model}\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n" + telemetry)
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home_dir),
                   "TZ": "UTC", "OPENROUTER_API_KEY": "sk-or-test"}
        home = Home.at(home_dir)
        with Session.open(home, environ=environ, cwd=work, options=options or SessionOptions()) as session:
            for _ in steps[::2]:
                assert session.run_turn("go").reason is EndReason.ANSWER
    finally:
        server.shutdown()
        server.server_close()
    return home


def counted(home: Home) -> dict[tuple[str, str], int]:
    return {(metric, json.dumps(dims, sort_keys=True)): value
            for _day, metric, dims, value, _p in Store(home.path).counters()}


def test_a_turn_counts_its_task_its_model_call_and_its_tokens(tmp_path: Path) -> None:
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "printf hi"}}]}, {"text": "done"}]
    home = run(tmp_path, ON, steps)
    rows = counted(home)
    where = {"entrypoint": "interactive", "execution_surface": "cli", "platform": "none"}
    assert rows[("hermes.task_run.started", json.dumps(where, sort_keys=True))] == 1
    finished = {**where, "end_reason": "completed", "failure_class": "none", "outcome": "success",
                "termination": "none"}
    assert rows[("hermes.task_run.finished", json.dumps(finished, sort_keys=True))] == 1
    routes = {k: v for k, v in rows.items() if k[0] == "hermes.model_route.count"}
    assert sum(routes.values()) == 2
    for key in routes:
        dims = json.loads(key[1])
        assert (dims["provider"], dims["model"], dims["outcome"], dims["call_role"]) == \
            ("openrouter", "anthropic/claude-sonnet-4", "success", "primary")
    assert any(k[0] == "hermes.model_tokens.sum" for k in rows)
    assert rows[("hermes.client.active", "{}")] == 1
    session = next(json.loads(k[1]) for k in rows if k[0] == "hermes.session.count")
    assert (session["turn_count_bucket"], session["model_call_count_bucket"], session["tool_call_count_bucket"]) == \
        ("1", "2", "1")
    milestones = {json.loads(k[1])["milestone"] for k in rows if k[0] == "hermes.install.milestone"}
    assert milestones == {"first_task_started", "first_task_success", "first_tool_success"}
    # Everything counted is a package `main` would send.
    store = Store(home.path, now=lambda: datetime.now(UTC) + timedelta(days=1))
    store.package_now()
    for path in store.outbox.glob("*.json"):
        jsonschema.validate(json.loads(path.read_text()), SCHEMA)


def test_a_custom_endpoints_model_name_never_leaves_the_machine(tmp_path: Path) -> None:
    home = run(tmp_path, ON, [{"text": "ok"}], provider="custom", model="acme-internal-llm")
    dumped = json.dumps(Store(home.path).counters())
    assert "acme-internal-llm" not in dumped
    assert '"model": "custom"' in dumped and '"provider": "custom"' in dumped


def test_nothing_is_counted_or_created_without_an_opt_in(tmp_path: Path) -> None:
    home = run(tmp_path, "", [{"text": "ok"}])
    assert not (home.path / "telemetry").exists()
    assert Telemetry(home.path, {}).consent().decided is False
