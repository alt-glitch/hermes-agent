"""Shared metrics' contract against `main`'s own: every row this build records, every value it may put
in a dimension, every platform it may name and every endpoint it may send to, as `main` decides them
(`hermes_cli/observability/shared_metrics_contract.py`, `shared_metrics_catalog.py`,
`shared_metrics_send_config.py`, read from `main` through `b.sh`).

- Each row kind carries exactly the dimensions `main`'s contract lists for its metric, a closed field
  allows only values `main` allows, an identifier field has `main`'s bound.
- A gateway platform is named only when `main` names it; any other source, whatever it is called (a
  user's plugin platform, this build's own internal sources), reads `plugin` or is not a gateway task
  (reviewer's blocker on 881576d75b: `Attribution.of('my-private-bot')` sent the name).
- A counter that drifted out of the contract, or one this build does not know, never leaves
  (`main` a1d8264f09, 0438ca2da5), and a row that does not conform is not recorded (`_validate_counter`).
- The endpoint rule and the send gate equal `main`'s `resolve_send_config` for the same config.yaml.
"""

import json
import sqlite3
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.differential import oneshot

from hermes.agent.metering import Attribution
from hermes.core import metrics as m
from hermes.store.metrics import Metrics, MetricsStore, store_path

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

MAIN_PYTHON = oneshot.MAIN_BIN.parent / "python"
RESOURCE = m.resource("1.0.0", "linux", "x86_64", "git")
DAY = datetime(2026, 3, 1, 9, tzinfo=UTC)

_DUMP = """
import json, sys
import hermes_cli.observability.shared_metrics_contract as c
from hermes_cli.observability.shared_metrics_catalog import bundled_platform_names, catalog_platform_names
from hermes_cli.observability.shared_metrics_send_config import resolve_send_config
fields = {}
for name, names in c._METRIC_FIELDS.items():
    ids = c._IDENTIFIER_FIELDS.get(name, {})
    values = c._COUNTER_DIMENSION_VALUES.get(name, {})
    row = {}
    for field in sorted(names):
        if field in ids:
            row[field] = {"identifier": ids[field]}
        else:
            v = values.get(field)
            row[field] = sorted(v.values() if callable(getattr(v, "values", None)) else v)
    fields[name] = row
configs = json.loads(sys.stdin.read())
sends = [[r.send, r.endpoint] for r in map(resolve_send_config, configs)]
print(json.dumps({"fields": fields, "core_platforms": sorted(c._CORE_GATEWAY_PLATFORMS),
                  "bundled_platforms": sorted(bundled_platform_names()),
                  "catalog_platforms": sorted(catalog_platform_names()), "sends": sends}))
"""

_HOSTS = ("localhost", "127.0.0.1", "[::1]", "telemetry.nousresearch.com", "10.0.0.7", "0.0.0.0", "evil.example",
          "127.0.0.1.nip.io", "LOCALHOST")
ENDPOINTS = [f"{scheme}://{host}{port}/v1/telemetry" for scheme in ("https", "http", "ftp", "HTTP")
             for host in _HOSTS for port in ("", ":8443")] + [
    "", "   ", "not a url", "//localhost/x", "http:///v1", "https://", "http://[::1", None, 42]
CONFIGS = [{"telemetry": {"shared_metrics": {"enabled": enabled, "send": send, "endpoint": endpoint}}}
           for endpoint in ENDPOINTS for enabled, send in ((True, True), (True, False), (False, True))] + [
    {}, {"telemetry": None}, {"telemetry": {"shared_metrics": {"enabled": "true", "send": True}}},
    {"telemetry": {"shared_metrics": {"enabled": True, "send": 1}}}]


@pytest.fixture(scope="module")
def main_contract(tmp_path_factory: pytest.TempPathFactory) -> dict:
    home = tmp_path_factory.mktemp("main-home")
    proc = subprocess.run(
        [str(oneshot.BSH), str(MAIN_PYTHON), "-c", _DUMP], input=json.dumps(CONFIGS), capture_output=True,
        text=True, timeout=300, env={"BENCH_HOME": str(home), "BENCH_CWD": str(home), "PATH": "/usr/bin:/bin"})
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _contract(kind: type) -> dict[str, object]:
    """This build's rule for each dimension of a row kind (its optional ones included)."""
    rules: dict[str, object] = dict(m._rules(kind))
    rules.update(kind.OPTIONAL)
    return rules


def test_every_row_kind_has_mains_dimensions_and_allows_only_mains_values(main_contract: dict) -> None:
    for name, kind in m.ROWS.items():
        theirs = main_contract["fields"][name]
        ours = _contract(kind)
        assert set(ours) == set(theirs), name
        for field, rule in ours.items():
            allowed = theirs[field]
            match rule:
                case frozenset():
                    assert isinstance(allowed, list) and rule <= set(allowed), (name, field, rule - set(allowed))
                case m.OneOf(values):
                    assert isinstance(allowed, list) and values <= set(allowed), (name, field, values - set(allowed))
                case m.Ident(max_length):
                    assert allowed == {"identifier": max_length}, (name, field)
                case m.Name():
                    # A vocabulary `main` builds from its own tables (tools, toolsets, commands, settings,
                    # locales, catalog): this build's producers take names from its own shipped tables.
                    assert isinstance(allowed, list) and allowed, (name, field)
                case _:
                    pytest.fail(f"{name}.{field} has no contract rule")


def test_gateway_platforms_are_only_the_ones_main_names(main_contract: dict) -> None:
    ours = set(m.GATEWAY_PLATFORMS)
    assert ours <= set(main_contract["core_platforms"]) | set(main_contract["bundled_platforms"])
    assert {"none", "plugin"} <= ours


def test_the_send_gate_and_endpoint_rule_are_mains(main_contract: dict) -> None:
    for config, (send, endpoint) in zip(CONFIGS, main_contract["sends"], strict=True):
        consent = m.Consent.parse(config)
        assert consent.send == send, config
        if send:
            assert consent.endpoint == endpoint, config


@settings(max_examples=300, deadline=None)
@given(source=st.one_of(st.text(max_size=40), st.sampled_from(
    ["my-private-bot", "bot_room", "hermes_browser", "loopback", "Telegram", " slack ", "msgraph_webhook", "local",
     "feishu", "dingtalk", "relay", "cli", "cron", "kanban", "api_server", "desktop"])))
def test_no_source_name_reaches_a_row_unless_main_names_it(source: str) -> None:
    who = Attribution.of(source)
    assert who.platform in m.GATEWAY_PLATFORMS
    assert who.platform in ("none", "plugin") or who.platform == source.strip().lower()
    for row in (m.TaskStarted(who.entrypoint, who.surface, who.platform),
                m.TaskFinished("completed", who.entrypoint, who.surface, "none", "success", who.platform, "none")):
        assert row.conforms()


def test_a_plugin_platform_is_counted_as_plugin(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("telemetry:\n  shared_metrics:\n    enabled: true\n    send: false\n")
    recorder = Metrics(tmp_path, RESOURCE, now=lambda: DAY)
    for source in ("my-private-bot", "telegram", "bot_room"):
        who = Attribution.of(source)
        recorder.record(m.TaskStarted(who.entrypoint, who.surface, who.platform))
    recorder.close()
    rows = [(name, dims) for _day, name, dims, _v, _p in MetricsStore(tmp_path).counters()
            if name == "hermes.task_run.started"]
    assert sorted(dims["platform"] for _name, dims in rows) == ["none", "plugin", "telegram"]
    assert "my-private-bot" not in store_path(tmp_path).read_bytes().decode("utf-8", "replace")


def test_a_row_outside_the_contract_is_never_recorded(tmp_path: Path) -> None:
    """`main`'s FailoverReason has no `plugin_unavailable`: such a class reads `other`/`unknown`, and a row
    built with it anyway (or with a name `main` does not ship) is dropped when it is recorded."""
    (tmp_path / "config.yaml").write_text("telemetry:\n  shared_metrics:\n    enabled: true\n    send: false\n")
    assert m.task_failure_class("plugin_unavailable") == "other"
    assert m.model_error_class("plugin_unavailable") == "unknown"
    recorder = Metrics(tmp_path, RESOURCE, now=lambda: DAY)
    recorder.record(m.TaskFinished("failed", "interactive", "cli", "plugin_unavailable", "failed", "none", "none"))
    recorder.record(m.ModelRoute("primary", "plugin_unavailable", "x", "failed", "openrouter", "unknown"))
    recorder.record(m.TaskStarted("gateway_message", "gateway", "my-private-bot"))   # type: ignore[arg-type]
    recorder.record(m.SlashCommand("/home/me/secret", "cli"))
    recorder.close()
    assert not store_path(tmp_path).exists() or MetricsStore(tmp_path).counters() == []


def test_a_counter_that_drifted_out_of_the_contract_is_never_packaged(tmp_path: Path) -> None:
    """Rows another build stored (the store is shared with `main`): a value outside the contract, a field set
    or metric this build does not know, are consumed without leaving; the rest are packaged."""
    store = MetricsStore(tmp_path)
    store.record(m.TaskStarted("interactive", "cli"), RESOURCE, DAY)
    stored = [("hermes.task_run.started", {"entrypoint": "gateway_message", "execution_surface": "gateway",
                                           "platform": "my-private-bot"}),
              ("hermes.task_run.started", {"entrypoint": "interactive", "execution_surface": "cli", "extra": "x"}),
              ("hermes.memory.op", {"op": "write"}),
              ("hermes.model_route.count", {"call_role": "primary", "error_class": "plugin_unavailable",
                                            "model": "x", "outcome": "failed", "provider": "openrouter",
                                            "ttft_bucket": "unknown"})]
    with sqlite3.connect(store.path) as db:
        db.executemany("INSERT INTO counter_aggregates VALUES (?, ?, '1.0.0', 'linux', 'x86_64', 'git', ?, 1, 0)",
                       [(DAY.date().isoformat(), name, json.dumps(dims, sort_keys=True, separators=(",", ":")))
                        for name, dims in stored])
    store.package_due(DAY + timedelta(days=1))
    packages = [json.loads(p.read_text()) for p in store.outbox.glob("*.json")]
    assert [[(r["name"], r["dimensions"]) for r in p["metrics"]] for p in packages] == [
        [("hermes.task_run.started", {"entrypoint": "interactive", "execution_surface": "cli", "platform": "none"})]]
    assert all(value == packaged for _d, _n, _dims, value, packaged in store.counters())
