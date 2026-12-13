"""A plugin's HTTP routes (`[[http]]`) on the gateway's listener, where `main`'s dashboard served a plugin's REST
routes (`/api/plugins/<id>/...`) for the mobile apps: the real `hermes gateway run` from the default profile of a
root with a named profile `work`, the same plugin enabled in both.

What a phone (or any client of those routes) observes, with `main`'s answers (`hermes_cli/web_server.py`
`auth_middleware`, `_plugin_api_runtime_gate`; FastAPI's `{"detail": ...}`; the connector's `home()` for
`?profile=`): no token is 401 "Unauthorized" before anything else is told; the session token works as
`X-Hermes-Session-Token` and as a Bearer; `?profile=work` and `/p/work/...` reach `work`'s plugin, whose own key
works there and nowhere else; a malformed profile is 400, an unknown one 404; a plugin that is not enabled is
"Plugin not found", a path it lacks "Not Found", another method 405; `HttpError` keeps its status and detail, a
crash is 500; and a handler that waits does not stop the gateway answering.
"""

import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import HERMES, free_port, log_says

pytestmark = pytest.mark.platforms("posix")
KEY = "default-key-0123456789abcdef"
WORK_KEY = "work-key-0123456789abcdef"
DEPLOY = "deploy-token-0123456789abcdef"

MANIFEST = """
[plugin]
id = "phone"
name = "Phone"
version = "1.0"
api = "1.5"

[[http]]
method = "GET"
path = "/devices/{device_id}"
handler = "routes:device"

[[http]]
method = "POST"
path = "/pair"
handler = "routes:pair"

[[http]]
method = "GET"
path = "/crash"
handler = "routes:crash"

[[http]]
method = "GET"
path = "/wait"
handler = "routes:wait"

[[http]]
method = "POST"
path = "/release"
handler = "routes:release"
"""

CODE = """
import threading
from hermes_plugin.http import HttpError, HttpResponse

released = threading.Event()

def device(request):
    return {"profile": request.plugin.profile, "params": dict(request.params), "query": dict(request.query),
            "path": request.path, "agent": request.headers.get("user-agent")}

def pair(request):
    body = request.json()
    if body.get("code") != "123456":
        raise HttpError(409, "Pairing code expired.")
    return HttpResponse(status=201, json={"paired": request.plugin.profile})

def crash(request):
    raise RuntimeError("boom")

def wait(request):
    return {"released": released.wait(30)}

def release(request):
    released.set()
    return {}
"""


def _profile(home: Path, enabled: str, env: dict[str, str]) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(f"plugins:\n  enabled: [{enabled}]\n")
    (home / ".env").write_text("".join(f"{k}={v}\n" for k, v in env.items()))
    folder = home / "plugins" / "phone"
    folder.mkdir(parents=True)
    (folder / "plugin.toml").write_text(MANIFEST)
    (folder / "routes.py").write_text(CODE)


def _env(tmp_path: Path, root: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "API_SERVER"))}
    return env | {"HERMES_HOME": str(root), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC",
                  "HOME": str(tmp_path)} | extra


@pytest.fixture
def gateway(tmp_path: Path) -> Iterator[str]:
    root, port = tmp_path / "hermes", free_port()
    (tmp_path / "deploy-token").write_text(DEPLOY + "\n")
    env = _env(tmp_path, root, HERMES_DASHBOARD_SESSION_TOKEN=f"file:{tmp_path / 'deploy-token'}")
    _profile(root, "phone", {"API_SERVER_KEY": KEY, "API_SERVER_PORT": str(port)})
    assert subprocess.run([HERMES, "profile", "create", "work"], env=env, capture_output=True).returncode == 0
    _profile(root / "profiles" / "work", "phone", {"API_SERVER_KEY": WORK_KEY})
    proc = subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        log_says(root, "API server listening", timeout=40)
        log_says(root, "Press Ctrl+C to stop", timeout=40)
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.terminate()
        proc.wait(timeout=30)


def call(url: str, *, token: str | None = KEY, bearer: bool = False, method: str = "GET",
         body: Any = None) -> tuple[int, Any]:
    headers = {"User-Agent": "HermesPhone/1"}
    if token is not None:
        headers |= {"Authorization": f"Bearer {token}"} if bearer else {"X-Hermes-Session-Token": token}
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_a_plugins_routes_are_served_as_mains_dashboard_served_them(gateway: str) -> None:
    base = f"{gateway}/api/plugins/phone"
    unauthorized = (401, {"detail": "Unauthorized"})
    assert call(f"{base}/devices/d1", token=None) == unauthorized
    assert call(f"{base}/devices/d1", token="wrong-0123456789abcdef") == unauthorized
    assert call(f"{base}/devices/d1?profile=../x", token=None) == unauthorized     # 401 before 400
    assert call(f"{base}/devices/d1?profile=nobody", token=None) == unauthorized   # and before 404
    assert call(f"{gateway}/api/plugins/absent/x", token=None) == unauthorized

    status, answer = call(f"{base}/devices/d1?since=4")
    assert status == 200
    assert answer == {"profile": "default", "params": {"device_id": "d1"}, "query": {"since": "4"},
                      "path": "/devices/d1", "agent": "HermesPhone/1"}
    assert call(f"{base}/devices/d1", bearer=True)[1]["profile"] == "default"
    assert call(f"{base}/devices/d1", token=DEPLOY)[1]["profile"] == "default"      # from the file: token
    assert call(f"{base}/devices/d1", token=DEPLOY, bearer=True)[0] == 200

    assert call(f"{base}/devices/d1?profile=work")[1]["profile"] == "work"
    assert call(f"{gateway}/p/work/api/plugins/phone/devices/d2")[1]["params"] == {"device_id": "d2"}
    assert call(f"{base}/devices/d1?profile=work", token=WORK_KEY)[1]["profile"] == "work"
    assert call(f"{base}/devices/d1", token=WORK_KEY) == unauthorized              # not the default's routes
    assert call(f"{base}/devices/d1?profile=Bad.Name") == (400, {"detail": "Invalid profile name 'Bad.Name'."})
    assert call(f"{base}/devices/d1?profile=nobody") == (404, {"detail": "Profile 'nobody' does not exist."})

    assert call(f"{gateway}/api/plugins/absent/devices/d1") == (404, {"detail": "Plugin not found"})
    assert call(f"{base}/nowhere") == (404, {"detail": "Not Found"})
    assert call(f"{base}/devices/d1", method="DELETE") == (405, {"detail": "Method Not Allowed"})
    assert call(f"{base}/pair", method="POST", body={"code": "000000"}) == (409, {"detail": "Pairing code expired."})
    assert call(f"{base}/pair?profile=work", method="POST", body={"code": "123456"}) == (201, {"paired": "work"})
    assert call(f"{base}/crash") == (500, {"detail": "Internal Server Error"})


def test_a_waiting_handler_does_not_stop_the_gateway(gateway: str) -> None:
    base = f"{gateway}/api/plugins/phone"
    waited: list[tuple[int, Any]] = []
    waiter = threading.Thread(target=lambda: waited.append(call(f"{base}/wait")))
    waiter.start()
    assert call(f"{base}/devices/d1")[0] == 200           # answered while /wait holds its worker thread
    assert call(f"{base}/release", method="POST", body={}) == (200, {})
    waiter.join(40)
    assert waited == [(200, {"released": True})]


def test_routes_without_a_listener_are_named_in_the_log(tmp_path: Path) -> None:
    root = tmp_path / "hermes"
    env = _env(tmp_path, root)
    _profile(root, "phone", {})
    proc = subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        log_says(root, "Plugin phone has HTTP routes (such as the mobile app's pairing) that nothing serves: set "
                       "API_SERVER_KEY in the default profile's .env", timeout=40)
    finally:
        proc.terminate()
        proc.wait(timeout=30)
