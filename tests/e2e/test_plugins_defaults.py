"""The catalog's default plugins: a home gets each one this build ships once, at its first start or at `hermes
update`, and a user's choice about one sticks (`main`'s `hermes_cli/default_plugins.py`, `default: true` entries).

Through real `hermes` processes on fresh homes. The default here is `hermes-mobile-app-connector` (its catalog entry
says `default: true`; its port ships with Hermes); `qqbot` and `weixin`, `main`'s other defaults, are left out of
this version and must stay uninstalled and unmentioned.
"""

import json
import os
import subprocess
from pathlib import Path

from ruamel.yaml import YAML
from tests.e2e import fake_provider
from tests.e2e.test_plugins_requirements import HERMES, run

from hermes.core.config.migrations import CONFIG_VERSION
from hermes.plugins.installation.defaults import shipped_defaults

CONNECTOR = "hermes-mobile-app-connector"
NO_INDEX = "http://127.0.0.1:9/simple"
LEFT_OUT = ("qqbot", "weixin")
# The defaults this build ships (the mobile connector; google where its port ships), in the order they are recorded.
SHIPPED = sorted(shipped_defaults())


def config(home: Path) -> str:
    path = home / "config.yaml"
    return path.read_text() if path.exists() else ""


def data(home: Path) -> dict:
    return YAML(typ="safe").load(config(home)) or {}


def enabled(home: Path) -> list[str]:
    return (data(home).get("plugins") or {}).get("enabled") or []


def start(home: Path, tmp_path: Path, **environ: str) -> subprocess.CompletedProcess[str]:
    """A conversation's start: `hermes chat -Q -q` against a stand-in model chosen on the command line, so
    config.yaml holds only what the user and Hermes wrote."""
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")   # past the first-run setup prompt
    server = fake_provider.serve([{"text": "Hi."}], tmp_path / "requests.jsonl")
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_") or k == "HERMES_RUNTIME_DIR"}
        env.update(HERMES_HOME=str(home), NO_COLOR="1", **environ)
        done = subprocess.run([str(HERMES), "chat", "-Q", "-q", "Hello", "--provider", "custom", "--model",
                               "fake-model", "--base-url", f"http://127.0.0.1:{server.server_address[1]}/v1",
                               "--api-key", "sk-fake"], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=600, check=False, cwd=home.parent)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stdout + done.stderr
    return done


def listed(home: Path) -> dict[str, str]:
    rows = json.loads(run(home, NO_INDEX, "plugins", "list", "--json").stdout)
    return {row["name"]: row["status"] for row in rows}


def home_at(tmp_path: Path, text: str = "") -> Path:
    home = tmp_path / "home"
    home.mkdir()
    if text:
        (home / "config.yaml").write_text(text)
    return home


def test_a_new_home_gets_the_default_at_its_first_start_and_keeps_it(tmp_path: Path) -> None:
    home = home_at(tmp_path)
    first = start(home, tmp_path)
    for word in LEFT_OUT:
        assert word not in config(home) and word not in first.stdout + first.stderr
    assert listed(home)[CONNECTOR] == "enabled"
    assert not (home / "plugins" / CONNECTOR).exists()   # loaded from this build: nothing copied into the profile
    assert data(home)["_default_plugins_enabled"] == SHIPPED
    assert data(home)["_config_version"] == CONFIG_VERSION   # a file Hermes creates is stamped (main's dae7cd5afd)
    assert "_default_plugins_installed" not in data(home)   # main's own record: main installs its copy itself

    kept = config(home)
    start(home, tmp_path)
    assert config(home) == kept


def test_a_default_the_user_took_away_stays_away(tmp_path: Path) -> None:
    home = home_at(tmp_path)
    start(home, tmp_path)
    off = run(home, NO_INDEX, "plugins", "disable", CONNECTOR)
    assert off.returncode == 0, off.stdout + off.stderr
    start(home, tmp_path)
    assert listed(home)[CONNECTOR] == "disabled"
    on = run(home, NO_INDEX, "plugins", "enable", CONNECTOR)   # still found, though no folder holds it
    assert on.returncode == 0, on.stdout + on.stderr
    assert listed(home)[CONNECTOR] == "enabled"

    taken = run(home, NO_INDEX, "config", "set", "plugins.enabled", "[]")   # the user's own edit
    assert taken.returncode == 0, taken.stdout + taken.stderr
    assert enabled(home) == []
    start(home, tmp_path)
    assert enabled(home) == [] and CONNECTOR not in listed(home)


def test_the_users_own_say_is_kept_and_recorded(tmp_path: Path) -> None:
    for text in (f"plugins:\n  disabled:\n  - {CONNECTOR}\n",
                 f"_default_plugins_installed:\n- {CONNECTOR}\n",        # main gave it once; the user removed it
                 f"_left_core_installed:\n- {CONNECTOR}\n"):
        root = tmp_path / str(abs(hash(text)))
        root.mkdir()
        home = home_at(root, text)
        start(home, root)
        assert listed(home).get(CONNECTOR) != "enabled", text
        assert CONNECTOR not in enabled(home), text


def test_nothing_is_enabled_where_lazy_installs_are_off(tmp_path: Path) -> None:
    home = home_at(tmp_path, "security:\n  allow_lazy_installs: false\n")
    start(home, tmp_path)
    assert CONNECTOR not in config(home)
    elsewhere = tmp_path / "env"
    elsewhere.mkdir()
    other = home_at(elsewhere)
    start(other, elsewhere, HERMES_DISABLE_LAZY_INSTALLS="1")
    assert CONNECTOR not in config(other)


def test_a_new_profile_gets_the_default_when_it_is_created(tmp_path: Path) -> None:
    """main's `hermes profile create` ran the default pass for a fresh profile (profile_provision.py
    `ensure_defaults`)."""
    home = home_at(tmp_path)
    made = run(home, NO_INDEX, "profile", "create", "work")
    assert made.returncode == 0, made.stdout + made.stderr
    work = home / "profiles" / "work"
    assert CONNECTOR in enabled(work) and data(work)["_default_plugins_enabled"] == SHIPPED


def test_the_updates_step_gives_every_profile_the_default(tmp_path: Path) -> None:
    home = home_at(tmp_path)
    made = run(home, NO_INDEX, "profile", "create", "work")
    assert made.returncode == 0, made.stdout + made.stderr
    work = home / "profiles" / "work"
    (work / "config.yaml").write_text("")   # a profile an earlier build made, before any default pass
    done = run(home, NO_INDEX, "update", "--prepare-plugins")
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"✓ Installed default plugin '{CONNECTOR}' for profile 'default'" in done.stdout
    assert f"✓ Installed default plugin '{CONNECTOR}' for profile 'work'" in done.stdout
    assert listed(work)[CONNECTOR] == "enabled"
    again = run(home, NO_INDEX, "update", "--prepare-plugins")
    assert "Installed default plugin" not in again.stdout


def test_a_profile_another_backend_maintains_is_left_to_it(tmp_path: Path) -> None:
    """A home with an ownership marker is not written here, as the config upgrade and the packages step leave it."""
    from hermes.core.profiles.ownership import FOLDER

    home = home_at(tmp_path)
    (home / FOLDER).mkdir(parents=True)
    (home / FOLDER / "default.json").write_text('{"plugin": "elsewhere"}')
    done = run(home, NO_INDEX, "update", "--prepare-plugins")
    assert done.returncode == 0 and "Installed default plugin" not in done.stdout, done.stdout + done.stderr
    assert CONNECTOR not in config(home)


def test_the_updates_step_names_the_catalog_installs_the_new_catalog_moved_past(tmp_path: Path) -> None:
    """`main`'s update named, per profile, the catalog installs whose pin the new catalog moved (`plugins_auto_update.
    report_catalog_updates_after_hermes_update`): one at the new pin, or held on a commit of the user's (`--ref`), is
    not named. Nothing is fetched or changed: `hermes plugins update` applies them."""
    from hermes.plugins.installation import catalog, records

    entry = catalog.find("0bull")
    assert entry is not None and entry.sha
    home = home_at(tmp_path)
    made = run(home, NO_INDEX, "profile", "create", "work")
    assert made.returncode == 0, made.stdout + made.stderr
    work = home / "profiles" / "work"

    def row(name: str, sha: str, *, pinned: bool = False, pin: str | None = None) -> dict:
        return {"source": entry.repo, "revision": sha, "pinned": pinned, "catalog": {
            "name": "0bull", "repo": entry.repo, "tier": entry.tier, "pin": sha if pin is None else pin, "sha": sha}}

    old = "1" * 40
    for profile, rows in ((home, {"phones": row("phones", old), "current": row("current", entry.sha)}),
                          (work, {"held": row("held", old, pinned=True, pin=""), "behind": row("behind", old)})):
        (profile / "plugins").mkdir(parents=True, exist_ok=True)
        records.path(profile / "plugins").write_text(json.dumps(rows))
    before = {p: records.path(p / "plugins").read_text() for p in (home, work)}
    done = run(home, NO_INDEX, "update", "--prepare-plugins")
    assert done.returncode == 0, done.stdout + done.stderr
    told = [line for line in done.stdout.splitlines() if "new catalog" in line or "apply:" in line]
    assert told == ["→ 1 plugin update(s) from the new catalog in this profile: phones", "  apply: hermes plugins update",
                    "→ 1 plugin update(s) from the new catalog in work: behind", "  apply: hermes plugins update"]
    assert {p: records.path(p / "plugins").read_text() for p in (home, work)} == before
