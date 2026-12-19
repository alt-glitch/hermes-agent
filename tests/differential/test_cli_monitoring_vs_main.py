"""`hermes monitoring` and `hermes monitoring status` run by both executables on generated homes: the
`monitoring.*` settings (health export on or off, each switch and interval, the OTLP destination enabled, missing
or disabled) and a run with the user config ignored (refused: monitoring is not one of the commands `main` lets
run then). stdout, stderr and the exit code must be equal, and the home must be left as it was. The `OTel SDK:` line
describes each install's own packages (this tree's dev environment has the SDK, `main`'s does not): it is compared
as its shape, and checked against what this interpreter can import.
"""

import re
from importlib.util import find_spec

import pytest
from cli_pair import Ran, run, tree
from main_tree import requires_main

pytestmark = requires_main

HOMES = {
    "fresh": None,
    "enabled-defaults": "monitoring:\n  gateway_health_export:\n    enabled: true\n",
    "enabled-tuned": ("monitoring:\n  gateway_health_export:\n    enabled: true\n    metrics_enabled: false\n"
                      "    diagnostic_events_enabled: false\n    warning_error_events_enabled: true\n"
                      "    export_interval_seconds: 30\n    logs_export_interval_seconds: 2\n"
                      "  export:\n    otlp:\n      enabled: true\n      endpoint: https://otel.example:4318\n"),
    "otlp-no-endpoint": "monitoring:\n  export:\n    otlp:\n      enabled: true\n",
    "otlp-off-with-endpoint": "monitoring:\n  export:\n    otlp:\n      enabled: false\n      endpoint: http://x:4318\n",
    "yaml-words": "monitoring:\n  gateway_health_export:\n    enabled: yes\n    metrics_enabled: off\n",
    "section-null": "monitoring:\n",
}
_SDK = re.compile(r"OTel SDK:       (installed|not installed) ")


def _span_sdk_installed() -> bool:
    """`main`'s otlp_exporter.is_available: the SDK's tracer provider, span processor and resource and the OTLP/HTTP
    span exporter all import (an SDK without the exporter, as some environments have, is "not installed")."""
    try:
        return all(find_spec(name) is not None for name in (
            "opentelemetry.sdk.trace", "opentelemetry.sdk.trace.export", "opentelemetry.sdk.resources",
            "opentelemetry.exporter.otlp.proto.http.trace_exporter"))
    except ModuleNotFoundError:   # a parent package missing
        return False


def _sdk_masked(ran: Ran) -> Ran:
    return ran._replace(out=_SDK.sub("OTel SDK:       <INSTALL> ", ran.out))


FORMS = (["monitoring"], ["monitoring", "status"], ["--ignore-user-config", "monitoring", "status"])


@pytest.mark.parametrize("home", list(HOMES))
@pytest.mark.parametrize("argv", FORMS, ids=[" ".join(f) for f in FORMS])
def test_monitoring_matches_main(tmp_path, home: str, argv: list[str]) -> None:
    results = []
    for side in ("main", "new"):
        root = tmp_path / side
        (root / "h").mkdir(parents=True)
        if HOMES[home] is not None:
            (root / "h" / "config.yaml").write_text(HOMES[home])
        before = tree(root / "h")
        ran = run(side, argv, root)
        if side == "new":
            assert tree(root / "h") == before
            if ran.code == 0:
                installed = _span_sdk_installed()
                assert f"OTel SDK:       {'installed' if installed else 'not installed'} " in ran.out
        results.append(_sdk_masked(ran))
    assert results[1] == results[0]
