"""What a profile configured for something `main` had and this version leaves out sees at the gateway (operator,
SPEC-v1 section 6: "things fail and degrade gracefully"): the real `hermes gateway run` on a home configured as
`main` would be for the Codex app-server runtime (`model.openai_runtime: codex_app_server` on `openai`), the
chat platforms Feishu/Lark, QQ Bot, Weixin and X Chat, and the Teams meeting pipeline (its plugin enabled, its
Graph webhook on), `tests/e2e/fake_provider.py` as the model.

Each is named in one plain line in the log, the platforms also in `gateway_state.json` (what `hermes gateway
status` shows); a turn runs on Hermes' own loop with the configured provider; a genuine Graph notification is
acknowledged (202) and dropped, as `main` did when the pipeline could not run (`teams-pipeline/runtime.py`
`bind_adapter`), so no turn is admitted for it; and config.yaml, .env and the plugin's folder are left as they
were.
"""

import json
import os
import sqlite3
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import HERMES, fake_provider, free_port, log_says, user_texts

pytestmark = pytest.mark.platforms("posix")
KEY = "test-key-0123456789abcdef"
STATE = "graph-client-state-0123"
LEFT_OUT = {"feishu": "Feishu / Lark", "qqbot": "QQ Bot", "weixin": "Weixin / WeChat", "xchat": "X Chat"}


def _post(url: str, body: object, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.status, response.read()


def test_left_out_features_are_named_and_degrade(tmp_path: Path) -> None:
    server = fake_provider.serve([{"text": "answered by hermes"}], tmp_path / "requests.jsonl")
    root, api, graph = tmp_path / "hermes", free_port(), free_port()
    root.mkdir()
    (root / "config.yaml").write_text(
        "model:\n  provider: work\n  default: fake-model\n  openai_runtime: codex_app_server\n"
        f"providers:\n  work:\n    base_url: http://127.0.0.1:{server.server_address[1]}/v1\n    api_key: sk-fake\n"
        "plugins:\n  enabled: [teams-pipeline]\n"
        "platforms:\n  feishu:\n    enabled: true\n"
        f"  msgraph_webhook:\n    enabled: true\n    extra:\n      host: 127.0.0.1\n      port: {graph}\n"
        f"      client_state: {STATE}\n")
    (root / ".env").write_text(f"API_SERVER_KEY={KEY}\nAPI_SERVER_PORT={api}\n"
                               "FEISHU_APP_ID=cli_a\nFEISHU_APP_SECRET=s\nQQ_APP_ID=1\nQQ_CLIENT_SECRET=s\n"
                               "WEIXIN_ACCOUNT_ID=w\nWEIXIN_TOKEN=t\nXCHAT_ACCESS_TOKEN=x\n")
    pipeline = root / "plugins" / "teams-pipeline"
    pipeline.mkdir(parents=True)
    (pipeline / "plugin.yaml").write_text("name: teams-pipeline\nkind: standalone\nversion: 1.0.0\n")
    kept = {path: path.read_bytes() for path in (root / "config.yaml", root / ".env", pipeline / "plugin.yaml")}
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "API_SERVER", "OPENAI_"))}
    env |= {"HERMES_HOME": str(root), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC",
            "HOME": str(tmp_path)}
    proc = subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        log = log_says(root, "Press Ctrl+C to stop", timeout=60)
        log_says(root, "[msgraph_webhook] Listening")
        assert ("The Codex app-server runtime (model.openai_runtime: codex_app_server) is not available in this "
                "version of Hermes: turns run on Hermes' own agent loop with the configured provider (work). "
                "The setting is kept in config.yaml.") in log
        assert "The Teams meeting pipeline (plugin teams-pipeline) is not available in this version" in log
        states = json.loads((root / "gateway_state.json").read_text())["platforms"]
        for name, label in LEFT_OUT.items():
            line = f"{label} is not available in this version of Hermes: messages sent to it are not answered here."
            assert line in log
            assert states[name]["state"] == "fatal" and states[name]["error_message"].startswith(line)

        notification = {"id": "n1", "subscriptionId": "sub-1", "clientState": STATE, "changeType": "updated",
                        "resource": "communications/onlineMeetings/m1"}
        status, _ = _post(f"http://127.0.0.1:{graph}/msgraph/webhook", {"value": [notification]})
        assert status == 202
        with sqlite3.connect(root / "gateway" / "ledger.db") as db:   # admitted before the 202, had it been taken
            assert db.execute("SELECT count(*) FROM inbound WHERE platform = 'msgraph_webhook'").fetchone() == (0,)

        status, body = _post(f"http://127.0.0.1:{api}/v1/chat/completions",
                             {"model": "hermes-agent", "messages": [{"role": "user", "content": "hello"}]},
                             {"Authorization": f"Bearer {KEY}"})
        assert status == 200
        assert json.loads(body)["choices"][0]["message"]["content"] == "answered by hermes"
        assert user_texts(tmp_path / "requests.jsonl") == ["hello"]
    finally:
        proc.terminate()
        proc.wait(timeout=30)
        server.shutdown()
        server.server_close()
    assert {path: path.read_bytes() for path in kept} == kept
