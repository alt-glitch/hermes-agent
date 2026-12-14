"""A cron result is admitted into a Bot Chat exactly once per (job, execution, target), however often
the delivery is made: retried, made by two threads at once, or made again by a process started after
the first stopped. The profile's real rpc registry and agent, `tests/e2e/fake_provider.py` as the model.

The cron scheduler itself never sends one execution twice; this is the property that keeps a Bot
Chat safe when anything does (a retry, a second host), as `main`'s delivery receipts did. A deliberately
broken `delivery_id` (one that is not a pure function of its inputs) fails it: `_refs/tmp/gateway-bots/broken/`.
"""
import importlib.util
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from hermes.core.home import Home
from hermes.gateway.bots import admit, cron_message, delivery_id
from hermes.rpc.host import App, start

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_once", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Home]:
    server = fake_provider.serve([{"text": "Noted."}] * 10, tmp_path / "requests.jsonl")
    root = tmp_path / "home"
    root.mkdir()
    (root / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: fake-model\n"
        f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
    (root / ".env").write_text("OPENAI_API_KEY=sk-fake\n")
    yield Home.at(root)
    server.shutdown()
    server.server_close()


def _user_rows(app: App) -> list[tuple[str, str]]:
    return app.services.state.read(lambda conn: conn.execute(
        "SELECT m.content, m.display_kind FROM messages m JOIN sessions s ON s.id = m.session_id"
        " WHERE s.title = 'Bot Chat' AND m.role = 'user'").fetchall())


def _deliver(app: App, execution: str) -> bool:
    request = delivery_id("job0000aaaa", execution, "default")
    return admit(app, request, cron_message("nightly", f"run {execution}"), "/").duplicate


def test_a_delivery_made_again_by_a_retry_a_race_or_a_restart_is_admitted_once(home: Home) -> None:
    app = start(home)
    try:
        assert _deliver(app, "exec-1") is False
        assert _deliver(app, "exec-1") is True            # retried at once, while its turn may still run
        racers = [threading.Thread(target=_deliver, args=(app, "exec-2")) for _ in range(4)]
        for racer in racers:
            racer.start()
        for racer in racers:
            racer.join()
        app.services.live.join(30)
        assert _deliver(app, "exec-1") is True            # retried after its turn finished
    finally:
        app.close()
    again = start(home)                                   # the gateway restarted
    try:
        assert _deliver(again, "exec-1") is True
        assert _deliver(again, "exec-2") is True
        again.services.live.join(30)
        rows = _user_rows(again)
    finally:
        again.close()
    assert sorted(content.rsplit("\n", 1)[-1] for content, _kind in rows) == ["run exec-1", "run exec-2"]
    assert {kind for _content, kind in rows} == {"internal_notification"}
