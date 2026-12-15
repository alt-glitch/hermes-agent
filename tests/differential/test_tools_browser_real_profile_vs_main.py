"""`hermes browser close-profile` and `hermes browser export-signins`, differential: the same user's machine
(tests/integration/chromium_user.py: Chromium as the default browser, its profile signed in to a local site)
under `main` (b.sh) and under this build, in turn, each with its own home.

Compared: exit status, stdout and stderr exactly; for export-signins the cookie rows the Desktop would import
(name, value, domain, path, flags; `expires` is a time and is compared as present or not); for close-profile that
the browser holding the profile is gone afterwards. `main`'s hermes_cli/subcommands/browser.py,
browser_connect.close_browser_holding_profile and browser_preview_signins.export_signins.
"""

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from main_tree import environment, hermes, launcher, requires_main
from tests.integration import chromium_user
from tests.integration.chromium_user import CHROME, COOKIE
from tests.integration.own_store import own_store
from tests.integration.waiting import until

pytestmark = [requires_main, pytest.mark.platforms("linux"),
              pytest.mark.skipif(not CHROME.is_file(), reason="no Chromium in the pm store on this machine")]
NEW = Path(sys.executable).parent / "hermes"


@pytest.fixture
def site() -> Iterator[str]:
    with chromium_user.site() as url:
        yield url


def _run(main: bool, tmp: Path, env: dict[str, str], config: str, *args: str) -> tuple[int, str, str]:
    home = tmp / ("main-home" if main else "new-home")
    home.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(config)
    if main:
        # b.sh loads baseline.env (its PATH); the user's PATH goes back in front through env.
        base = environment()
        argv = [str(launcher()), "/usr/bin/env", f"PATH={env['PATH'].split(':')[0]}:{base['PATH']}",
                f"HOME={env['HOME']}", f"XDG_CONFIG_HOME={env['XDG_CONFIG_HOME']}", str(hermes()), *args]
        child = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"BENCH_HOME": str(home)}
    else:
        argv = [str(NEW), *args]
        child = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | env | {
            "HERMES_HOME": str(home),
            "HERMES_RUNTIME_DIR": str(own_store(tmp, "chromium", chromium_user.RUNTIME / "chromium-1254"))}
    done = subprocess.run(argv, env=child, cwd=tmp, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=180, check=False)
    return done.returncode, done.stdout, done.stderr


def _both(tmp: Path, env: dict[str, str], config: str, *args: str) -> tuple[tuple[int, str, str], ...]:
    return _run(True, tmp, env, config, *args), _run(False, tmp, env, config, *args)


def _rows(out: str) -> dict[str, object]:
    answer = json.loads(out)
    cookies = answer.pop("cookies", None)
    if cookies is not None:
        answer["cookies"] = sorted(({**c, "expires": "expires" in c} for c in cookies), key=json.dumps)
    return answer


@pytest.mark.parametrize(("default", "config"), [
    ("chromium.desktop", "browser:\n  use_real_profile: true\n"),
    ("chromium.desktop", "browser:\n  use_real_profile: false\n"),
    ("firefox.desktop", "browser:\n  use_real_profile: true\n"),
    ("chromium.desktop", "browser:\n  use_real_profile: true\n  real_profile_pin: Profile 3\n"),
])
def test_export_signins_as_main(tmp_path: Path, site: str, default: str, config: str) -> None:
    env = chromium_user.user(tmp_path, site, default)
    theirs, ours = _both(tmp_path, env, config, "browser", "export-signins", "--json")
    assert (ours[0], ours[2]) == (theirs[0], theirs[2]), (theirs, ours)
    assert _rows(ours[1]) == _rows(theirs[1]), (theirs, ours)
    if "true" in config and default == "chromium.desktop" and "pin" not in config:
        assert any(f"{c['name']}={c['value']}" == COOKIE for c in json.loads(ours[1])["cookies"])


def test_export_signins_refuses_without_json_as_main(tmp_path: Path, site: str) -> None:
    env = chromium_user.user(tmp_path, site)
    theirs, ours = _both(tmp_path, env, "browser:\n  use_real_profile: true\n", "browser", "export-signins")
    assert ours == theirs and ours[0] == 2


@pytest.mark.parametrize("default", ["chromium.desktop", "firefox.desktop", "google-chrome-beta.desktop"])
def test_close_profile_with_nothing_to_close_as_main(tmp_path: Path, site: str, default: str) -> None:
    env = chromium_user.user(tmp_path, site, default)
    theirs, ours = _both(tmp_path, env, "", "browser", "close-profile")
    assert ours == theirs and ours[0] == 1


def _hold(env: dict[str, str], profile: Path) -> subprocess.Popen[bytes]:
    proc = subprocess.Popen([env["PATH"].split(":")[0] + "/chromium", "--headless=new", "--remote-debugging-port=0",
                             f"--user-data-dir={profile}", "--no-first-run", "about:blank"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    chromium_user.devtools(profile, proc)
    return proc


def test_close_profile_ends_the_browser_holding_it_as_main(tmp_path: Path, site: str) -> None:
    env = chromium_user.user(tmp_path, site)
    profile = tmp_path / "config" / "chromium"
    results = []
    for main in (True, False):
        proc = _hold(env, profile)
        try:
            results.append(_run(main, tmp_path, env, "", "browser", "close-profile"))
            until(lambda proc=proc: proc.poll() is not None, timeout=20, interval=0.1, why="the browser ended")
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            (profile / "DevToolsActivePort").unlink(missing_ok=True)
    assert results[1] == results[0] == (0, "✓ closed the browser and the profile lock released.\n", "")
