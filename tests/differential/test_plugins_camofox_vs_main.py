"""The Camofox browser tools across the upgrade, against `main`: a profile with the official plugin installed
(`<profile>/plugins/camofox`, the previous plugin API, as `main`'s browser migration installs it), enabled, with
CAMOFOX_URL in its `.env`, runs one `hermes -z` turn through `main` and through this tree, where the shipped port
stands in for that folder. Each side drives its own camofox-browser stand-in (tests/integration/camofox_standin.py).

Both sides must give the model the same results (navigation, snapshot, click, type, scroll, back, press, images,
console, evaluate, vision), refuse the same navigations with the same words, send the server the same calls, send
the vision model the same request, and, with managed persistence, reach the same Camofox profile (the userId is
derived from the profile's directory: a user's saved logins survive the upgrade).

Needs a checkout of NousResearch/hermes-official-plugins (`HERMES_OFFICIAL_PLUGINS`); skipped otherwise.
"""

import json
import os
import re
import shutil
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.differential import mains_gateway, oneshot
from tests.integration.camofox_standin import Camofox

OFFICIAL = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins"))
PLUGIN = "camofox"

pytestmark = [pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine"),
              pytest.mark.skipif(not (OFFICIAL / PLUGIN / "plugin.yaml").is_file(),
                                 reason="no checkout of hermes-official-plugins (HERMES_OFFICIAL_PLUGINS)")]


def _calls(*steps: tuple[str, dict[str, Any]]) -> list[dict]:
    return [*({"tool_calls": [{"name": name, "arguments": args}]} for name, args in steps), {"text": "Done."}]


def _run(tmp_path: Path, side: str, steps: list[dict], monkeypatch: pytest.MonkeyPatch, config: str = "",
         env: str = "", shape: Callable[[Camofox], None] | None = None) -> dict[str, Any]:
    """*env*: CAMOFOX_* lines; they reach each side as process variables (both read those after `.env`). *shape*
    sets up the side's stand-in (its snapshot, an override)."""
    server = Camofox()
    if shape is not None:
        shape(server)
    for name in ("CAMOFOX_URL", "CAMOFOX_API_KEY", "CAMOFOX_USER_ID", "CAMOFOX_SESSION_KEY",
                 "CAMOFOX_ADOPT_EXISTING_TAB", "CAMOFOX_REWRITE_LOOPBACK_URLS", "CAMOFOX_LOOPBACK_HOST_ALIAS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CAMOFOX_URL", server.url)
    for line in env.splitlines():
        name, _, value = line.partition("=")
        monkeypatch.setenv(name, value)

    def prepare(work: Path) -> None:
        shutil.copytree(OFFICIAL / PLUGIN, work.parent / "home" / "plugins" / PLUGIN,
                        ignore=shutil.ignore_patterns("tests", "__pycache__", ".pytest_cache"))

    try:
        code, out, requests = oneshot.invoke(side, tmp_path, "Browse.", steps,
                                              f"plugins:\n  enabled: [{PLUGIN}]\n{config}", prepare)
    finally:
        server.close()
        if side == "main":
            mains_gateway.stop(tmp_path / side / "home")
    assert code == 0, (side, out[-3000:])
    results = [m["content"] for m in requests[-1]["messages"] if m["role"] == "tool"]
    side_requests = [r for r in requests if not r.get("tools")]
    return {"results": _unwrap(results), "server": server.requests, "side": side_requests,
            "home": tmp_path / side / "home"}


def _unwrap(results: list[Any]) -> list[Any]:
    """A tool result as the tool returned it: a browser tool's data boundary (this tree's) taken off, and the
    host's tool-loop note after the JSON (a repeated failure; core's guard, not the plugin's) kept apart as
    `{"result": ..., "note": ...}` so both sides' notes are still compared."""
    out = []
    for result in results:
        if isinstance(result, str) and result.startswith("<untrusted_tool_result"):
            result = result.removesuffix("</untrusted_tool_result>").partition(">")[2].strip().partition("\n\n")[2]
        if isinstance(result, str) and result.startswith("{"):
            value, end = json.JSONDecoder().raw_decode(result)
            note = result[end:].strip()
            result = {"result": value, "note": note} if note else value
        out.append(result)
    return out


_USER = re.compile(r"hermes_(?:ag_)?[0-9a-f]{10,12}")


def _same_shape(value: Any) -> Any:
    """Ports, tab numbers and per-run user ids (derived from each side's own profile path) as placeholders."""
    text = json.dumps(value, sort_keys=True)
    text = re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:$PORT", text)
    text = _USER.sub("hermes_$USER", text)
    text = re.sub(r"task_[0-9a-zA-Z_-]{1,16}", "task_$TASK", text)
    text = re.sub(r"browser_screenshot_[0-9a-f]{8}\.png", "browser_screenshot_$ID.png", text)
    text = text.replace("/main/home", "/$SIDE/home").replace("/ours/home", "/$SIDE/home")
    return json.loads(text)


STEPS = _calls(
    ("browser_navigate", {"url": "https://example.com/start"}),
    ("browser_snapshot", {}),
    ("browser_click", {"ref": "@e2"}),
    ("browser_type", {"ref": "@e1", "text": "hello world"}),
    ("browser_type", {"ref": "@e1", "text": "sk-ant-api03-" + "Q" * 40}),   # shown masked (main's 6c58878e7d)
    ("browser_scroll", {"direction": "down"}),
    ("browser_back", {}),
    ("browser_press", {"key": "Enter"}),
    ("browser_get_images", {}),
    ("browser_console", {}),
    ("browser_console", {"expression": "document.title"}),
    ("browser_vision", {"question": "What is on the page?"}),
    ("browser_navigate", {"url": "http://169.254.169.254/latest/meta-data"}),
    ("browser_navigate", {"url": "https://ads.blocked.example/x"}),
)
BLOCKLIST = "security:\n  website_blocklist:\n    enabled: true\n    domains: ['*.blocked.example']\n"


def test_the_browser_tools_answer_and_call_the_server_as_on_main(tmp_path: Path,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    config = BLOCKLIST + "auxiliary:\n  vision:\n    temperature: 0.4\n"
    main = _run(tmp_path, "main", STEPS, monkeypatch, config)
    ours = _run(tmp_path, "ours", STEPS, monkeypatch, config)
    assert len(main["results"]) == 14
    assert "Q" * 40 not in json.dumps(main["results"][4]) and main["results"][4]["success"] is True
    for index, (theirs, mine) in enumerate(zip(_same_shape(main["results"]), _same_shape(ours["results"]),
                                               strict=True)):
        assert mine == theirs, (index, STEPS[index]["tool_calls"][0]["name"])
    assert main["results"][0]["success"] is True and "Example Domain" in main["results"][0]["snapshot"]
    assert main["results"][12]["error"] == "Blocked: URL targets a cloud metadata endpoint"
    assert main["results"][13]["blocked_by_policy"]["rule"] == "*.blocked.example"
    calls = [(r["method"], r["path"], r["body"]) for r in main["server"]]
    assert _same_shape([(r["method"], r["path"], r["body"]) for r in ours["server"]]) == _same_shape(calls)
    vision = [r for r in main["side"] if "Analyze this browser screenshot" in json.dumps(r)]
    ours_vision = [r for r in ours["side"] if "Analyze this browser screenshot" in json.dumps(r)]
    assert len(vision) == 1 and len(ours_vision) == 1
    assert ours_vision[0]["messages"] == vision[0]["messages"] and ours_vision[0]["temperature"] == 0.4


def test_managed_persistence_reaches_the_same_camofox_profile_after_the_upgrade(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The userId is derived from the profile's directory (`<home>/browser_auth/camofox`): each side's equals main's
    derivation for its own home, so the same home reaches the same Camofox profile and a user's saved logins stay."""
    config = "browser:\n  camofox:\n    managed_persistence: true\n"
    steps = _calls(("browser_navigate", {"url": "https://example.com/"}))
    for side in ("main", "ours"):
        run = _run(tmp_path, side, steps, monkeypatch, config)
        users = {r["body"]["userId"] for r in run["server"] if r["method"] == "POST" and r["path"] == "/tabs"}
        root = str(run["home"] / "browser_auth" / "camofox")
        assert users == {f"hermes_{uuid.uuid5(uuid.NAMESPACE_URL, f'camofox-user:{root}').hex[:10]}"}, side


@pytest.mark.parametrize(("env", "config", "made"), [
    ("CAMOFOX_USER_ID=from-env\nCAMOFOX_SESSION_KEY=key-env\n", "browser:\n  camofox:\n    user_id: from-config\n",
     ("from-env", "key-env", "http://localhost:8123/app")),
    ("", "browser:\n  camofox:\n    user_id: from-config\n    session_key: key-config\n",
     ("from-config", "key-config", "http://localhost:8123/app")),
    ("CAMOFOX_REWRITE_LOOPBACK_URLS=maybe\n", "browser:\n  camofox:\n    rewrite_loopback_urls: true\n"
                                               "    loopback_host_alias: docker.host\n",
     ("hermes_$USER", "task_$TASK", "http://docker.host:8123/app")),
])
def test_settings_are_read_where_main_read_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: str,
                                               config: str, made: tuple[str, str, str]) -> None:
    steps = _calls(("browser_navigate", {"url": "http://localhost:8123/app"}))
    main = _run(tmp_path, "main", steps, monkeypatch, config, env)
    ours = _run(tmp_path, "ours", steps, monkeypatch, config, env)
    assert _same_shape(ours["results"]) == _same_shape(main["results"])
    created = [(r["body"]["userId"], r["body"]["listItemId"], r["body"]["url"])
               for side in (main, ours) for r in side["server"] if r["method"] == "POST" and r["path"] == "/tabs"]
    assert _same_shape(created[0]) == _same_shape(created[1]) == list(made), created  # an ephemeral id is per run


LONG = "\n".join(f'- link "Item number {i} with a long label to fill the line" [e{i}]' for i in range(400))


def _long(server: Camofox) -> None:
    server.snapshot = LONG


def _no_evaluate(server: Camofox) -> None:
    server.overrides[("POST", "/tabs/tab-1/evaluate")] = (404, {"error": "Cannot POST /tabs/tab-1/evaluate"})


def _blank(server: Camofox) -> None:
    server.overrides[("POST", "/tabs")] = (200, {"tabId": "tab-1", "url": "about:blank"})


def _blocked(server: Camofox) -> None:
    server.overrides[("POST", "/tabs")] = (200, {"tabId": "tab-1", "url": "https://www.google.com/sorry",
                                                 "ok": False, "googleBlocked": True})


def _down(server: Camofox) -> None:
    server.close()


def _vnc(server: Camofox) -> None:
    server.health = {"ok": True, "vncPort": 5901}


@pytest.mark.parametrize(("name", "steps", "config", "shape"), [
    ("cut snapshot", _calls(("browser_navigate", {"url": "https://example.com/"}), ("browser_snapshot", {})),
     "browser:\n  snapshot_threshold: 2000\n", _long),
    ("restricted evaluate", _calls(("browser_navigate", {"url": "https://example.com/"}),
                                   *(("browser_console", {"expression": e}) for e in (
                                       "document.cookie", 'document["coo" + "kie"]', "fetch('/x')",
                                       "`coo${1}kie`", "localStorage.getItem('a')", "document.title",
                                       "navigator.sendBeacon('/b')", "'\\x63ookie'"))),
     # main's tool-loop warning (core's guard; the rewrite has none yet) would follow the third refusal
     "browser:\n  restrict_evaluate: true\ntool_loop_guardrails:\n  warnings_enabled: false\n", None),
    ("unsafe allowed", _calls(("browser_navigate", {"url": "https://example.com/"}),
                              ("browser_console", {"expression": "document.cookie"})),
     "browser:\n  restrict_evaluate: true\n  allow_unsafe_evaluate: true\n", None),
    ("no evaluate route", _calls(("browser_navigate", {"url": "https://example.com/"}),
                                 ("browser_console", {"expression": "1 + 1"})), "", _no_evaluate),
    ("no tab yet", _calls(("browser_snapshot", {}), ("browser_click", {"ref": "e1"}), ("browser_console",
                                                                                        {"expression": "1"}),
                          ("browser_vision", {"question": "what?"}), ("browser_get_images", {})), "", None),
    ("blank after navigation", _calls(("browser_navigate", {"url": "https://example.com/"})), "", _blank),
    ("search engine block", _calls(("browser_navigate", {"url": "https://www.google.com/search?q=x"})), "",
     _blocked),
    ("server down", _calls(("browser_navigate", {"url": "https://example.com/"})), "", _down),
    ("vnc", _calls(("browser_navigate", {"url": "https://example.com/"})), "", _vnc),
])
def test_edges_answer_as_on_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, steps: list[dict],
                                 config: str, shape: Callable[[Camofox], None] | None) -> None:
    main = _run(tmp_path, "main", steps, monkeypatch, config, shape=shape)
    ours = _run(tmp_path, "ours", steps, monkeypatch, config, shape=shape)
    assert _same_shape(ours["results"]) == _same_shape(main["results"]), name
    assert len(main["results"]) == len(steps) - 1, name          # every call reached the plugin's tool on main
    assert all(isinstance(r, dict) and ("success" in r or "error" in r) for r in main["results"]), main["results"]
    if name == "cut snapshot":
        assert "more lines truncated" in main["results"][1]["snapshot"]
        shown = re.findall(r'read_file path="([^"]+)"', ours["results"][1]["snapshot"])   # as main: $HERMES_HOME/..
        stored = [Path(p.replace("$HERMES_HOME", str(ours["home"]))) for p in shown]
        assert stored and stored[0].is_file() and stored[0].read_text().count("Item number") == 400
