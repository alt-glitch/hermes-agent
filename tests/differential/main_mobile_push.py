"""Have `main`'s mobile connector notify a finished turn, run in `main`'s environment (b.sh's python):

    python tests/differential/main_mobile_push.py PLUGIN_DIR SESSION_ID PLATFORM REPLY

HERMES_HOME is a paired profile (HERMES_MOBILE_PUSH_RELAY_URL / _INSTALL_KEY in the environment, the preview key in
the profile). The plugin's two turn hooks are called as `main`'s turn finalizer calls them (`post_llm_call` with the
reply, then `on_session_end` with `completed`), and the delivery thread is drained before exiting, so the relay the
URL names has received whatever `main` sends.
"""

import importlib.util
import sys
import types
from pathlib import Path


def main() -> None:
    source, session_id, platform, reply = Path(sys.argv[1]), *sys.argv[2:5]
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
    adapter._on_turn_reply(session_id=session_id, assistant_response=reply, turn_id="t1")
    adapter._on_session_end(session_id=session_id, turn_id="t1", completed=True, interrupted=False, failed=False,
                            platform=platform)
    adapter._delivery_queue.join()


if __name__ == "__main__":
    main()
