"""`hermes monitoring [status]`: what gateway monitoring is set to export and where (`main`'s `cmd_monitoring`,
`hermes_cli/main_agent_cmds.py`). It reads `monitoring.*` from the effective config and whether the optional
OpenTelemetry SDK is importable; it starts nothing and sends nothing."""

from importlib.util import find_spec
from typing import TYPE_CHECKING

from hermes.cli.commands.config import effective
from hermes.core.config.views import MonitoringExportOtlpSection, MonitoringGatewayHealthExportSection

if TYPE_CHECKING:
    from hermes.cli.context import Context

# The modules the span exporter needs (`main`'s `_SPAN_SDK`): the SDK counts as installed when all import.
_SPAN_SDK = ("opentelemetry.sdk.trace", "opentelemetry.sdk.trace.export", "opentelemetry.sdk.resources",
             "opentelemetry.exporter.otlp.proto.http.trace_exporter", "opentelemetry.trace")


def otel_installed() -> bool:
    try:
        return all(find_spec(name) is not None for name in _SPAN_SDK)
    except (ImportError, ValueError):   # a parent package missing, or a broken partial install
        return False


def _on(value: bool) -> str:
    return "on" if value else "off"


def status(ctx: Context[object]) -> int:
    config = effective.config(ctx, "hermes monitoring status")
    health = config.view(MonitoringGatewayHealthExportSection)
    otlp = config.view(MonitoringExportOtlpSection)
    lines = ["Gateway monitoring",
             f"  Health export:  {'enabled' if health.enabled else 'disabled'} "
             "(monitoring.gateway_health_export.enabled)"]
    if health.enabled:
        lines += [f"    Metrics:            {_on(health.metrics_enabled)} (interval {health.export_interval_seconds}s)",
                  f"    Diagnostic events:  {_on(health.diagnostic_events_enabled)}",
                  f"    Warning/error logs: {_on(health.warning_error_events_enabled)} "
                  f"(interval {health.logs_export_interval_seconds}s)",
                  "    Content safety:     always on (rendered messages are never exported; not configurable)"]
    lines.append(f"  OTLP endpoint:  {otlp.endpoint}" if otlp.enabled and otlp.endpoint
                 else "  OTLP endpoint:  not configured (monitoring.export.otlp)")
    lines += [f"  OTel SDK:       {'installed' if otel_installed() else 'not installed'} "
              "(optional extra: hermes-agent[otlp])",
              "", "  Scope: gateway service health + redacted diagnostics only.",
              "  No prompts, messages, tool args/results, usage analytics, or traces."]
    print("\n".join(lines))
    return 0
