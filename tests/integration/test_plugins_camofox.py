"""The Camofox port (`plugins/camofox`) through the real host and a real session, against the camofox-browser stand-in.

What the differential against `main` cannot reach through one `hermes -z` turn is here, each as main's plugin did
it (camofox_vault.py, camofox_tools.py cleanup_task/browser_import_cookies, camofox_client.py get_session):
browser_vault fills the login form on the Camofox tab (the stand-in runs each script in a real Chromium page, as
camofox-browser runs it in Playwright) and the password never comes back in a later Camofox result; the
conversation's ephemeral Camofox session is deleted when the turn ends, but kept while someone watches
(`browser.headed`) until the conversation ends; cookie import sends only the allowed fields of a file inside the
cookies folder and refuses one outside it or over plain HTTP to a remote server; a cron job's runs share the
job's own Camofox profile with `durable_agent_identity`.
"""

import json
import os
import shutil
import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.e2e.fake_provider import requests
from tests.integration.camofox_standin import Camofox
from tests.integration.test_agent_delegation import ONE_SHOT, provider
from tests.integration.test_plugins_browser_api import PASSWORD, call, chromium, site, tool_results
from tests.integration.test_tools_browser_exec import CHROME
from tests.integration.waiting import until

from hermes.agent import Session
from hermes.tools.browser.cdp import Connection
from hermes.tools.browser.vault.store import VaultStore

SOURCE = Path(__file__).resolve().parents[2] / "plugins" / "camofox"
__all__ = ["chromium", "site"]   # the fixtures, used by name below


@pytest.fixture
def camofox(monkeypatch: pytest.MonkeyPatch) -> Iterator[Camofox]:
    server = Camofox()
    monkeypatch.setenv("CAMOFOX_URL", server.url)
    yield server
    server.close()


def install(home: Path, config: str = "") -> None:
    shutil.copytree(SOURCE, home / "plugins" / "camofox", ignore=shutil.ignore_patterns("__pycache__"))
    with (home / "config.yaml").open("a") as file:
        file.write("plugins:\n  enabled: [camofox]\n" + config)


def _run(tmp_path: Path, queue: list[dict], config: str = "", options: Any = ONE_SHOT,
         before_close: Any = None) -> tuple[list[Any], Any]:
    with provider(tmp_path, {"": queue}) as (home, environ, work, _log):
        install(home.path, config)
        with Session.open(home, environ={**environ, **_camofox_env()}, cwd=work, options=options) as session:
            session.run_turn("Browse.")
            results = tool_results(session)
            seen = before_close() if before_close is not None else None
    return results, seen


def _camofox_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k.startswith("CAMOFOX_")}


@pytest.mark.platforms("linux")
@pytest.mark.skipif(not CHROME.is_file(), reason="no Chromium here")
def test_the_vault_fills_the_camofox_tab_and_the_password_never_comes_back(
        tmp_path: Path, site: str, chromium: str, camofox: Camofox) -> None:
    connection = Connection(chromium, {}, lambda *a: None)
    target = connection.call("Target.createTarget", {"url": "about:blank"})["targetId"]
    page = connection.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
    connection.call("Page.navigate", {"url": f"{site}/login"}, session=page)

    def evaluate(expression: str) -> Any:
        reply = connection.call("Runtime.evaluate", {"expression": expression, "returnByValue": True}, session=page)
        return (reply.get("result") or {}).get("value")

    while evaluate("document.readyState") != "complete" or evaluate("location.href") != f"{site}/login":
        pass
    camofox.evaluator = evaluate
    camofox.snapshot = f'- textbox "Password" [e2]: {PASSWORD}\n- button "Go" [e3]'   # Camoufox prints field values
    queue: list[dict] = []
    try:
        with provider(tmp_path, {"": queue}) as (home, environ, work, _log):
            install(home.path)
            item = VaultStore(home.path).add("login", "Test site", {"identifier_type": "email",
                                                                    "identifier": "me@example.com",
                                                                    "password": PASSWORD}, site)
            queue += [call("browser_navigate", url=f"{site}/login"), call("browser_vault", action="fill",
                                                                         handle=item.id),
                      call("browser_snapshot"), {"text": "done"}]
            with Session.open(home, environ={**environ, "CAMOFOX_URL": camofox.url}, cwd=work,
                              options=ONE_SHOT) as session:
                session.run_turn("Sign in.")
                navigated, filled, snapshot = tool_results(session)
        on_page = evaluate("document.querySelector('[name=pw]').value")
    finally:
        connection.close()
    assert navigated["success"] is True and navigated["url"] == f"{site}/login"
    assert filled["success"] is True and filled["filled_fields"] == 2 and filled["origin"] == site, filled
    assert on_page == PASSWORD
    assert PASSWORD not in json.dumps(snapshot) and '"Go"' in snapshot["snapshot"]
    evaluated = [r["body"]["expression"] for r in camofox.calls("POST", "/evaluate")]
    assert evaluated and all(PASSWORD not in e for e in evaluated[:1])   # the inspection carries no secret


@pytest.mark.parametrize("headed", [False, True])
def test_the_camofox_session_ends_with_the_turn_unless_someone_watches(tmp_path: Path, camofox: Camofox,
                                                                       headed: bool) -> None:
    """Not watched: the ephemeral session is deleted when the turn ends, so the next turn opens a new tab. Watched
    (`browser.headed`): the next turn keeps the tab, and the session goes when the conversation ends."""
    navigate = call("browser_navigate", url="https://example.com/")
    with provider(tmp_path, {"": [navigate, {"text": "one"}, navigate, {"text": "two"}]}) as (
            home, environ, work, _log):
        install(home.path, f"browser:\n  headed: {str(headed).lower()}\n")
        with Session.open(home, environ={**environ, **_camofox_env()}, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("First.")
            if not headed:
                until(lambda: camofox.calls("DELETE"))   # turn.end is delivered off the turn's thread
            session.run_turn("Second.")
            tabs = len(camofox.calls("POST", "/tabs"))
            session.finish("closed")
        until(lambda: len(camofox.calls("DELETE")) == (2 if not headed else 1))
    assert tabs == (1 if headed else 2)
    assert [r["path"] for r in camofox.calls("POST") if r["path"].endswith("/navigate")] == (
        ["/tabs/tab-1/navigate"] if headed else [])


def test_cookie_import_sends_the_allowed_fields_of_a_file_in_the_cookies_folder(
        tmp_path: Path, camofox: Camofox, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "cookies"
    folder.mkdir()
    (folder / "site.txt").write_text("﻿# Netscape HTTP Cookie File\n"
                                     ".example.com\tTRUE\t/\tTRUE\t2000000000\tsid\tabc\tdef\n"
                                     "#HttpOnly_.other.org\tTRUE\t/\tFALSE\t0\tlogin\tyes\n"
                                     "bad line\n")
    (tmp_path / "outside.txt").write_text(".evil.com\tTRUE\t/\tTRUE\t0\tx\ty\n")
    monkeypatch.setenv("CAMOFOX_API_KEY", "bearer-123")
    config = f"browser:\n  camofox:\n    cookies_dir: {folder}\n"
    results, _ = _run(tmp_path, [call("browser_import_cookies", cookies_path="site.txt", domain_suffix="example.com"),
                                 call("browser_import_cookies", cookies_path="../outside.txt"),
                                 {"text": "done"}], config)
    imported, refused = results
    assert imported["success"] is True and imported["imported"] == 1
    (sent,) = camofox.calls("POST", "/cookies")
    assert sent["body"] == {"cookies": [{"name": "sid", "value": "abc\tdef", "domain": ".example.com", "path": "/",
                                         "expires": 2000000000, "httpOnly": False, "secure": True}]}
    assert sent["authorization"] == "Bearer bearer-123"
    assert refused == {"error": "cookies_path must be a relative path within the cookies directory",
                       "success": False}


def test_cookie_import_is_offered_only_with_the_key_and_a_safe_transport(tmp_path: Path,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """main's check_cookie_import_available: the server URL, CAMOFOX_API_KEY, and HTTPS or loopback."""
    offered = {}
    for name, url, key in (("remote-http", "http://camofox.lan:9377", "k"), ("no-key", "http://127.0.0.1:9377", ""),
                           ("loopback", "http://127.0.0.1:9377", "k"), ("https", "https://camofox.lan", "k")):
        monkeypatch.setenv("CAMOFOX_URL", url)
        monkeypatch.setenv("CAMOFOX_API_KEY", key)
        (tmp_path / name).mkdir()
        with provider(tmp_path / name, {"": [{"text": "done"}]}) as (home, environ, work, log):
            install(home.path)
            with Session.open(home, environ={**environ, **_camofox_env()}, cwd=work, options=ONE_SHOT) as session:
                session.run_turn("Hi.")
            sent = json.dumps(requests(log)[0]["body"])   # offered tools, listed in place or in the tool catalog
        offered[name] = ("browser_navigate" in sent, "browser_import_cookies" in sent)
    assert offered == {"remote-http": (True, False), "no-key": (True, False), "loopback": (True, True),
                       "https": (True, True)}


def test_a_cron_jobs_runs_share_the_jobs_own_camofox_profile(tmp_path: Path, camofox: Camofox) -> None:
    config = "browser:\n  camofox:\n    durable_agent_identity: true\n"
    options = replace(ONE_SHOT, source="cron", cron=("nightly-report", "exec-1"))
    home = tmp_path / "home"
    _run(tmp_path, [call("browser_navigate", url="https://example.com/"), {"text": "done"}], config, options)
    (created,) = camofox.calls("POST", "/tabs")
    digest = uuid.uuid5(uuid.NAMESPACE_URL,
                        f"camofox-agent:{home / 'browser_auth' / 'camofox'}:cron:nightly-report").hex[:16]
    assert created["body"]["userId"] == f"hermes_ag_{digest[:12]}"
    assert created["body"]["listItemId"] == f"agent_{digest}"
    assert not camofox.calls("DELETE")   # the job's profile outlives the run


def test_a_tab_the_server_lost_is_made_again_on_the_next_navigation(tmp_path: Path, camofox: Camofox) -> None:
    """main 08d6195bc4: a 404 for the cached tab (the server collected it, or restarted: 410 on Camofox 1.17) makes a
    new tab instead of failing every later call."""

    def restart(method: str, path: str) -> None:
        if (method, path) == ("POST", "/tabs/tab-1/navigate"):
            camofox.tabs.clear()

    camofox.before = restart
    navigate = call("browser_navigate", url="https://example.com/")
    queue = [navigate, call("browser_navigate", url="https://example.com/next"), call("browser_snapshot"),
             {"text": "done"}]
    with provider(tmp_path, {"": queue}) as (home, environ, work, _log):
        install(home.path, "browser:\n  headed: true\n")   # one session across the steps
        with Session.open(home, environ={**environ, **_camofox_env()}, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Browse.")
            first, second, snapshot = tool_results(session)
    assert first["tab_created"] is True and second["success"] is True and second["tab_created"] is True
    assert second["url"] == "https://example.com/next" and snapshot["success"] is True
    posts = [r["path"] for r in camofox.calls("POST")]
    assert posts == ["/tabs", "/tabs/tab-1/navigate", "/tabs"], posts


def test_managed_persistence_keeps_the_server_session_after_the_turn(tmp_path: Path, camofox: Camofox) -> None:
    """main 49d8c9557f: a managed (profile-scoped) identity only leaves the local map at cleanup; its Camofox
    profile and logins stay on the server."""
    navigate = call("browser_navigate", url="https://example.com/")
    with provider(tmp_path, {"": [navigate, {"text": "one"}]}) as (home, environ, work, _log):
        install(home.path, "browser:\n  camofox:\n    managed_persistence: true\n")
        with Session.open(home, environ={**environ, **_camofox_env()}, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("First.")
            session.finish("closed")
    assert camofox.calls("POST", "/tabs") and not camofox.calls("DELETE")
