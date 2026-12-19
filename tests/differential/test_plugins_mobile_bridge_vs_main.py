"""What the phone may be asked to do, differential: the same device requests put to `main`'s connector bridge
(hermes-official-plugins `hermes-mobile-app-connector` 2.0.3 device/bridge.py, in `main`'s Python) and to the port
this build ships (plugins/hermes-mobile-app-connector/bridge.py), each on a fresh store with one paired iPhone that
shared everything. Every request either queues the same row (operation, arguments, status, device) or is refused
with the same error and words, so the agent's device tools tell the user the same thing.

The cases walk the checks `main`'s bridge makes before a request reaches the phone: an unknown operation, writes
without an idempotency key, a key reused for another action, calendars, Health categories and contact details the
phone did not share, Health log entries, contact searches, alarms (at or time, HH:MM, weekdays), timers
(1 s to 24 h), cancelling, and reminders (list filters and paging, create, update, complete, due dates, lists,
priority); and an app too old for reminder editing.
"""

import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).resolve().parent
OURS = HERE.parents[1] / "plugins" / "hermes-mobile-app-connector" / "bridge.py"
PLUGIN = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins")
              ) / "hermes-mobile-app-connector"
pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(not os.environ.get("HERMES_BASELINE"), reason="HERMES_BASELINE is not set"),
              pytest.mark.skipif(not (PLUGIN / "device" / "bridge.py").is_file(),
                                 reason="no checkout of hermes-official-plugins (HERMES_OFFICIAL_PLUGINS)")]

TOKEN = "t" * 40
SCOPE = {"calendar_ids": ["cal-home"], "calendars": [{"id": "cal-home", "title": "Home"}],
         "health_metrics": ["steps", "sleep"], "health_write_metrics": ["weight", "water"],
         "contact_fields": ["phone", "email"]}

# (operation, arguments, idempotency key, device features: None = every feature this connector knows)
CASES: list[tuple[str, Any, str | None, list[str] | None]] = [
    ("weather.now", {}, None, None),
    ("calendar.events", "not a mapping", None, None),
    ("calendar.events", {"calendar_ids": ["cal-home"]}, None, None),
    ("calendar.events", {"calendar_ids": ["cal-work"]}, None, None),
    ("calendar.create", {"calendar_id": "cal-home", "title": "Dentist"}, None, None),
    ("calendar.create", {"calendar_id": "cal-home", "title": "Dentist"}, "k" * 129, None),
    ("calendar.create", {"calendar_id": "cal-home", "title": "Dentist"}, "create-1", None),
    ("health.summary", {"metrics": ["steps"], "interval": "day"}, None, None),
    ("health.summary", {"metrics": ["heart_rate"]}, None, None),
    ("health.summary", {"metrics": []}, None, None),
    ("health.summary", {"interval": "decade"}, None, None),
    ("health.log", {"entries": [{"metric": "weight", "value": 70.5}]}, "log-1", None),
    ("health.log", {"entries": [{"metric": "weight", "value": True}]}, "log-2", None),
    ("health.log", {"entries": []}, "log-3", None),
    ("health.log", {"entries": [{"metric": "protein", "value": 30}]}, "log-4", None),
    ("contacts.search", {"query": "Ada", "fields": ["phone"]}, None, None),
    ("contacts.search", {"query": "  "}, None, None),
    ("contacts.search", {"query": "Ada", "fields": ["address"]}, None, None),
    ("contacts.search", {"query": "x" * 201}, None, None),
    ("alarms.create", {"time": "07:30", "label": "Run"}, "alarm-1", None),
    ("alarms.create", {"time": "07:30", "weekdays": ["monday", "friday"]}, "alarm-2", None),
    ("alarms.create", {"at": "2026-12-16T07:30:00+01:00"}, "alarm-3", None),
    ("alarms.create", {"at": "2026-12-16T07:30:00+01:00", "time": "07:30"}, "alarm-4", None),
    ("alarms.create", {}, "alarm-5", None),
    ("alarms.create", {"time": "7:30"}, "alarm-6", None),
    ("alarms.create", {"time": "24:00"}, "alarm-7", None),
    ("alarms.create", {"time": "07:60"}, "alarm-8", None),
    ("alarms.create", {"at": "  "}, "alarm-9", None),
    ("alarms.create", {"at": "2026-12-16T07:30:00Z", "weekdays": ["monday"]}, "alarm-10", None),
    ("alarms.create", {"time": "07:30", "weekdays": ["someday"]}, "alarm-11", None),
    ("alarms.create", {"time": "07:30", "weekdays": []}, "alarm-12", None),
    ("alarms.create", {"time": "07:30", "label": "x" * 101}, "alarm-13", None),
    ("timers.start", {"duration_seconds": 300}, "timer-1", None),
    ("timers.start", {"duration_seconds": 0}, "timer-2", None),
    ("timers.start", {"duration_seconds": 86401}, "timer-3", None),
    ("timers.start", {"duration_seconds": True}, "timer-4", None),
    ("timers.start", {"duration_seconds": "60"}, "timer-5", None),
    ("alarms.cancel", {"id": "alarm-abc"}, "cancel-1", None),
    ("alarms.cancel", {"id": " "}, "cancel-2", None),
    ("alarms.list", {}, None, None),
    ("reminders.list", {}, None, None),
    ("reminders.list", {"status": "done"}, None, None),
    ("reminders.list", {"status": "completed", "completed_start": "2026-12-01T00:00:00Z",
                        "completed_end": "2026-12-10T00:00:00Z"}, None, None),
    ("reminders.list", {"completed_start": "2026-12-01T00:00:00Z"}, None, None),
    ("reminders.list", {"due_start": "2026-12-10T00:00:00Z", "due_end": "2026-12-01T00:00:00Z"}, None, None),
    ("reminders.list", {"due_start": "yesterday"}, None, None),
    ("reminders.list", {"include_undated": "yes"}, None, None),
    ("reminders.list", {"list_ids": []}, None, None),
    ("reminders.list", {"list_ids": ["list-1"], "query": "milk", "limit": 20, "offset": 40}, None, None),
    ("reminders.list", {"limit": 0}, None, None),
    ("reminders.list", {"limit": 2.5}, None, None),
    ("reminders.list", {"offset": 100001}, None, None),
    ("reminders.list", {"query": "q" * 201}, None, None),
    ("reminders.list", {"list_ids": ["list-1"]}, None, []),
    ("reminders.create", {"title": "Milk", "due": "2026-12-16T09:00:00Z", "priority": "high"}, "rem-1", None),
    ("reminders.create", {"title": "Milk", "due_date": "2026-12-16", "list": "Shopping"}, "rem-2", None),
    ("reminders.create", {"title": " "}, "rem-3", None),
    ("reminders.create", {"title": "Milk", "due": "2026-12-16T09:00:00Z", "due_date": "2026-12-16"}, "rem-4",
     None),
    ("reminders.create", {"title": "Milk", "list_id": "list-1", "list": "Shopping"}, "rem-5", None),
    ("reminders.create", {"title": "Milk", "priority": "urgent"}, "rem-6", None),
    ("reminders.create", {"title": "Milk", "due_date": "16/12/2026"}, "rem-7", None),
    ("reminders.create", {"title": "Milk", "notes": "n" * 4001}, "rem-8", None),
    ("reminders.create", {"title": "Milk", "notes": ""}, "rem-9", None),
    ("reminders.create", {"title": "Milk", "priority": "low"}, "rem-10", []),
    ("reminders.update", {"id": "r-1", "title": "Oat milk"}, "upd-1", None),
    ("reminders.update", {"id": "r-1"}, "upd-2", None),
    ("reminders.update", {"title": "Oat milk"}, "upd-3", None),
    ("reminders.update", {"id": "r-1", "clear_due": False}, "upd-4", None),
    ("reminders.update", {"id": "r-1", "completed": "yes"}, "upd-5", None),
    ("reminders.update", {"id": "r-1", "title": "Oat milk"}, "upd-6", ["reminders.query"]),
    ("reminders.complete", {"id": "r-1"}, "done-1", None),
]

DRIVER = r"""
import importlib.util, json, sys, tempfile, types
from pathlib import Path
source, cases_file, out_file = sys.argv[1:4]
spec = importlib.util.spec_from_file_location("main_bridge", source)
bridge = importlib.util.module_from_spec(spec)
sys.modules["main_bridge"] = bridge
spec.loader.exec_module(bridge)
sys.path.insert(0, sys.argv[4])
from mobile_bridge_cases import outcomes
Path(out_file).write_text(json.dumps(outcomes(bridge, json.loads(Path(cases_file).read_text()))))
"""


def _ours() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("ours_mobile_bridge", OURS)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["ours_mobile_bridge"] = module
    spec.loader.exec_module(module)
    return module


def test_device_requests_are_queued_or_refused_as_main(tmp_path: Path) -> None:
    sys.path.insert(0, str(HERE))
    from mobile_bridge_cases import outcomes

    cases = [{"operation": op, "arguments": args, "key": key, "features": features, "token": TOKEN, "scope": SCOPE}
             for op, args, key, features in CASES]
    (tmp_path / "cases.json").write_text(json.dumps(cases))
    prefix = os.environ["HERMES_BASELINE"].split()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHONPATH"))}
    env |= {"BENCH_HOME": str(tmp_path / "main-home"), "HERMES_HOME": str(tmp_path / "main-home")}
    (tmp_path / "main-home").mkdir()
    done = subprocess.run([*prefix, "-c", DRIVER, str(PLUGIN / "device" / "bridge.py"), str(tmp_path / "cases.json"),
                           str(tmp_path / "main.json"), str(HERE)], env=env, capture_output=True, text=True,
                          timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    theirs = json.loads((tmp_path / "main.json").read_text())
    ours = outcomes(_ours(), cases)
    assert sum("queued" in o for o in theirs) >= 20 and sum("refused" in o for o in theirs) >= 40, theirs
    labels = [(case["operation"], case["arguments"]) for case in cases] + [("one key", n) for n in range(3)]
    for label, mine, main in zip(labels, ours, theirs, strict=True):
        assert mine == main, label
