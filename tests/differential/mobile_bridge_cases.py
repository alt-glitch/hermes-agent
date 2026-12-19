"""Put device requests to one mobile connector bridge module (`main`'s or this build's port) and say what became of
each, in a form both sides share. Imported by test_plugins_mobile_bridge_vs_main.py here and, in `main`'s Python,
by its driver: so it uses nothing but the standard library and the module it is given."""

import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any

DEVICE = "iphone-0123456789"


def _outcome(store: Any, operation: str, arguments: Any, key: str | None) -> dict[str, Any]:
    try:
        row = store.request(operation, arguments, idempotency_key=key)
    except Exception as error:  # the bridge's refusals are its own exception classes: compared by name and words
        return {"refused": [type(error).__name__, str(error), bool(getattr(error, "update_required", False))]}
    return {"queued": {key: row[key] for key in ("operation", "arguments", "status", "device_id", "result")}}


def outcomes(bridge: ModuleType, cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found = []
    with tempfile.TemporaryDirectory() as folder:
        for n, case in enumerate(cases):
            store = bridge.Store(Path(folder) / f"bridge-{n}.db", profile="default", clock=lambda: 1_800_000_000.0)
            features = case["features"] if case["features"] is not None else sorted(bridge.FEATURES)
            store.register(DEVICE, "Ada's iPhone", sorted(set(bridge.OPERATIONS.values())), case["token"],
                           case["scope"], features)
            found.append(_outcome(store, case["operation"], case["arguments"], case["key"]))
        # One key, two actions: the second is refused; the same action again gets the first row back.
        store = bridge.Store(Path(folder) / "bridge-keys.db", profile="default", clock=lambda: 1_800_000_000.0)
        store.register(DEVICE, "Ada's iPhone", sorted(set(bridge.OPERATIONS.values())), cases[0]["token"],
                       cases[0]["scope"], sorted(bridge.FEATURES))
        for operation, arguments in (("timers.start", {"duration_seconds": 60}),
                                     ("timers.start", {"duration_seconds": 60}),
                                     ("timers.start", {"duration_seconds": 90})):
            found.append(_outcome(store, operation, arguments, "same-key"))
    return found
