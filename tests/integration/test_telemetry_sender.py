"""Sending packages to a local stand-in for the telemetry service, over real HTTP: the ingest's
statuses, the consent windows, and the byte-identical resend. Nothing here reaches the real
endpoint: every home names the stand-in in its own `config.yaml`."""

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tests.integration.standin_http import Recorded, Reply, StandIn

from hermes.core.owner import Background
from hermes.telemetry import contract as c
from hermes.telemetry.record import Telemetry
from hermes.telemetry.sender import Sender, observe, post


class Clock:
    def __init__(self, at: datetime) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def advance(self, **delta: float) -> None:
        self.at += timedelta(**delta)


PATH = "/telemetry.nousresearch.com/v1/telemetry"


def config(server: StandIn, *, send: bool = True) -> str:
    return ("telemetry:\n  shared_metrics:\n    enabled: true\n"
            f"    send: {'true' if send else 'false'}\n    offer_version: 2\n"
            f"    endpoint: {server.url}{PATH}\n")


def setup(tmp_path: Path, server: StandIn, clock: Clock, *, send: bool = True) -> Telemetry:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(config(server, send=send))
    return Telemetry(home, {}, now=clock)


def set_send(telemetry: Telemetry, server: StandIn, send: bool) -> None:
    (telemetry.home / "config.yaml").write_text(config(server, send=send))


def sender(telemetry: Telemetry, server: StandIn, naps: list[float] | None = None) -> Sender:
    def consented() -> bool:
        return telemetry.policy().send

    return Sender(telemetry.store, f"{server.url}{PATH}", consented=consented, post=post,
                  sleep=(naps if naps is not None else []).append, jitter=lambda ceiling: ceiling)


def opt_in(telemetry: Telemetry, clock: Clock) -> None:
    """Sending is observed on now; the next whole UTC day is the first a package may carry."""
    observe(telemetry.store, telemetry.policy().send)
    clock.at = clock.at.replace(hour=0) + timedelta(days=1, hours=1)


def one_package(telemetry: Telemetry, clock: Clock) -> None:
    """Opt in, count one row on the next day, and package it the day after."""
    opt_in(telemetry, clock)
    telemetry.slash_command("help", c.Surface.CLI)
    clock.advance(days=1)
    observe(telemetry.store, telemetry.policy().send)
    telemetry.store.package_if_due()


def states(telemetry: Telemetry) -> list[tuple[str | None, int]]:
    with telemetry.store.connection() as conn:
        return [(r[0], r[1]) for r in conn.execute(
            "SELECT send_state, send_attempts FROM package_outbox ORDER BY created_at")]


def test_a_consented_package_is_sent_once_and_marked_sent(tmp_path: Path) -> None:
    with StandIn({f"POST {PATH}": Reply({"accepted": True}, 202)}) as server:
        clock = Clock(datetime(2026, 12, 1, 9, tzinfo=UTC))
        telemetry = setup(tmp_path, server, clock)
        one_package(telemetry, clock)
        done = sender(telemetry, server).run()
        again = sender(telemetry, server).run()
    assert (done.sent, again.sent) == (1, 0)
    (request,) = server.requests
    assert request.headers["content-type"] == "application/json"
    assert request.headers["user-agent"] == "hermes-agent-shared-metrics/1"
    body = request.json()
    assert body["schema_version"] == "hermes.shared_metrics.v4" and body["metrics"][0]["value"] == 1
    assert states(telemetry) == [("sent", 1)]


def test_data_from_before_the_opt_in_is_never_sent(tmp_path: Path) -> None:
    with StandIn({f"POST {PATH}": Reply({}, 202)}) as server:
        clock = Clock(datetime(2026, 12, 1, 9, tzinfo=UTC))
        telemetry = setup(tmp_path, server, clock, send=False)
        observe(telemetry.store, False)
        telemetry.slash_command("help", c.Surface.CLI)        # collected while sending was off
        clock.advance(hours=1)
        set_send(telemetry, server, True)
        observe(telemetry.store, True)                        # opted in mid-day
        clock.advance(days=1)
        observe(telemetry.store, True)
        telemetry.store.package_if_due()
        assert sender(telemetry, server).run().sent == 0      # the day began before the window opened
        telemetry.slash_command("help", c.Surface.CLI)
        clock.advance(days=1)
        observe(telemetry.store, True)
        telemetry.store.package_if_due()
        assert sender(telemetry, server).run().sent == 1      # a whole day inside the window
    assert len(server.requests) == 1


def test_turning_sending_off_closes_the_window_at_its_last_confirmed_moment(tmp_path: Path) -> None:
    with StandIn({f"POST {PATH}": Reply({}, 202)}) as server:
        clock = Clock(datetime(2026, 12, 1, 9, tzinfo=UTC))
        telemetry = setup(tmp_path, server, clock)
        observe(telemetry.store, True)
        telemetry.slash_command("help", c.Surface.CLI)
        clock.advance(hours=3)
        set_send(telemetry, server, False)
        observe(telemetry.store, False)                       # withdrawn the same day
        clock.advance(days=1)
        set_send(telemetry, server, True)
        observe(telemetry.store, True)
        telemetry.store.package_if_due()
        # Day one ran past the withdrawal: it is not inside any window and never goes.
        assert sender(telemetry, server).run().sent == 0
    with telemetry.store.connection() as conn:
        windows = conn.execute("SELECT opened_at, last_confirmed_at, closed_at FROM send_consent_windows").fetchall()
    assert [tuple(w) for w in windows] == [("2026-12-01T09:00:00Z",) * 3, ("2026-12-02T12:00:00Z",) * 2 + (None,)]
    assert server.requests == []


def test_a_withdrawal_mid_pass_stops_the_rest(tmp_path: Path) -> None:
    with StandIn() as server:
        clock = Clock(datetime(2026, 12, 1, 9, tzinfo=UTC))
        telemetry = setup(tmp_path, server, clock)
        opt_in(telemetry, clock)
        for _ in range(3):
            telemetry.slash_command("help", c.Surface.CLI)
            clock.advance(days=1)
            observe(telemetry.store, True)
            telemetry.store.package_now()

        def first_then_withdraw(request: Recorded) -> Reply:
            set_send(telemetry, server, False)
            return Reply({}, 202)

        server.routes[f"POST {PATH}"] = first_then_withdraw
        done = sender(telemetry, server).run()
    assert done.sent == 1 and len(server.requests) == 1
    assert [s for s, _ in states(telemetry)] == ["sent", None, None]


def test_refused_packages_are_never_retried_and_do_not_block_the_queue(tmp_path: Path) -> None:
    replies = iter([Reply({"error": "bad"}, 400), Reply({"error": "big"}, 413), Reply({}, 202)])
    with StandIn({f"POST {PATH}": lambda _r: next(replies)}) as server:
        clock = Clock(datetime(2026, 12, 1, 9, tzinfo=UTC))
        telemetry = setup(tmp_path, server, clock)
        opt_in(telemetry, clock)
        for _ in range(3):
            telemetry.slash_command("help", c.Surface.CLI)
            clock.advance(days=1)
            observe(telemetry.store, True)
            telemetry.store.package_now()
        done = sender(telemetry, server).run()
        clock.advance(days=2)
        again = sender(telemetry, server).run()
    assert (done.rejected, done.sent, again.sent, again.rejected) == (2, 1, 0, 0)
    assert [s for s, _ in states(telemetry)] == ["rejected", "rejected", "sent"]
    assert len(server.requests) == 3


def test_an_unusable_row_is_rejected_without_a_request_and_the_next_one_goes(tmp_path: Path) -> None:
    with StandIn({f"POST {PATH}": Reply({}, 202)}) as server:
        clock = Clock(datetime(2026, 12, 1, 9, tzinfo=UTC))
        telemetry = setup(tmp_path, server, clock)
        one_package(telemetry, clock)
        with telemetry.store.transaction() as conn:
            conn.execute("INSERT INTO package_outbox(package_id, period_start, period_end, payload_json, created_at,"
                         " exported_at) VALUES ('bad', '2026-12-02T00:00:00Z', '2026-12-03T00:00:00Z', '[1]',"
                         " '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')")
        done = sender(telemetry, server).run()
    assert (done.rejected, done.sent) == (1, 1) and len(server.requests) == 1


def test_rate_limits_wait_for_retry_after_and_server_errors_retry_with_backoff(tmp_path: Path) -> None:
    with StandIn({f"POST {PATH}": Reply({}, 429, {"Retry-After": "120"})}) as server:
        clock = Clock(datetime(2026, 12, 1, 9, tzinfo=UTC))
        telemetry = setup(tmp_path, server, clock)
        one_package(telemetry, clock)
        assert sender(telemetry, server).run().deferred == 1
        with telemetry.store.connection() as conn:
            (next_at,) = conn.execute("SELECT next_attempt_at FROM package_outbox").fetchone()
        assert next_at == "2026-12-03T01:02:00Z"
        assert sender(telemetry, server).run().deferred == 0       # not yet due: nothing is sent
        clock.advance(minutes=2)
        server.routes[f"POST {PATH}"] = Reply({}, 503)
        naps: list[float] = []
        assert sender(telemetry, server, naps).run().deferred == 1
        assert naps == [1.0, 5.0] and len(server.requests) == 4     # one 429, then three 503 attempts
        with telemetry.store.connection() as conn:
            (next_at, error) = conn.execute("SELECT next_attempt_at, last_error FROM package_outbox").fetchone()
        assert next_at == "2026-12-03T01:17:00Z" and error == "HTTP 503"


def test_a_large_package_is_gzipped_and_a_resend_is_byte_identical(tmp_path: Path) -> None:
    replies = iter([Reply({}, 500), Reply({}, 202)])
    with StandIn({f"POST {PATH}": lambda _r: next(replies)}) as server:
        clock = Clock(datetime(2026, 12, 1, 9, tzinfo=UTC))
        telemetry = setup(tmp_path, server, clock)
        opt_in(telemetry, clock)
        for index in range(80):
            telemetry.count(c.ModelTokens("none", c.CallRole.PRIMARY, f"vendor/model-{index}", "openrouter",
                                          c.TokenType.OUTPUT), amounts={0: index + 1})
        clock.advance(days=1)
        observe(telemetry.store, True)
        telemetry.store.package_if_due()
        assert sender(telemetry, server).run().sent == 1
    first, second = server.requests
    assert first.headers["content-encoding"] == "gzip" and first.body == second.body
    assert len(json.loads(gzip.decompress(first.body))["metrics"]) == 80


def test_a_glitched_clock_cannot_drag_the_consent_horizon_decades_ahead(tmp_path: Path) -> None:
    with StandIn() as server:
        clock = Clock(datetime(2026, 12, 1, 9, tzinfo=UTC))
        telemetry = setup(tmp_path, server, clock)
        observe(telemetry.store, True)
        clock.at = datetime(2099, 1, 1, tzinfo=UTC)
        observe(telemetry.store, True)
    with telemetry.store.connection() as conn:
        (confirmed,) = conn.execute("SELECT last_confirmed_at FROM send_consent_windows").fetchone()
    assert confirmed == "2026-12-31T09:00:00Z"


def test_ship_packages_and_sends_on_a_thread_its_owner_joins(tmp_path: Path) -> None:
    with StandIn({f"POST {PATH}": Reply({}, 202)}) as server:
        clock = Clock(datetime(2026, 12, 1, 9, tzinfo=UTC))
        telemetry = setup(tmp_path, server, clock)
        owner = Background("test")
        telemetry.ship(owner)                                  # opens the window, nothing to send yet
        clock.advance(days=1)
        telemetry.slash_command("help", c.Surface.CLI)
        clock.advance(days=1)
        job = telemetry.ship(owner)
        assert job is not None
        job.wait(None)
        owner.close()
    assert len(server.requests) == 1 and states(telemetry) == [("sent", 1)]
