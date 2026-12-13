"""Real-profile browsing (`browser.use_real_profile`) end to end on Linux: a user whose default browser is
Chromium (xdg-settings answers `chromium.desktop`, `chromium` on PATH is the pm store's Chromium) and whose
profile already holds a site's login cookie. browser_exec then browses signed in, on a snapshot under
`<home>/browser-profile/chromium` that only the owner can read, with the user's own profile left as it was;
consent off stops that browser and deletes the snapshot; a profile that cannot load gives a fresh browser and
`main`'s note, once. `main`'s browser/session_real_profile.py and hermes_cli/browser_connect.py.
"""

import json
import os
import signal
import stat
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.integration import chromium_user
from tests.integration.chromium_user import CHROME, COOKIE, RUNTIME
from tests.integration.own_store import own_store
from tests.integration.standin_http import StandIn
from tests.integration.waiting import until

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.browser import browser_exec
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = [pytest.mark.platforms("linux"),
              pytest.mark.skipif(not CHROME.is_file(), reason="no Chromium in the pm store on this machine")]


@pytest.fixture
def site() -> Iterator[str]:
    with chromium_user.site() as url:
        yield url


def _ctx(tmp: Path, env: dict[str, str], config: str) -> ToolContext:
    home, work = tmp / "home", tmp / "work"
    home.mkdir(exist_ok=True)
    work.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(config, encoding="utf-8")
    environ = {**env, "HERMES_HOME": str(home),
               "HERMES_RUNTIME_DIR": str(own_store(tmp, "chromium", RUNTIME / "chromium-1254"))}
    return ToolContext(home=Home.at(home), cwd=work, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="it-real-profile", platform="cli", state=ConversationState())


def _exec(ctx: ToolContext, code: str, **extra: Any) -> dict[str, Any]:
    outcome = browser_exec({"code": code, **extra}, ctx)
    assert isinstance(outcome, str), outcome
    return json.loads(outcome)


def _whoami(ctx: ToolContext, site: str) -> dict[str, Any]:
    return _exec(ctx, f"new_tab({site + '/whoami'!r})\nwait_for_load()\nprint(js('document.body.textContent'))")


def _browsers_on(folder: Path) -> list[int]:
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if f"--user-data-dir={folder}".encode() in Path(f"/proc/{pid}/cmdline").read_bytes():
                found.append(int(pid))
        except OSError:
            continue
    return found


def _main_process(folder: Path) -> list[int]:
    """The browser process itself (its renderers and helpers carry `--type=`)."""
    return [pid for pid in _browsers_on(folder) if b"--type=" not in Path(f"/proc/{pid}/cmdline").read_bytes()]


def _tree(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_a_consented_profile_browses_signed_in_on_an_owner_only_copy(tmp_path: Path, site: str) -> None:
    env = chromium_user.user(tmp_path, site)
    profile = tmp_path / "config" / "chromium"
    before = _tree(profile)
    ctx = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n")
    copy = tmp_path / "home" / "browser-profile" / "chromium"
    try:
        result = _whoami(ctx, site)
        assert result["success"] is True, result
        assert result["output"].strip() == COOKIE and "real_profile_unavailable" not in result
        assert _browsers_on(copy) and not _browsers_on(profile)        # the copy runs, the user's profile does not
        assert (copy / ".hermes-snapshot-complete").read_text() == "Default"
        # The copies of the user's cookies and logins are owner-only (main's #96729), and so are their folders.
        for path in (copy.parent, copy, copy / "Default" / "Cookies", copy / "Local State"):
            assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0, path
        assert json.loads((copy / "Local State").read_text())["profile"]["last_used"] == "Default"
        assert _tree(profile) == before                                  # nothing written into the user's profile
    finally:
        ctx.state.close()
    until(lambda: not _browsers_on(copy), timeout=10, interval=0.1, why=lambda: _browsers_on(copy))


def test_consent_off_stops_that_browser_and_deletes_the_copies(tmp_path: Path, site: str) -> None:
    env = chromium_user.user(tmp_path, site)
    ctx = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n")
    copy = tmp_path / "home" / "browser-profile" / "chromium"
    try:
        assert _whoami(ctx, site)["output"].strip() == COOKIE
        off = _ctx(tmp_path, env, "browser:\n  use_real_profile: false\n")
        try:
            result = _whoami(off, site)
            assert result["output"].strip() == "no cookie" and "real_profile_unavailable" not in result, result
            assert not (tmp_path / "home" / "browser-profile").exists()
            until(lambda: not _browsers_on(copy), timeout=10, interval=0.1, why=lambda: _browsers_on(copy))
        finally:
            off.state.close()
    finally:
        ctx.state.close()


@pytest.mark.parametrize(("default", "config", "reason"), [
    ("firefox.desktop", "", "browser.use_real_profile is on, but your default browser is not a supported Chromium "
     "browser (Chrome, Edge, Brave, Brave Origin, Chromium). Real-profile browsing requires a Chromium default; set "
     "one or turn the toggle off."),
    ("google-chrome-beta.desktop", "", "browser.use_real_profile is on, but your default browser is a pre-release "
     "Chromium channel (Beta / Dev / Canary), which real-profile browsing does not support. Set your default to a "
     "stable Chrome / Edge / Brave / Brave Origin / Chromium, or turn the toggle off."),
    ("chromium.desktop", "  real_profile_pin: Profile 9\n", "browser.use_real_profile is on, but "
     "browser.real_profile_pin is set to 'Profile 9' but that profile directory does not exist under {src!r}. "
     "Profile directories are named like 'Default' or 'Profile 2' — list them with: ls {src!r}. Fix the pin, or "
     "remove it to fall back to the last-used profile."),
])
def test_a_profile_that_cannot_load_gives_a_fresh_browser_and_says_why_once(
        tmp_path: Path, site: str, default: str, config: str, reason: str) -> None:
    env = chromium_user.user(tmp_path, site, default)
    ctx = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n" + config)
    try:
        first = _whoami(ctx, site)
        src = str(tmp_path / "config" / "chromium")
        assert first["output"].strip() == "no cookie", first
        assert first["real_profile_unavailable"] == (
            reason.format(src=src) + " Using a fresh browser without the user's logins for this session instead; "
            "tell the user if the task needs their accounts.")
        assert "real_profile_unavailable" not in _whoami(ctx, site)           # said once, on the first result
        assert not (tmp_path / "home" / "browser-profile" / "chromium" / ".hermes-snapshot-complete").exists()
    finally:
        ctx.state.close()


def test_two_conversations_of_one_profile_share_one_browser(tmp_path: Path, site: str) -> None:
    env = chromium_user.user(tmp_path, site)
    first = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n")
    second = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n")
    copy = tmp_path / "home" / "browser-profile" / "chromium"
    try:
        assert _whoami(first, site)["output"].strip() == COOKIE
        browser = _main_process(copy)
        assert _whoami(second, site)["output"].strip() == COOKIE
        assert _main_process(copy) == browser
        first.state.close()
        assert _whoami(second, site)["output"].strip() == COOKIE           # the other conversation keeps it
    finally:
        first.state.close()
        second.state.close()
    until(lambda: not _browsers_on(copy), timeout=10, interval=0.1, why=lambda: _browsers_on(copy))


def test_the_desktops_export_attaches_to_the_browser_a_conversation_holds(tmp_path: Path, site: str) -> None:
    """main's launcher attaches a second process to the live copy-browser and never re-snapshots under it."""
    env = chromium_user.user(tmp_path, site)
    ctx = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n")
    copy = tmp_path / "home" / "browser-profile" / "chromium"
    try:
        assert _whoami(ctx, site)["output"].strip() == COOKIE
        browser = _main_process(copy)
        marker = (copy / ".hermes-snapshot-complete").stat()
        done = subprocess.run([str(Path(sys.executable).parent / "hermes"), "browser", "export-signins", "--json"],
                              env=dict(ctx.environ), cwd=tmp_path, capture_output=True, text=True, timeout=120,
                              check=False)
        assert done.returncode == 0, done.stderr
        answer = json.loads(done.stdout)
        assert answer["status"] == "ok" and [f"{c['name']}={c['value']}" for c in answer["cookies"]] == [COOKIE]
        assert _main_process(copy) == browser                       # the same browser, still running
        assert (copy / ".hermes-snapshot-complete").stat().st_mtime_ns == marker.st_mtime_ns   # no new snapshot
        assert _whoami(ctx, site)["output"].strip() == COOKIE
    finally:
        ctx.state.close()
    until(lambda: not _browsers_on(copy), timeout=10, interval=0.1, why=lambda: _browsers_on(copy))


def test_a_copy_left_by_a_killed_hermes_is_taken_over(tmp_path: Path, site: str) -> None:
    env = chromium_user.user(tmp_path, site)
    copy = tmp_path / "home" / "browser-profile" / "chromium"
    first = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n")
    try:
        assert _whoami(first, site)["output"].strip() == COOKIE
        endpoint, lock = (copy / "DevToolsActivePort").read_text(), os.readlink(copy / "SingletonLock")
        for pid in _browsers_on(copy):            # the browser dies with its Hermes
            os.kill(pid, signal.SIGKILL)
        until(lambda: not _browsers_on(copy), timeout=10, interval=0.1, why=lambda: _browsers_on(copy))
    finally:
        first.state.close()
    # A killed Hermes never cleans up: the dead browser's endpoint file and singleton lock stay in the copy.
    (copy / "DevToolsActivePort").write_text(endpoint)
    (copy / "SingletonLock").unlink(missing_ok=True)
    (copy / "SingletonLock").symlink_to(lock)
    again = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n")
    try:
        result = _whoami(again, site)
        assert result["output"].strip() == COOKIE and "real_profile_unavailable" not in result, result
    finally:
        again.state.close()


def test_local_under_a_cloud_provider_is_the_users_browser_and_a_failure_stays_local(tmp_path: Path, site: str) -> None:
    """main's `local=true`: the real profile even under a cloud backend; a profile that cannot load runs on the
    fresh local sidecar (never the vendor) and the route stays there."""
    env = chromium_user.user(tmp_path, site)
    with StandIn({}) as vendor:
        cloud = {"BROWSERBASE_API_KEY": "bb_live_KEY", "BROWSERBASE_PROJECT_ID": "proj-9",
                 "BROWSERBASE_BASE_URL": vendor.base("https://api.browserbase.com")}
        ctx = _ctx(tmp_path, env | cloud, "browser:\n  use_real_profile: true\n  cloud_provider: browserbase\n")
        try:
            result = _whoami_local(ctx, site)
            assert result["output"].strip() == COOKIE and "real_profile_unavailable" not in result, result
        finally:
            ctx.state.close()
        broken = _ctx(tmp_path, env | cloud | {"PATH": str(tmp_path / "nobin") + ":" + os.environ["PATH"]},
                      "browser:\n  use_real_profile: true\n  cloud_provider: browserbase\n")
        (tmp_path / "nobin").mkdir()
        (tmp_path / "nobin" / "xdg-settings").write_text("#!/bin/sh\necho firefox.desktop\n")
        (tmp_path / "nobin" / "xdg-settings").chmod(0o755)
        try:
            first = _whoami_local(broken, site)
            assert first["output"].strip() == "no cookie" and "not a supported Chromium" in first[
                "real_profile_unavailable"], first
            second = _whoami_local(broken, site)
            assert second["output"].strip() == "no cookie" and "real_profile_unavailable" not in second
        finally:
            broken.state.close()
        assert vendor.requests == []                  # the vendor's browser was never asked for


def _whoami_local(ctx: ToolContext, site: str) -> dict[str, Any]:
    return _exec(ctx, f"new_tab({site + '/whoami'!r})\nwait_for_load()\nprint(js('document.body.textContent'))",
                 local=True)
