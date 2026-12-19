"""Have `main`'s mobile connector notify a prompt a person must answer, run in `main`'s environment (b.sh's python):

    python tests/differential/main_mobile_prompt.py PLUGIN_DIR HOOK FIELDS_JSON

HOOK `session_prompt`: the gateway opened a prompt in an app or desktop session (platform `local`), as
`gateway/session_prompt_hooks.py` calls `on_session_prompt` with the session's turn noted, so the push carries
the turn's origin (FIELDS_JSON: kind, prompt_id, params, origin). HOOK `human_input`: a wait reported by
`on_human_input_request` (FIELDS_JSON: its keyword arguments), the path a terminal session takes.
HERMES_HOME is a paired profile (relay URL and install key in the environment); the delivery thread is drained before
exiting, so the relay has received whatever `main` sends.
"""

import importlib.util
import json
import sys
import time
import types
from pathlib import Path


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
    source, hook, fields = Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
    adapter = _adapter(source)
    if hook == "session_prompt":
        # The turn `_watch_prompts` notes for a local session: its origin and the relay it reports to.
        session_id = fields["origin"]["session_id"]
        watch = {"keys": {session_id}, "notifies": True, "activity_id": session_id, "touched": time.monotonic(),
                 "origin": fields["origin"], "relay": adapter._relay_settings()}
        adapter._prompt_watches[session_id] = watch
        adapter._on_session_prompt(session_id=session_id, kind=fields["kind"], prompt_id=fields["prompt_id"],
                                   params=fields["params"])
    else:
        adapter._on_human_input_request(**fields)
    adapter._delivery_queue.join()


if __name__ == "__main__":
    main()
