"""Have `main`'s mobile connector deliver one message on its `push` platform, run in `main`'s environment (b.sh's
python):

    python tests/differential/main_mobile_push_delivery.py PLUGIN_DIR CHAT_ID TEXT

HERMES_HOME is a paired profile (HERMES_MOBILE_PUSH_RELAY_URL / _INSTALL_KEY in the environment, the preview key in
the profile). The message goes through the platform's standalone sender (`_standalone_send`, what a delivery that
carries no run metadata takes), so the relay the URL names receives what `main` sends and the profile's state.db
holds the conversation it files. Prints the sender's answer as JSON.

    python tests/differential/main_mobile_push_delivery.py PLUGIN_DIR CHAT_ID TEXT METADATA_JSON [RUN_SOURCE]

sends it as the gateway's live adapter does instead (`_send_message` with the cron scheduler's route metadata,
cron/scheduler_delivery.py `_live_route_metadata`). With RUN_SOURCE, the metadata's `session_id` is first stored as
a conversation of that source (the run's own, which main's gateway made before delivering).
"""

import asyncio
import importlib.util
import json
import os
import sys
import types
from pathlib import Path


def main() -> None:
    source, chat_id, text = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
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
    if len(sys.argv) < 5:
        print(json.dumps(asyncio.run(adapter._standalone_send(types.SimpleNamespace(extra={}), chat_id, text))))
        return
    metadata = json.loads(sys.argv[4])
    if len(sys.argv) > 5:
        from persistence.conversation.sessions import NewSession
        from persistence_assembly import open_persistence, profile_scope

        with open_persistence(profile_scope()) as store:
            store.sessions.create(NewSession(session_id=metadata["session_id"], source=sys.argv[5]))
    status, response = adapter._send_message(os.environ["HERMES_MOBILE_PUSH_RELAY_URL"],
                                             os.environ["HERMES_MOBILE_PUSH_INSTALL_KEY"], text, chat_id=chat_id,
                                             metadata=metadata)
    print(json.dumps({"success": 200 <= status < 300, "response": response}))


if __name__ == "__main__":
    main()
