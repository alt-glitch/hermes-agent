"""Shared metrics over the wire: the profile's consent (the desktop's settings switch and first-run strip,
`main`'s `shared_metrics.status` / `.set`) and the facts a client measures itself (a slash command it
handled, its launch-to-ready time). Consent is the same two keys every surface writes, plus the offer
version; an answer reconciles the send window at once, so turning sending off stops the next package."""

from typing import TYPE_CHECKING

from hermes.agent.census import provider_metric
from hermes.core import metrics as mx
from hermes.core.units import millis
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Handlers
from hermes.slash import normalize, registry, split
from hermes.store.metrics import consent_answered

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document
    from hermes.rpc.assembly import Services

_STARTUP: dict[str, mx.StartupSurface] = {"tui": "tui", "desktop": "desktop_attach", "desktop_attach": "desktop_attach"}


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.METRICS_STATUS)(status)
    handlers.add(m.METRICS_SET)(set_consent)
    handlers.add(m.METRICS_SLASH_COMMAND)(slash_command)
    handlers.add(m.METRICS_STARTUP)(startup_latency)


def _answer(consent: mx.Consent) -> m.MetricsConsent:
    return m.MetricsConsent(enabled=consent.enabled, send=consent.enabled and consent.send_requested,
                            decided=consent.decided, reask=consent.reask)


def status(call: Call[Services], params: m.Empty) -> m.MetricsConsent:
    return _answer(mx.Consent.parse(config_files.read(call.services.home).user))


def set_consent(call: Call[Services], params: m.SetMetricsConsent) -> m.MetricsConsent:
    enabled = params.enabled
    send = enabled and params.send

    def change(doc: Document) -> None:
        for path, value in mx.Consent.answer(enabled):
            doc.set(path, send if path[-1] == "send" else value)

    snapshot = config_files.write(call.services.home, change)
    consent_answered(call.services.home.path, send)
    if params.first_run:
        model = snapshot.user.get("model")
        provider = model.get("provider") if isinstance(model, dict) else None
        name = provider_metric(provider) if isinstance(provider, str) and provider.strip() else "none"
        call.services.metrics.record(mx.SetupCompleted(name, "desktop"))
    return _answer(mx.Consent.parse(snapshot.user))


def slash_command(call: Call[Services], params: m.SlashCommandTyped) -> m.Ok:
    word = normalize(split(params.command)[0])
    command = registry().resolve(word) if word else None
    surface: mx.Surface = "desktop" if call.connection.client == "desktop" else "tui"
    call.services.metrics.slash_command(command.name if command is not None else "unknown", surface)
    return m.Ok()


def startup_latency(call: Call[Services], params: m.ClientReady) -> m.Ok:
    call.services.metrics.client_ready(_STARTUP[params.surface], millis(params.elapsed_ms), params.launch_id)
    return m.Ok()
