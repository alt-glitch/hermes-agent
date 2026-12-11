"""A platform's credentials never reach the gateway's log, `gateway_state.json`, `hermes gateway status`
or the process's output, even when the platform refuses them and its server quotes the request back
(bug class LOG-2, `notes/bugclasses/cron-time-misc.md`: a secret in cleartext in a log line).

The real `hermes gateway run` with six platforms configured in the profile's `.env`, each with its
own random credential, all pointed at one local stand-in that refuses every request with 401 and
echoes the request line and its `Authorization` header in the error text (Telegram's token is in the
request path; Matrix, Mattermost and Discord send theirs as a header; BlueBubbles in the query).
Every platform must end `fatal`; then no 8-character window of any credential may appear in any file
under the home other than the `.env` the user wrote, in the status output or in the process's output.

Broken variants (`_refs/tmp/gateway-types/broken/`): a Telegram adapter that logs the token it was
given (`telegram-logs-token.txt`) and a supervisor that does not mask what the server quoted back
(`supervisor-unmasked.txt`) both fail here.
"""
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

HERMES = str(Path(sys.executable).parent / "hermes")
pytestmark = pytest.mark.platforms("posix")


class _Refuse(BaseHTTPRequestHandler):
    """Every request: 401, with the request line and its credentials quoted back in each field a
    platform client reads its error from."""

    def _refuse(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length).decode(errors="replace") if length else ""
        quoted = f"{self.command} {self.path} auth={self.headers.get('authorization')} body={body[:200]}"
        reply = json.dumps({"ok": False, "error_code": 401, "description": f"Unauthorized: {quoted}",
                            "message": f"Unauthorized: {quoted}", "errcode": "M_UNKNOWN_TOKEN",
                            "error": f"Unauthorized: {quoted}"}).encode()
        self.send_response(401)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    do_GET = do_POST = do_PUT = do_DELETE = _refuse

    def log_message(self, format: str, *args: object) -> None:
        return


def _credentials() -> dict[str, str]:
    return {"TELEGRAM_BOT_TOKEN": f"7{secrets.randbelow(10**9):09d}:AA{secrets.token_urlsafe(24)}",
            "DISCORD_BOT_TOKEN": f"MT{secrets.token_urlsafe(30)}",
            "MATTERMOST_TOKEN": f"mm{secrets.token_hex(13)}",
            "MATRIX_ACCESS_TOKEN": f"syt_{secrets.token_urlsafe(24)}",
            "BLUEBUBBLES_PASSWORD": f"bb-{secrets.token_urlsafe(16)}",
            "NTFY_TOKEN": f"tk_{secrets.token_hex(14)}"}


def _env(root: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "NOTIFY_SOCKET", "WATCHDOG",
                                                                      "INVOCATION_ID"))}
    return env | {"HERMES_HOME": str(root), "HERMES_GATEWAY_LOCK_DIR": str(root.parent / "locks"), "TZ": "UTC",
                  "NO_COLOR": "1", "XDG_CONFIG_HOME": str(root.parent / "xdg"), "HOME": str(root.parent)}


def _until(check: Callable[[], bool], timeout: float, why: Callable[[], object] = lambda: None) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, f"condition never held: {why()}"
        time.sleep(0.05)


def _states(root: Path) -> dict[str, dict[str, object]]:
    try:
        return json.loads((root / "gateway_state.json").read_text())["platforms"]
    except (OSError, ValueError, KeyError):
        return {}


@pytest.fixture
def standin() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Refuse)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _leaks(text: str, credentials: dict[str, str]) -> list[str]:
    """Each credential that shows any 8 characters of itself in *text*."""
    return [name for name, value in credentials.items()
            if any(value[i:i + 8] in text for i in range(len(value) - 7))]


def test_refused_credentials_stay_out_of_log_state_and_status(tmp_path: Path, standin: str) -> None:
    root = tmp_path / "hermes"
    root.mkdir()
    credentials = _credentials()
    (root / "config.yaml").write_text(f"discord:\n  api_url: {standin}/api\n")
    (root / ".env").write_text("".join(f"{name}={value}\n" for name, value in credentials.items()) + (
        f"TELEGRAM_BASE_URL={standin}\nMATTERMOST_URL={standin}\nMATRIX_HOMESERVER={standin}\n"
        f"BLUEBUBBLES_SERVER_URL={standin}\nNTFY_TOPIC=hermes-test\nNTFY_SERVER_URL={standin}\n"))
    proc = subprocess.Popen([HERMES, "gateway", "run"], env=_env(root), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    fatal = {"telegram", "discord", "mattermost", "matrix", "bluebubbles"}
    try:
        _until(lambda: fatal <= {k for k, v in _states(root).items() if v.get("state") == "fatal"}
               or proc.poll() is not None, 60, lambda: _states(root))
        _until(lambda: "ntfy" in _states(root), 30, lambda: _states(root))   # ntfy retries: its reason is shown
        status = subprocess.run([HERMES, "gateway", "status"], env=_env(root), capture_output=True, text=True,
                                timeout=60)
    finally:
        if proc.poll() is None:
            proc.terminate()
        out, err = proc.communicate(timeout=30)

    states = _states(root)
    assert {k for k, v in states.items() if v.get("state") == "fatal"} >= fatal, states
    assert all(states[name]["error_message"] for name in fatal), states
    assert "Unauthorized" in json.dumps(states)   # what the server said is kept, its quote of a credential is not
    written = {str(path.relative_to(root)): path.read_text(errors="replace") for path in sorted(root.rglob("*"))
               if path.is_file() and path.name != ".env"}
    assert "logs/gateway.log" in written and "gateway_state.json" in written, sorted(written)
    for where, text in (*written.items(), ("gateway status", status.stdout + status.stderr),
                        ("stdout", out), ("stderr", err)):
        assert not _leaks(text, credentials), (where, _leaks(text, credentials))
