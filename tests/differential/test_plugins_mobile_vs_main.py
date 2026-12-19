"""The mobile connector against `main`, with a scripted phone (mobile_phone.STEPS): pairing, device registration,
a request the agent's device tool queues, the phone claiming and answering it, the answer read back, and every
refusal on the way.

`main` side: its catalog plugin (hermes-official-plugins `hermes-mobile-app-connector` 2.0.3, the tree `main`
installs by default) with its dashboard routes on a FastAPI app and its tools called as its agent calls them
(main_mobile.py, under b.sh). This tree: a profile `main` left with that plugin installed and enabled, so the
shipped port stands in for it; the real `hermes gateway run` serves the routes on its listener (the phone sends the
gateway's session token) and each tool step is a real `hermes -z` turn whose scripted model calls the tool. The two
transcripts must be equal, and the files `main` keeps (pairing.json, bridge.db) are where `main` keeps them.
"""

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import fake_provider

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "integration"))
from mobile_phone import STEPS, TASK, jobs, play  # noqa: E402
from platform_world import HERMES, free_port, log_says  # noqa: E402

PLUGIN = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins")
              ) / "hermes-mobile-app-connector"
KEY = "gateway-key-0123456789abcdef"
pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(not os.environ.get("HERMES_BASELINE"), reason="HERMES_BASELINE is not set"),
              pytest.mark.skipif(not (PLUGIN / "plugin.yaml").is_file(),
                                 reason="no checkout of hermes-official-plugins (HERMES_OFFICIAL_PLUGINS)")]


def _main(tmp_path: Path) -> list[dict[str, Any]]:
    home, steps, out = tmp_path / "main-home", tmp_path / "steps.json", tmp_path / "main.json"
    home.mkdir()
    steps.write_text(json.dumps(STEPS))
    prefix = os.environ["HERMES_BASELINE"].split()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHONPATH"))}
    env.update(BENCH_HOME=str(home), HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(tmp_path / "rt"))
    done = subprocess.run([*prefix, str(HERE / "main_mobile.py"), str(PLUGIN), str(home), str(steps), str(out)],
                          env=env, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    return json.loads(out.read_text())


def _ours(tmp_path: Path) -> tuple[list[dict[str, Any]], Path]:
    root, port = tmp_path / "hermes", free_port()
    root.mkdir()
    shutil.copytree(PLUGIN, root / "plugins" / "hermes-mobile-app-connector",
                    ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (root / ".env").write_text(f"API_SERVER_KEY={KEY}\nAPI_SERVER_PORT={port}\nOPENAI_API_KEY=sk-fake\n")
    config = "plugins:\n  enabled: [hermes-mobile-app-connector]\n"
    (root / "config.yaml").write_text(config)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "API_SERVER"))}
    env |= {"HERMES_HOME": str(root), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC",
            "HOME": str(tmp_path)}
    gateway = subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}/api/plugins/hermes-mobile-app-connector"

    def http(method: str, path: str, headers: dict[str, str], body: bytes | None) -> tuple[int, Any]:
        request = urllib.request.Request(base + path, data=body, method=method,
                                         headers={**headers, "X-Hermes-Session-Token": KEY})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def tool(name: str, args: dict[str, Any]) -> Any:
        log = tmp_path / f"model-{name}.jsonl"
        model = fake_provider.serve([{"tool_calls": [{"name": name, "arguments": args}]}, {"text": "Done."}], log)
        try:
            (root / "config.yaml").write_text(config + "model:\n  provider: custom\n  default: fake\n"
                                              f"  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n")
            turn = subprocess.run([HERMES, "-z", TASK], env=env, cwd=tmp_path, capture_output=True,
                                  text=True, timeout=180, check=False)
        finally:
            model.shutdown()
            model.server_close()
        assert turn.returncode == 0, turn.stderr
        sent = [json.loads(line)["body"] for line in log.read_text().splitlines()]
        return json.loads(next(m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"))

    try:
        log_says(root, "API server listening", timeout=40)
        names: dict[str, str] = {}
        out = play(STEPS, http, tool, names)
        return [*out, {"jobs": jobs(root / "cron" / "jobs.json", names)}], root
    finally:
        gateway.terminate()
        gateway.wait(timeout=30)


def test_a_phone_pairs_registers_and_answers_as_with_main(tmp_path: Path) -> None:
    main = _main(tmp_path)
    ours, root = _ours(tmp_path)
    for theirs, mine in zip(main, ours, strict=True):
        assert mine == theirs
    # The location request the phone answered late: the tool promised a follow-up, and answering it scheduled one.
    location = next(step["answer"] for step in main if step.get("tool") == "mobile_location")
    assert location["followup"].startswith("A one-shot Hermes reply will be scheduled")
    [job] = main[-1]["jobs"]
    assert (job["deliver"], job["enabled_toolsets"], job["repeat"]) == ("push", ["mobile_device"],
                                                                         {"times": 1, "completed": 0})
    assert job["name"].startswith("hermes-mobile-device-access-") and "Original request: \"Ask the phone.\"" in job[
        "prompt"]
    assert (root / "plugin-data" / "hermes-mobile-device-access" / "bridge.db").is_file()
    assert (root / "plugin-data" / "hermes-mobile-push" / "preview_key").is_file()
    assert not (root / "plugin-data" / "hermes-mobile-push" / "pairing.json").exists()  # removed by DELETE /pair
    assert (root / "plugins" / "hermes-mobile-app-connector" / "plugin.yaml").is_file()  # main's tree left alone
