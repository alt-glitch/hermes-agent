"""Have `main`'s mobile connector deliver one message on its `push` platform, run in `main`'s environment (b.sh's
python):

    python tests/differential/main_mobile_push_delivery.py PLUGIN_DIR CHAT_ID TEXT

HERMES_HOME is a paired profile (HERMES_MOBILE_PUSH_RELAY_URL / _INSTALL_KEY in the environment, the preview key in
the profile). The message goes through the platform's standalone sender (`_standalone_send`, what a delivery that
carries no run metadata takes), so the relay the URL names receives what `main` sends and the profile's state.db
holds the conversation it files. Prints the sender's answer as JSON.
"""

import asyncio
import importlib.util
import json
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
    print(json.dumps(asyncio.run(adapter._standalone_send(types.SimpleNamespace(extra={}), chat_id, text))))


if __name__ == "__main__":
    main()
