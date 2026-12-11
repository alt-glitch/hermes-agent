"""browser_cdp and browser_dialog against a real Chromium reached through `browser.cdp_url`: raw calls
run and come back masked, the private-address and metadata floors refuse with `main`'s words, and a
page's `confirm()` waits for the model's answer under `must_respond` (or is answered by the policy, or
dismissed by the watchdog)."""
from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_tools_browser_exec import CHROME, LEAN, _ctx

from hermes.tools.browser import browser_cdp, browser_dialog, browser_exec
from hermes.tools.registry.types import ToolContext

pytestmark = [pytest.mark.platforms("linux"), pytest.mark.skipif(not CHROME.is_file(), reason="no Chromium here")]
CONFIRM_PAGE = "data:text/html,<title>dialogs</title><p>x</p>"


@pytest.fixture
def chrome(tmp_path: Path) -> Iterator[str]:
    profile = tmp_path / "user-browser"
    profile.mkdir()
    proc = subprocess.Popen([str(CHROME), "--remote-debugging-port=0", f"--user-data-dir={profile}", "--headless=new",
                             "--single-process", "--no-zygote", "--disable-gpu", "--no-sandbox", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.monotonic() + 30
    while not (profile / "DevToolsActivePort").is_file() and time.monotonic() < deadline:
        time.sleep(0.1)
    port = (profile / "DevToolsActivePort").read_text().splitlines()[0]
    yield f"http://127.0.0.1:{port}"
    proc.kill()
    proc.wait()


def _cdp(ctx: ToolContext, method: str, **extra: Any) -> dict[str, Any]:
    return json.loads(browser_cdp({"method": method, **extra}, ctx))


def test_raw_calls_reach_the_browser(tmp_path: Path, chrome: str) -> None:
    guarded = _ctx(tmp_path, LEAN + f"  cdp_url: {chrome}\n")
    blank = next(t for t in _cdp(guarded, "Target.getTargets")["result"]["targetInfos"] if t["type"] == "page")
    assert _cdp(guarded, "Runtime.evaluate", target_id=blank["targetId"], params={"expression": "1"})["error"] == (
        "Blocked: page URL targets a private or internal address (about:blank). Raw CDP method 'Runtime.evaluate' "
        "could expose private page content or state.")      # a page that is not verifiably public
    (tmp_path / "open").mkdir()
    ctx = _ctx(tmp_path / "open", LEAN + f"  cdp_url: {chrome}\n  allow_private_urls: true\n")
    targets = _cdp(ctx, "Target.getTargets")
    assert targets["success"] and targets["method"] == "Target.getTargets"
    page = next(t for t in targets["result"]["targetInfos"] if t["type"] == "page")
    token = "ghp_" + "A1b2C3d4E5" * 4
    value = _cdp(ctx, "Runtime.evaluate", target_id=page["targetId"],
                 params={"expression": f"'token ' + '{token}'", "returnByValue": True})
    assert value["target_id"] == page["targetId"]
    assert token not in json.dumps(value) and value["result"]["result"]["value"].startswith("token ")
    shot = _cdp(ctx, "Page.captureScreenshot", target_id=page["targetId"])
    assert shot["result"]["data"].startswith("iVBORw0KGgo")      # binary stays byte-identical
    assert _cdp(ctx, "No.suchMethod")["error"].startswith("CDP error:")


def test_the_floors(tmp_path: Path, chrome: str) -> None:
    ctx = _ctx(tmp_path, LEAN + f"  cdp_url: {chrome}\n")
    assert _cdp(ctx, "Page.navigate", params={"url": "http://10.0.0.1/"})["error"] == (
        "Blocked: CDP Page.navigate target is a private or internal address (http://10.0.0.1/).")
    assert _cdp(ctx, "Target.createTarget", params={"url": "http://[::ffff:0:127.0.0.1]/"})["error"] == (
        "Blocked: CDP Target.createTarget url is a private or internal address (http://[::ffff:0:127.0.0.1]/).")
    assert _cdp(ctx, "Runtime.evaluate", params={"expression": "fetch('http://192.168.1.1/x')"})["error"] == (
        "Blocked: CDP Runtime.evaluate expression targets a private or internal address (http://192.168.1.1/x).")
    assert _cdp(ctx, "Network.loadNetworkResource", params={"url": "//169.254.169.254/latest"})["error"] == (
        "Blocked: CDP Network.loadNetworkResource targets a cloud metadata endpoint (//169.254.169.254/latest).")
    assert _cdp(ctx, "Target.createTarget", params={"url": "about:blank"})["success"]
    (tmp_path / "x").mkdir()
    allowed = _ctx(tmp_path / "x", LEAN + f"  cdp_url: {chrome}\n  allow_private_urls: true\n")
    assert _cdp(allowed, "Network.loadNetworkResource", params={"url": "http://169.254.169.254/"})["error"].startswith(
        "Blocked: CDP Network.loadNetworkResource targets a cloud metadata endpoint")


def test_no_endpoint_and_no_supervisor(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    assert _cdp(ctx, "Target.getTargets")["error"].startswith("No CDP endpoint is available.")
    assert json.loads(browser_dialog({"action": "accept"}, ctx)) == {"success": False, "error": (
        "No CDP supervisor is attached to this task: no browser session has been started yet. Call browser_exec "
        "or /browser connect first.")}


def _open_confirm(ctx: ToolContext) -> None:
    code = (f"new_tab({CONFIRM_PAGE!r})\nwait_for_load()\n"
            "js(\"setTimeout(() => { window.answer = confirm('Proceed?'); }, 300)\")\nprint('armed')")
    assert "armed" in json.loads(browser_exec({"code": code}, ctx))["output"]


def _answer(ctx: ToolContext) -> Any:
    code = "import json\nprint(json.dumps(js('window.answer')))"
    return json.loads(browser_exec({"code": code}, ctx))["output"].strip()


def test_must_respond_waits_for_the_model(tmp_path: Path, chrome: str) -> None:
    ctx = _ctx(tmp_path, LEAN + f"  cdp_url: {chrome}\n")
    try:
        _open_confirm(ctx)
        deadline = time.monotonic() + 10
        while (reply := json.loads(browser_dialog({"action": "accept"}, ctx)))["success"] is False \
                and time.monotonic() < deadline:
            assert reply["error"] == "no dialog is currently open"
            time.sleep(0.2)
        assert reply["success"] and reply["action"] == "accept"
        assert reply["dialog"]["type"] == "confirm" and reply["dialog"]["message"] == "Proceed?"
        assert _answer(ctx) == "true"
        assert json.loads(browser_dialog({"action": "dismiss"}, ctx)) == {
            "success": False, "error": "no dialog is currently open"}
    finally:
        ctx.state.close()


@pytest.mark.parametrize(("policy", "answer"), [("auto_dismiss", "false"), ("auto_accept", "true")])
def test_auto_policies(tmp_path: Path, chrome: str, policy: str, answer: str) -> None:
    ctx = _ctx(tmp_path, LEAN + f"  cdp_url: {chrome}\n  dialog_policy: {policy}\n")
    try:
        _open_confirm(ctx)
        time.sleep(1.0)
        assert _answer(ctx) == answer
    finally:
        ctx.state.close()


def test_the_watchdog_dismisses_an_unanswered_dialog(tmp_path: Path, chrome: str) -> None:
    ctx = _ctx(tmp_path, LEAN + f"  cdp_url: {chrome}\n  dialog_timeout_s: 1\n")
    try:
        _open_confirm(ctx)
        time.sleep(2.5)
        assert _answer(ctx) == "false"
        assert json.loads(browser_dialog({"action": "accept"}, ctx))["error"] == "no dialog is currently open"
    finally:
        ctx.state.close()
