"""Shared metrics on a real home: the answer in `config.yaml`, the store `main` reads, the packages
and their schema, and the once-a-day / once-a-window latches under clocks that move.

Every package made here is validated against `main`'s own package schema
(`contracts/telemetry/hermes.shared_metrics.v4.schema.json`, copied from `main`), so a field or a
value `main` would not send fails the test."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jsonschema
import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.units import millis
from hermes.slash.registry import registry
from hermes.telemetry import contract as c
from hermes.telemetry import desktop
from hermes.telemetry.consent import Consent, Policy, save
from hermes.telemetry.record import Telemetry
from hermes.telemetry.store import Store

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "contracts/telemetry/hermes.shared_metrics.v4.schema.json").read_text())


class Clock:
    def __init__(self, at: datetime) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def advance(self, **delta: float) -> None:
        self.at += timedelta(**delta)


def home_with(tmp_path: Path, config: str) -> Path:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(config)
    return home


ON = "telemetry:\n  shared_metrics:\n    enabled: true\n    send: true\n    offer_version: 2\n"


def packages(home: Path) -> list[dict]:
    outbox = home / "telemetry" / "shared_metrics" / "outbox"
    return [json.loads(p.read_text()) for p in sorted(outbox.glob("*.json"))]


# -- the answer ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("section", "expected"), [
    ("", Consent(False, False, False, False)),
    ("    enabled: true\n    send: true\n    offer_version: 2\n", Consent(True, True, True, False)),
    ("    enabled: false\n    send: false\n    offer_version: 2\n", Consent(False, False, True, False)),
    # A "No thanks" from before the type-ahead fix may never have been seen: asked once more.
    ("    enabled: false\n    send: false\n", Consent(False, False, False, True)),
    # An opt-in never needed the version; a collect-only answer from before stays decided, sends nothing.
    ("    enabled: true\n    send: false\n", Consent(True, False, True, False)),
    ("    enabled: true\n", Consent(True, False, True, False)),
    # Sending without collection sends nothing.
    ("    send: true\n    offer_version: 2\n", Consent(False, False, True, False)),
])
def test_the_answer_is_read_from_the_file_alone(tmp_path: Path, section: str, expected: Consent) -> None:
    home = home_with(tmp_path, f"telemetry:\n  shared_metrics:\n{section}" if section else "model: x\n")
    assert Telemetry(home, {}).consent() == expected


def test_no_thanks_is_written_explicitly_and_stays_answered(tmp_path: Path) -> None:
    """`main` once saved "No thanks" through a writer that strips default values: both false
    vanished and every surface asked again."""
    home = home_with(tmp_path, "model:\n  default: x\n")
    stored = save(ConfigStore(home), home, False, True)
    assert stored == Consent(False, False, True, False)
    text = (home / "config.yaml").read_text()
    assert "enabled: false" in text and "send: false" in text and "offer_version: 2" in text
    assert "default: x" in text
    assert Telemetry(home, {}).consent().decided


def test_send_without_collection_and_plain_http_elsewhere_send_nothing(tmp_path: Path) -> None:
    send_only = Policy.of({"telemetry": {"shared_metrics": {"enabled": False, "send": True}}})
    assert (send_only.enabled, send_only.send) == (False, False)
    remote_http = Policy.of({"telemetry": {"shared_metrics": {"enabled": True, "send": True,
                                                               "endpoint": "http://example.com/v1"}}})
    assert (remote_http.enabled, remote_http.send) == (True, False)
    loopback = Policy.of({"telemetry": {"shared_metrics": {"enabled": True, "send": True,
                                                            "endpoint": "http://127.0.0.1:9/v1"}}})
    assert loopback.send and loopback.endpoint == "http://127.0.0.1:9/v1"
    assert Policy.of({}).endpoint == "https://telemetry.nousresearch.com/v1/telemetry"


def test_an_opted_out_profile_gets_no_store(tmp_path: Path) -> None:
    home = home_with(tmp_path, "model: x\n")
    telemetry = Telemetry(home, {})
    telemetry.count(c.ClientActive())
    telemetry.slash_command("help", c.Surface.CLI)
    assert not (home / "telemetry").exists()


# -- the store and its packages --------------------------------------------------------------------------


def test_a_day_of_counters_becomes_one_package_main_would_send(tmp_path: Path) -> None:
    home = home_with(tmp_path, ON)
    clock = Clock(datetime(2026, 12, 1, 10, tzinfo=UTC))
    telemetry = Telemetry(home, {}, now=clock)
    telemetry.slash_command("model", c.Surface.CLI)
    telemetry.slash_command("model", c.Surface.CLI)
    telemetry.slash_command(c.SlashKind.SKILL, c.Surface.DESKTOP)
    telemetry.setup_completed(c.SetupSurface.CLI, "openrouter")
    telemetry.count(c.ModelTokens("none", c.CallRole.PRIMARY, "anthropic/claude-x", "openrouter", c.TokenType.INPUT),
                    amounts={0: 1234})
    telemetry.desktop_friction(desktop.DesktopFriction.of(desktop.FrictionKind.RENDERER_CRASH,
                                                          desktop.FrictionDetail.OOM))
    clock.advance(days=1)
    assert telemetry.store.package_if_due()
    (package,) = packages(home)
    jsonschema.validate(package, SCHEMA)
    assert package["period_start"] == "2026-12-01T00:00:00Z" and package["period_end"] == "2026-12-02T00:00:00Z"
    rows = {(m["name"], json.dumps(m["dimensions"], sort_keys=True)): m["value"] for m in package["metrics"]}
    assert rows[("hermes.slash_command.count", '{"command": "model", "execution_surface": "cli"}')] == 2
    assert rows[("hermes.slash_command.count", '{"command": "skill", "execution_surface": "desktop"}')] == 1
    assert rows[("hermes.model_tokens.sum", json.dumps({"aux_task": "none", "call_role": "primary", "model":
                 "anthropic/claude-x", "provider": "openrouter", "token_type": "input"}, sort_keys=True))] == 1234
    assert rows[("hermes.install.milestone", '{"install_age_bucket": "unknown", "milestone": "setup_completed"}')] == 1
    # The day is packaged once; a second run the same day adds nothing.
    assert telemetry.store.package_if_due() == []
    assert len(packages(home)) == 1


def test_packaging_runs_once_a_utc_day_and_carries_only_the_new_delta(tmp_path: Path) -> None:
    home = home_with(tmp_path, ON)
    clock = Clock(datetime(2026, 12, 1, 23, tzinfo=UTC))
    telemetry = Telemetry(home, {}, now=clock)
    telemetry.slash_command("help", c.Surface.CLI)
    clock.advance(hours=2)   # 2026-12-02 01:00
    telemetry.store.package_if_due()
    telemetry.slash_command("help", c.Surface.CLI)
    telemetry.store.package_if_due()   # same day: gated
    assert len(packages(home)) == 1
    clock.advance(days=1)
    telemetry.store.package_if_due()
    found = packages(home)
    assert len(found) == 2 and all(p["metrics"][0]["value"] == 1 for p in found)
    assert {p["install_id"] for p in found} == {found[0]["install_id"]}


def test_main_can_open_the_store_and_its_layout_is_mains(tmp_path: Path) -> None:
    home = home_with(tmp_path, ON)
    Telemetry(home, {}).slash_command("help", c.Surface.CLI)
    root = home / "telemetry" / "shared_metrics"
    assert (root.stat().st_mode & 0o777, (root / "metrics.sqlite3").stat().st_mode & 0o777) == (0o700, 0o600)
    conn = sqlite3.connect(root / "metrics.sqlite3")
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert tables == {"telemetry_state", "counter_aggregates", "package_outbox", "send_consent_windows",
                      "consent_marks"}
    assert dict(conn.execute("SELECT key, value FROM telemetry_state WHERE key = 'schema_version'")) == \
        {"schema_version": "2"}
    columns = [r[1] for r in conn.execute("PRAGMA table_info(package_outbox)")]
    assert columns == ["package_id", "period_start", "period_end", "payload_json", "created_at", "exported_at",
                       "sent_at", "send_state", "send_attempts", "next_attempt_at", "last_error",
                       "sent_install_id", "claim_token"]


def test_a_store_from_a_newer_build_is_refused_not_rewritten(tmp_path: Path) -> None:
    home = home_with(tmp_path, ON)
    root = home / "telemetry" / "shared_metrics"
    root.mkdir(parents=True)
    with sqlite3.connect(root / "metrics.sqlite3") as conn:
        conn.execute("CREATE TABLE telemetry_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO telemetry_state VALUES ('schema_version', '3')")
    with pytest.raises(RuntimeError, match="schema 3"):
        Store(home)


def test_rows_this_build_does_not_send_stay_home(tmp_path: Path) -> None:
    """A row `main` recorded for a counter this build does not know waits for `main`; one in a
    shape no contract allows is never exported."""
    home = home_with(tmp_path, ON)
    clock = Clock(datetime(2026, 12, 1, 10, tzinfo=UTC))
    telemetry = Telemetry(home, {}, now=clock)
    telemetry.slash_command("help", c.Surface.CLI)
    with telemetry.store.transaction() as conn:
        for metric, dims in (("hermes.cron.run", {"outcome": "success"}),
                             ("hermes.slash_command.count", {"command": "help", "execution_surface": "cli",
                                                             "secret": "x"})):
            conn.execute("INSERT INTO counter_aggregates VALUES ('2026-12-01', ?, '0.0.0', 'linux', 'x86_64',"
                         " 'git', ?, 1, 0)", (metric, json.dumps(dims, sort_keys=True, separators=(",", ":"))))
    clock.advance(days=1)
    telemetry.store.package_if_due()
    (package,) = packages(home)
    jsonschema.validate(package, SCHEMA)
    assert [m["name"] for m in package["metrics"]] == ["hermes.slash_command.count"]
    left = {(metric, packaged) for _day, metric, _dims, _value, packaged in telemetry.store.counters()}
    assert ("hermes.cron.run", 0) in left


# -- latches ---------------------------------------------------------------------------------------------


def test_client_active_is_once_in_any_24_hours_and_a_future_stamp_does_not_silence_it(tmp_path: Path) -> None:
    home = home_with(tmp_path, ON)
    clock = Clock(datetime(2026, 12, 1, 10, tzinfo=UTC))
    telemetry = Telemetry(home, {}, now=clock)
    assert telemetry.active()
    clock.advance(hours=23)
    assert not telemetry.active()
    clock.advance(hours=1)
    assert telemetry.active()
    # The clock was wrong (a year ahead) and is corrected: the stale stamp is replaced, not obeyed.
    clock.advance(days=365)
    assert telemetry.active()
    clock.advance(days=-365)
    assert not telemetry.active()      # replaced by now, not counted
    clock.advance(hours=24)
    assert telemetry.active()


def test_once_a_day_never_counts_a_day_twice_whatever_the_clock_does(tmp_path: Path) -> None:
    home = home_with(tmp_path, ON)
    clock = Clock(datetime(2026, 12, 5, 12, tzinfo=UTC))
    telemetry = Telemetry(home, {}, now=clock)
    use = desktop.DesktopFeatureUse(desktop.FeatureArea.KANBAN)
    assert telemetry.count_once_a_day(use)
    clock.advance(days=-2)                 # a correction backwards: a new day
    assert telemetry.count_once_a_day(use)
    clock.advance(days=2)                  # and forwards again: the first day was already counted
    assert not telemetry.count_once_a_day(use)
    clock.advance(days=1)
    assert telemetry.count_once_a_day(use)
    days = sorted(day for day, metric, _d, _v, _p in telemetry.store.counters() if metric == use.METRIC.wire)
    assert days == ["2026-12-03", "2026-12-05", "2026-12-06"]


def test_a_finished_desktop_day_lands_in_its_own_period_once(tmp_path: Path) -> None:
    home = home_with(tmp_path, ON)
    clock = Clock(datetime(2026, 12, 5, 12, tzinfo=UTC))
    telemetry = Telemetry(home, {}, now=clock)
    day = datetime(2026, 12, 3, tzinfo=UTC).date()
    rows = [(desktop.DesktopLongFrames(desktop.FrameBucket.MS50_TO_100MS, c.ActiveMinutes.M30_TO_2H), 12)]
    assert telemetry.count_day("desktop_long_frames_reported", day, rows, 8)
    assert telemetry.count_day("desktop_long_frames_reported", day, rows, 8)     # a replay: settled, not counted
    assert telemetry.count_day("desktop_long_frames_reported", datetime(2026, 11, 1, tzinfo=UTC).date(), rows, 8)
    counted = [(d, v) for d, m, _dims, v, _p in telemetry.store.counters() if m == "hermes.desktop.long_frames.sum"]
    assert counted == [("2026-12-03", 12)]


def test_onboarding_latches_once_and_an_opt_out_forgets_them(tmp_path: Path) -> None:
    home = home_with(tmp_path, ON)
    telemetry = Telemetry(home, {})
    step, event = desktop.OnboardingStep.CONSENT, desktop.OnboardingEvent.COMPLETED
    assert telemetry.desktop_onboarding(step, event)
    assert not telemetry.desktop_onboarding(step, event)
    save(ConfigStore(home), home, False, False)
    save(ConfigStore(home), home, True, True)
    assert telemetry.desktop_onboarding(step, event)


def test_friction_is_capped_per_kind_detail_and_day(tmp_path: Path) -> None:
    home = home_with(tmp_path, ON)
    clock = Clock(datetime(2026, 12, 5, 12, tzinfo=UTC))
    telemetry = Telemetry(home, {}, now=clock)
    crash = desktop.DesktopFriction.of(desktop.FrictionKind.RENDERER_CRASH, desktop.FrictionDetail.CRASH)
    assert sum(telemetry.desktop_friction(crash) for _ in range(60)) == 50
    clock.advance(days=1)
    assert telemetry.desktop_friction(crash)
    # A detail that belongs to another kind reads `other`.
    odd = desktop.DesktopFriction.of(desktop.FrictionKind.BACKEND_DISCONNECT, desktop.FrictionDetail.OOM)
    assert odd.detail is desktop.FrictionDetail.OTHER


def test_startup_counts_once_per_client_launch(tmp_path: Path) -> None:
    home = home_with(tmp_path, ON)
    telemetry = Telemetry(home, {})
    assert telemetry.startup(c.StartupSurface.DESKTOP_ATTACH, millis(1800), "launch-1")
    assert not telemetry.startup(c.StartupSurface.DESKTOP_ATTACH, millis(900), "launch-1")   # a reconnect
    assert telemetry.startup(c.StartupSurface.DESKTOP_ATTACH, millis(900), "launch-2")
    rows = [(d["latency_bucket"], v) for _day, m, d, v, _p in telemetry.store.counters()
            if m == "hermes.startup.latency"]
    assert sorted(rows) == [("1s_to_2s", 1), ("500ms_to_1s", 1)]


def test_a_typed_slash_line_keeps_only_its_registry_name(tmp_path: Path) -> None:
    home = home_with(tmp_path, ON)
    telemetry = Telemetry(home, {})
    for line in ("/Model gpt-5 --global", "/reset", "/my-private-skill do things", "/"):
        telemetry.slash_typed(line, c.Surface.CLI, registry().resolve)
    commands = sorted(d["command"] for _day, m, d, _v, _p in telemetry.store.counters()
                      if m == "hermes.slash_command.count")
    assert commands == ["model", "new", "unknown"]


def test_every_registry_command_name_is_one_main_counts() -> None:
    """The names `hermes.slash_command.count` may carry are `main`'s registry names (91 at 770108ef16)."""
    mains = set(json.loads((ROOT / "contracts/telemetry/slash-command-names.json").read_text()))
    assert {command.name for command in registry().commands} <= mains
