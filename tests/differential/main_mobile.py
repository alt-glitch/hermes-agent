"""Play the phone against `main`'s mobile connector, run in `main`'s environment (b.sh's python):

    python tests/differential/main_mobile.py PLUGIN_DIR HOME STEPS_JSON OUT_JSON

PLUGIN_DIR is the catalog plugin `main` installs (hermes-official-plugins `hermes-mobile-app-connector`, 2.0.3).
Its dashboard routes are mounted as `main`'s web server mounts them (`/api/plugins/<id>` on a FastAPI app; the
session-token check is the server's, so it is not here) and driven with FastAPI's test client; its device tools are
called as `main`'s agent calls them, in the profile HERMES_HOME names. Each step's answer is written to OUT_JSON in
the shape `mobile_phone.play` uses for this tree, so the two can be compared.
"""

import asyncio
import importlib.util
import json
import os
import sys
import types
from pathlib import Path

PREFIX = "/api/plugins/hermes-mobile-app-connector"


def _load(name: str, path: Path, package: Path | None = None) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, path, submodule_search_locations=[str(package)]
                                                  if package else None)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main() -> None:
    source, home, steps_file, out_file = (Path(a) for a in sys.argv[1:5])
    os.environ["HERMES_HOME"] = str(home)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from mobile_phone import TASK, jobs, play

    package = types.ModuleType("main_mobile_connector")
    package.__path__ = [str(source)]
    sys.modules["main_mobile_connector"] = package
    device = _load("main_mobile_connector.device", source / "device" / "__init__.py", source / "device")
    tools = {}

    class Context:
        def register_tool(self, name, toolset, schema, handler, **_options):
            tools[name] = handler

    device.register(Context())
    # The catalog plugin registers its `push` platform when `main` loads it (push/adapter.py register); the device
    # tools promise a follow-up reply only while it is registered (device.can_deliver_followup).
    from gateway.platform_registry import PlatformEntry, platform_registry
    platform_registry.register(PlatformEntry(name="push", label="Push (Hermes Agent)", adapter_factory=lambda _c: None,
                                             check_fn=lambda: True, plugin_name="hermes-mobile-app-connector"))
    api = _load("main_mobile_connector_api", source / "dashboard" / "plugin_api.py")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(api.router, prefix=PREFIX)
    client = TestClient(app)

    def http(method: str, path: str, headers: dict[str, str], body: bytes | None) -> tuple[int, object]:
        response = client.request(method, PREFIX + path, headers=headers, content=body)
        return response.status_code, response.json()

    def tool(name: str, args: dict) -> object:
        return json.loads(asyncio.run(tools[name](args, user_task=TASK)))

    steps = json.loads(steps_file.read_text())
    names: dict[str, str] = {}
    out = play(steps, http, tool, names)
    out.append({"jobs": jobs(home / "cron" / "jobs.json", names)})
    out_file.write_text(json.dumps(out, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
