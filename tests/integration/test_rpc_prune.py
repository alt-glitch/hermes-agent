"""A prune receipt authorizes only the session list this operator reviewed."""

from contextlib import closing
from pathlib import Path

from tests.integration.test_gateway_profiles import root as root
from tests.integration.test_rpc_settings import Client

from hermes.store.sessions import open_state


def test_prune_rejects_unreviewed_selection(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(lambda conn: conn.execute("INSERT INTO sessions (id, source, started_at, ended_at)"
                                          " VALUES ('old-chat', 'cli', 1, 2)"))
    with closing(Client(tmp_path)) as client:
        refusal = client.call("session.prune", {"filters": {"source": "cli"}, "reviewed": "0" * 64})
        assert refusal["error"]["data"]["kind"] == "conflict"


def test_cli_prunes_through_live_profile(root) -> None:
    from tests.integration.test_gateway_profiles import hermes

    home, start = root
    with closing(open_state(home)) as db:
        db.write(lambda conn: conn.execute("INSERT INTO sessions (id, source, started_at, ended_at)"
                                          " VALUES ('synthetic-history', 'cleanup-test', 1, 2)"))
    process = start()
    # Even --force cannot fall back to a local delete when the live owner cannot answer.
    endpoint = home / "rpc" / "endpoint.json"
    saved = endpoint.read_bytes()
    try:
        endpoint.write_text("invalid")
        refused = hermes(home, "sessions", "prune", "--source", "cleanup-test", "--yes", "--force")
        assert refused.returncode == 1 and "gateway" in refused.stdout
        with closing(open_state(home)) as db:
            assert db.read(lambda c: c.execute("SELECT 1 FROM sessions WHERE id = 'synthetic-history'").fetchone())
    finally:
        endpoint.write_bytes(saved)
    result = hermes(home, "sessions", "prune", "--source", "cleanup-test", "--yes")
    assert (result.stdout, result.stderr, result.returncode) == ("Pruned 1 session(s).\n", "", 0)
    assert process.poll() is None
    with closing(open_state(home)) as db:
        assert db.read(lambda c: c.execute("SELECT 1 FROM sessions WHERE id = 'synthetic-history'").fetchone()) is None


def test_prune_checks_the_cross_process_lease_on_the_owner(tmp_path: Path) -> None:
    from hermes.rpc.live.busy import SessionLeases
    from hermes.rpc.types import SessionId
    from hermes.store import retention
    from hermes.store.session_dump import SessionMatch

    with closing(open_state(tmp_path)) as db:
        db.write(lambda conn: conn.execute("INSERT INTO sessions (id, source, started_at, ended_at)"
                                          " VALUES ('past-task', 'cli', 1, 2)"))
        plan = db.read(lambda conn: retention.preview(conn, SessionMatch(), retention.Prune()))
    params = {"filters": {}, "reviewed": plan.reviewed}
    with closing(Client(tmp_path)) as client:
        lease = SessionLeases(tmp_path).take(SessionId("past-task"))
        assert lease is not None
        try:
            assert client.ok("session.prune", params) == {"deleted": 0, "routing_deleted": 0, "skipped": 1}
        finally:
            lease.release()
        assert client.ok("session.prune", params) == {"deleted": 1, "routing_deleted": 0, "skipped": 0}
        assert client.call("session.prune", params)["error"]["data"]["kind"] == "conflict"


def test_a_held_database_requires_the_owners_consent(tmp_path: Path) -> None:
    from tests.integration.test_gateway_profiles import hermes

    with closing(open_state(tmp_path)) as db:
        db.write(lambda conn: conn.execute("INSERT INTO sessions (id, source, started_at, ended_at)"
                                          " VALUES ('synthetic-history', 'cleanup-test', 1, 2)"))
        refusal = hermes(tmp_path, "sessions", "prune", "--source", "cleanup-test", "--yes")
        assert refusal.returncode == 1 and "another process is using" in refusal.stdout
        assert db.read(lambda c: c.execute("SELECT count(*) FROM sessions").fetchone()[0]) == 1
        preview = hermes(tmp_path, "sessions", "prune", "--source", "cleanup-test", "--dry-run")
        assert "synthetic-history" in preview.stdout and preview.returncode == 0
        done = hermes(tmp_path, "sessions", "prune", "--source", "cleanup-test", "--yes", "--force")
        assert done.stdout == "Pruned 1 session(s).\n"
