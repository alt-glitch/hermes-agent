"""Shared metrics over RPC (`hermes.telemetry`): the Desktop's twin of `hermes setup`'s Shared Metrics
section, and the facts the Desktop and the terminal UI report about themselves.

The answer lives in the served profile's `config.yaml`, written through the one writer the terminal
uses, so the CLI and the app can never disagree. Each fact passes the collection gate in
`hermes.telemetry.record`: a profile that never opted in records nothing and gets no store. One
`Telemetry` per server process keeps the per-launch and per-day latches (`main`'s `shared_metrics.*`
handlers in `tui_gateway/methods_shared_metrics.py`).
"""

from datetime import date
from typing import TYPE_CHECKING, Final

from hermes.core.config.store import ConfigStore
from hermes.core.units import epoch_seconds, millis
from hermes.rpc import methods as m
from hermes.rpc import telemetry_types as tm
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers
from hermes.slash import registry
from hermes.telemetry import contract as c
from hermes.telemetry import desktop as d
from hermes.telemetry.consent import Consent, save
from hermes.telemetry.record import Telemetry

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services

# The renderer keeps a finished day for at most a week; anything older (or in the future) settles unrecorded.
DAY_WINDOW: Final = 8
DAILY_KEY: Final = "desktop_daily_reported"
FRAMES_KEY: Final = "desktop_long_frames_reported"
CONNECTIONS_KEY: Final = "desktop_connections_reported"
_SURFACES: Final = {"desktop": c.Surface.DESKTOP, "tui": c.Surface.TUI}


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.SHARED_METRICS_STATUS)(status)
    handlers.add(m.SHARED_METRICS_SET)(answer)
    handlers.add(m.SHARED_METRICS_SLASH_COMMAND)(slash_command)
    handlers.add(m.SHARED_METRICS_STARTUP_LATENCY)(startup_latency)
    handlers.add(m.SHARED_METRICS_UPDATE_RUN)(update_run)
    handlers.add(m.SHARED_METRICS_DESKTOP_FEATURE_USE)(feature_use)
    handlers.add(m.SHARED_METRICS_DESKTOP_FRICTION)(friction)
    handlers.add(m.SHARED_METRICS_DESKTOP_ONBOARDING)(onboarding)
    handlers.add(m.SHARED_METRICS_DESKTOP_DAILY)(daily)
    handlers.add(m.SHARED_METRICS_DESKTOP_LONG_FRAMES)(long_frames)
    handlers.add(m.SHARED_METRICS_DESKTOP_CONNECTIONS)(connections)


def telemetry(services: Services) -> Telemetry:
    if services.telemetry is None:
        services.telemetry = Telemetry(services.home.path, config_files.environ(services.home))
    return services.telemetry


def _wire(consent: Consent) -> tm.SharedMetricsConsent:
    return tm.SharedMetricsConsent(enabled=consent.enabled, send=consent.send, decided=consent.decided,
                                   reask=consent.reask)


def status(call: Call[Services], params: m.Empty) -> tm.SharedMetricsConsent:
    del params
    return _wire(telemetry(call.services).consent())


def answer(call: Call[Services], params: tm.SetSharedMetrics) -> tm.SharedMetricsConsent:
    services = call.services
    home = services.home.path
    try:
        stored = save(ConfigStore(home), home, params.enabled, params.enabled and params.send)
    except OSError as error:
        raise Fail("conflict", f"Could not save the shared-metrics answer: {error}") from None
    config_files.changed(services, "telemetry.shared_metrics.enabled", "telemetry.shared_metrics.send",
                         "telemetry.shared_metrics.offer_version")
    if params.first_run:
        # The Desktop has no setup-finished call: its first-run answer is the one made once, after onboarding.
        model = ConfigStore(home).user().get("model")
        provider = model.get("provider") if isinstance(model, dict) else None
        telemetry(services).setup_completed(c.SetupSurface.DESKTOP, provider if isinstance(provider, str) else None)
    return _wire(stored)


def slash_command(call: Call[Services], params: tm.SlashCommandUsed) -> m.Ok:
    found = registry().resolve(params.command.strip().split(" ", 1)[0]) if params.command.strip() else None
    command: str | c.SlashKind
    if found is not None:
        command = found.name
    elif params.origin == "skill":
        command = c.SlashKind.SKILL
    elif params.origin == "plugin":
        command = c.SlashKind.PLUGIN
    else:
        command = c.SlashKind.UNKNOWN
    surface = _SURFACES.get(call.connection.client, c.Surface.OTHER)
    telemetry(call.services).slash_command(command, surface)
    return m.Ok()


def startup_latency(call: Call[Services], params: tm.StartupMeasured) -> m.Ok:
    surface = c.StartupSurface.DESKTOP_ATTACH if params.surface == "desktop" else c.StartupSurface.TUI
    telemetry(call.services).startup(surface, millis(params.elapsed_ms), params.launch_id)
    return m.Ok()


def update_run(call: Call[Services], params: tm.UpdateRunReported) -> m.Ok:
    stage = c.UpdateStage(params.failed_stage) if params.failed_stage else c.UpdateStage.OTHER
    commit = None if params.from_commit_date is None else epoch_seconds(params.from_commit_date)
    telemetry(call.services).desktop_update(params.outcome, stage, millis(params.duration_ms), params.mode, commit)
    return m.Ok()


def feature_use(call: Call[Services], params: tm.FeatureUsed) -> m.Ok:
    telemetry(call.services).count_once_a_day(d.DesktopFeatureUse(params.area))
    return m.Ok()


def friction(call: Call[Services], params: tm.FrictionSeen) -> m.Ok:
    telemetry(call.services).desktop_friction(d.DesktopFriction.of(params.friction, params.detail))
    return m.Ok()


def onboarding(call: Call[Services], params: tm.OnboardingStepped) -> m.Ok:
    telemetry(call.services).desktop_onboarding(params.step, params.event)
    return m.Ok()


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text) if len(text) == 10 else None
    except ValueError:
        return None


def _settle(call: Call[Services], key: str, day: str, rows: list[tuple[c.Counter, int]]) -> tm.DayRecorded:
    parsed = _day(day)
    if parsed is None:
        return tm.DayRecorded(recorded=telemetry(call.services).enabled())
    return tm.DayRecorded(recorded=telemetry(call.services).count_day(key, parsed, rows, DAY_WINDOW))


def daily(call: Call[Services], params: tm.DesktopDay) -> tm.DayRecorded:
    """A row per mode used that day (with the bot count); a mode with neither time nor messages has none."""
    rows: dict[d.DesktopMode, tuple[c.Counter, int]] = {}
    for entry in params.modes:
        if entry.mode in rows or not (entry.active_ms > 0 or entry.messages_sent > 0):
            continue
        rows[entry.mode] = (d.DesktopModeUse(c.active_minutes_bucket(millis(entry.active_ms)),
                                             c.size_bucket(params.bot_count), c.size_bucket(entry.messages_sent),
                                             entry.mode), 1)
    return _settle(call, DAILY_KEY, params.day, list(rows.values()))


def long_frames(call: Call[Services], params: tm.LongFramesDay) -> tm.DayRecorded:
    """A row per bucket counted (its value the day's frame count), or one `none` row for a visible day
    without a long frame; nothing for a day the window was never visible."""
    visible = c.active_minutes_bucket(millis(params.visible_ms))
    totals: dict[d.FrameBucket, int] = {}
    for entry in params.frames:
        if entry.bucket is not d.FrameBucket.NONE and entry.count > 0:
            totals[entry.bucket] = totals.get(entry.bucket, 0) + entry.count
    if not totals and visible is not c.ActiveMinutes.ZERO:
        totals = {d.FrameBucket.NONE: 1}
    rows: list[tuple[c.Counter, int]] = [(d.DesktopLongFrames(bucket, visible), count)
                                         for bucket, count in sorted(totals.items())]
    return _settle(call, FRAMES_KEY, params.day, rows)


def _yes(flag: bool) -> d.YesNo:
    return d.YesNo.YES if flag else d.YesNo.NO


def connections(call: Call[Services], params: tm.ConnectionsDay) -> tm.DayRecorded:
    inv, used = params.inventory, set(params.used_kinds)
    inventory = d.DesktopConnections(
        access_headers=_yes(inv.access_headers > 0),
        cloud_source=d.mix(inv.cloud_synced, inv.cloud_manual, d.CloudSource, ("synced", "manual")),
        distinct_backends_bucket=c.size_bucket(inv.distinct_backends),
        launch_mode=inv.launch_mode, primary_kind=inv.primary_kind,
        remote_auth=d.mix(inv.token_auth, inv.oauth_auth, d.RemoteAuth, ("token", "oauth")),
        saved_cloud_bucket=c.size_bucket(inv.saved_cloud), saved_remote_bucket=c.size_bucket(inv.saved_remote),
        saved_ssh_bucket=c.size_bucket(inv.saved_ssh),
        # The local connection always exists and cannot be removed, so the total counts it.
        saved_total_bucket=c.size_bucket(1 + inv.saved_cloud + inv.saved_remote + inv.saved_ssh),
        used_cloud=_yes(d.ConnectionKind.CLOUD in used), used_count_bucket=c.size_bucket(params.used_count),
        used_local=_yes(d.ConnectionKind.LOCAL in used), used_remote=_yes(d.ConnectionKind.REMOTE in used),
        used_ssh=_yes(d.ConnectionKind.SSH in used))
    totals: dict[tuple[d.ConnectionKind, d.ConnectTrigger, d.ConnectOutcome], int] = {}
    for entry in params.switches:
        key = (entry.kind, entry.trigger, entry.outcome)
        totals[key] = totals.get(key, 0) + max(0, entry.count)
    rows: list[tuple[c.Counter, int]] = [(inventory, 1)]
    rows += [(d.DesktopConnectionSwitch(c.size_bucket(count), kind, outcome, trigger), 1)
             for (kind, trigger, outcome), count in sorted(totals.items()) if count]
    return _settle(call, CONNECTIONS_KEY, params.day, rows)


__all__ = ["register", "telemetry"]
