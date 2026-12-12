"""Both OAuth grants through the actual CLI and loopback authorization servers."""

import json
import os
import select
import subprocess
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_cli_entry import NEW, clean_env, run
from tests.integration.test_tools_mcp_manage import oauth_world as oauth_world

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.mcp import commands
from hermes.tools.mcp.client.oauth import Tokens


@pytest.mark.skipif(os.name == "nt", reason="wait for the sign-in URL on a pipe")
def test_browser_login_waits_for_the_authorization_exchange(tmp_path: Path, oauth_world: Any) -> None:
    auth, resource = oauth_world
    ConfigStore(tmp_path).set(("mcp_servers", "locked"), {"url": resource})
    env = clean_env(HERMES_HOME=str(tmp_path), HOME=str(tmp_path))
    with subprocess.Popen([str(NEW), "mcp", "login", "locked", "--flow", "browser"], cwd=tmp_path,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          env=env) as proc:
        try:
            assert proc.stderr is not None
            assert select.select([proc.stderr], [], [], 25)[0]
            text = proc.stderr.readline().strip()
            assert text.startswith("Open this URL to sign in: " + auth.url + "/authorize?")
            with urllib.request.urlopen(text.split(": ", 1)[1], timeout=15) as response:
                assert response.status == 200
            out, err = proc.communicate(timeout=20)
            assert proc.returncode == 0 and "Authenticated 'locked'" in out, (out, err)
        finally:
            if proc.poll() is None:
                proc.terminate()
    assert commands.servers(Home.at(tmp_path))["locked"]["auth"] == "oauth"
    assert Tokens(tmp_path, "locked").bearer() == "good-token"
    assert run(["mcp", "test", "locked"], tmp_path).returncode == 0


def test_device_flow_preserves_old_grant_on_denial_and_pins_configured_client(tmp_path: Path) -> None:
    calls: list[tuple[str, dict[str, str]]] = []
    token_results = ["access_denied", "authorization_pending", "authorized"]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def reply(self, body: dict, code: int = 200) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if self.path.startswith("/.well-known/oauth-authorization-server"):
                self.reply({"issuer": origin, "token_endpoint": origin + "/token",
                            "device_authorization_endpoint": origin + "/device"})
            else:
                self.reply({}, 404)

        def do_POST(self) -> None:
            form = self.rfile.read(int(self.headers["Content-Length"])).decode()
            calls.append((self.path, dict(urllib.parse.parse_qsl(form))))
            if self.path == "/device":
                self.reply({"device_code": "not-for-display", "user_code": "DEMO-1234",
                            "interval": 0.05, "expires_in": 30, "verification_uri": origin + "/approval"})
            else:
                result = token_results.pop(0)
                if result == "authorized":
                    self.reply({"access_token": "approved-grant", "token_type": "Bearer"})
                else:
                    self.reply({"error": result}, 400)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
        origin = f"http://127.0.0.1:{httpd.server_port}"
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            entry = {"url": origin + "/mcp", "auth": "oauth", "oauth": {"client_id": "client", "scope": "read"}}
            ConfigStore(tmp_path).set(("mcp_servers", "device"), entry)
            tokens = Tokens(tmp_path, "device")
            tokens.save({"access_token": "keep-until-approved"})
            done = run(["mcp", "login", "device", "--flow", "device"], tmp_path)
            assert done.returncode == 1 and "access_denied" in done.stdout
            assert tokens.bearer() == "keep-until-approved"
            done = run(["mcp", "reauth", "--all", "--flow", "device"], tmp_path)
            assert done.returncode == 0, (done.stdout, done.stderr)
            assert "DEMO-1234" in done.stderr and "not-for-display" not in done.stderr + done.stdout
            assert tokens.bearer() == "approved-grant"
            assert calls[-1][1] == {"client_id": "client", "device_code": "not-for-display",
                                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                                    "resource": origin + "/mcp"}
            assert [path for path, _ in calls] == ["/device", "/token", "/device", "/token", "/token"]
            assert run(["mcp", "logout", "device"], tmp_path).returncode == 0
            with pytest.raises(ValueError, match="another authorization server"):
                tokens.bind({"client_id": "client"}, {"issuer": "https://other.invalid"})
            commands.remove(Home.at(tmp_path), "device")
            assert not (tmp_path / "mcp-tokens/device.client-binding.json").exists()
        finally:
            httpd.shutdown()
