"""Have `main`'s mobile connector notify a finished Desktop turn while clients report presence, run in `main`'s
environment (b.sh's python):

    python tests/differential/main_mobile_presence.py PLUGIN_DIR CASE_JSON

CASE_JSON: `session_id`, `platform`, `reply`; `turn_client` (the identity the sending connection announced, or
null); `turn_origin` (what Hermes started the turn for, or null); `connections`, each `{"identity": {...},
"actions": [...]}` where an action is `{"input": true}` (a request `main`'s gateway touches presence for: the
person's own hand there), `{"report": {...}}` (a `client.activity` call's params) or `{"refused": {...}}` (params
`main` refuses); `settings` (`platforms.push` extra the push adapter was configured with). Each connection's
presence is built by `main`'s own gateway/session_presence.py (`report`, `ClientPresence.seen`) and read as
`active_clients()` reads it (`_client_entry` of `read_client`), so the rules that turn reports into what the
plugin sees are `main`'s too. The plugin's turn hooks are then called as `main`'s finalizer calls them, its
accessors answering from those facts, and the delivery thread is drained before exiting.
"""

import importlib.util
import json
import sys
import time
import types
from pathlib import Path

from gateway import session_presence


class _Transport:
    def __init__(self, identity: dict) -> None:
        self.client_presence = session_presence.ClientPresence()
        self.client_identity = identity


class _Context:
    """The plugin accessors the reply hook reads, answering as `main`'s gateway does for the running turn."""

    def __init__(self, client: dict | None, origin: str | None, transports: list[_Transport]) -> None:
        self._client, self._origin, self._transports = client, origin, transports

    def turn_client(self) -> dict | None:
        return self._client

    def turn_origin(self) -> str | None:
        return self._origin

    def active_clients(self) -> list[dict]:
        now = time.monotonic()
        return [session_presence._client_entry(t, t.client_presence.read_client(now)) for t in self._transports]


def _adapter(source: Path) -> types.ModuleType:
    package = types.ModuleType("main_mobile_connector")
    package.__path__ = [str(source)]
    sys.modules["main_mobile_connector"] = package
    push = types.ModuleType("main_mobile_connector.push")
    push.__path__ = [str(source / "push")]
    sys.modules["main_mobile_connector.push"] = push
    spec = importlib.util.spec_from_file_location("main_mobile_connector.push.adapter", source / "push" / "adapter.py")
    assert spec is not None and spec.loader is not None
    adapter = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = adapter
    spec.loader.exec_module(adapter)
    return adapter


def main() -> None:
    source, case = Path(sys.argv[1]), json.loads(sys.argv[2])
    transports = []
    for connection in case["connections"]:
        transport = _Transport(connection["identity"])
        for action in connection["actions"]:
            if "report" in action:
                assert session_presence.report(transport, action["report"]) is None
            elif "refused" in action:   # refused, it changes nothing
                assert session_presence.report(transport, action["refused"]) is not None
            else:
                transport.client_presence.seen(None, case["session_id"], time.monotonic())
        transports.append(transport)
    adapter = _adapter(source)
    adapter._ctx = _Context(case["turn_client"], case.get("turn_origin"), transports)
    if case["settings"]:
        adapter._remember_platform_settings(case["settings"])
    session_id = case["session_id"]
    adapter._on_turn_reply(session_id=session_id, assistant_response=case["reply"], turn_id="t1")
    adapter._on_session_end(session_id=session_id, turn_id="t1", completed=True, interrupted=False, failed=False,
                            platform=case["platform"])
    adapter._delivery_queue.join()


if __name__ == "__main__":
    main()
