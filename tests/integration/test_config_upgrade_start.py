"""A start's config upgrade as a process over real homes: the cases `main`'s own homes showed
(`tests/differential/test_config_upgrade_vs_main.py`, fixtures from `scripts/compat/main_config_fixtures.py`).

- An unstamped config.yaml (what installers seeded before the template carried a stamp) is left alone,
  unless the home's .env still sets AGENT_BROWSER_*: then it takes the steps an unstamped file takes
  and is stamped, with both files copied first (fixtures `v12/seeded`..`v45/seeded`).
- With no config.yaml at all and those settings in .env, the file is created with them and the stamp;
  no copy is taken, there was nothing to copy.
- The file a pass writes holds no section that is only the schema's default (`providers: {}`, the
  sections `save_config(load_config())` wrote into every v12..v45 home).
"""

import os
import subprocess
import sys
from pathlib import Path

from hermes.core.config.migrations import CONFIG_VERSION
from hermes.core.config.yaml import parse

NEW = Path(sys.executable).parent / "hermes"
BROWSER_ENV = "AGENT_BROWSER_ENGINE=chrome\nAGENT_BROWSER_HEADED=1\n"


def start(home: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "AGENT_BROWSER_", "CAMOFOX_"))}
    env.update(HERMES_HOME=str(home), HOME=str(home.parent), NO_COLOR="1", **extra)
    done = subprocess.run([str(NEW), "config", "path"], env=env, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    return done


def home_with(tmp_path: Path, files: dict[str, str]) -> Path:
    home = tmp_path / "h"
    home.mkdir()
    for name, text in files.items():
        (home / name).write_text(text)
    return home


def test_an_unstamped_config_without_browser_settings_is_left_alone(tmp_path: Path) -> None:
    home = home_with(tmp_path, {"config.yaml": "stt:\n  model: whisper-1\n", ".env": "OPENAI_API_KEY=k\n"})
    before = sorted(home.iterdir())
    done = start(home)
    assert done.stderr == ""
    assert sorted(home.iterdir()) == before
    assert (home / "config.yaml").read_text() == "stt:\n  model: whisper-1\n"


def test_an_unstamped_config_with_browser_settings_takes_the_legacy_steps_and_the_stamp(tmp_path: Path) -> None:
    config = "stt:\n  model: whisper-1\nbrowser:\n  backend: local\n  headed: false\n"
    home = home_with(tmp_path, {"config.yaml": config, ".env": BROWSER_ENV})
    done = start(home)
    data = parse((home / "config.yaml").read_text())
    assert data["_config_version"] == CONFIG_VERSION
    assert data["browser"] == {"headed": True, "engine": "chrome"}  # v52: backend gone, settings moved
    assert "model" not in data["stt"]  # v14, a legacy-key step
    assert [p.read_text() for p in home.glob("config.yaml.bak-*")] == [config]
    assert [p.read_text() for p in home.glob(".env.bak-*")] == [BROWSER_ENV]
    assert (home / ".env").read_text() == BROWSER_ENV
    assert f"to version {CONFIG_VERSION}" in done.stderr
    assert start(home).stderr == ""


def test_browser_settings_from_the_process_environment_count_too(tmp_path: Path) -> None:
    home = home_with(tmp_path, {"config.yaml": "display:\n  compact: true\n"})
    start(home, AGENT_BROWSER_ENGINE="lightpanda")
    assert parse((home / "config.yaml").read_text())["browser"] == {"engine": "lightpanda"}


def test_a_missing_config_is_created_to_keep_the_browser_settings(tmp_path: Path) -> None:
    home = home_with(tmp_path, {".env": BROWSER_ENV + "CAMOFOX_URL=http://127.0.0.1:9377\n"})
    start(home)
    assert parse((home / "config.yaml").read_text()) == {
        "_config_version": CONFIG_VERSION, "browser": {"headed": True, "engine": "chrome"},
        "_left_core_used": ["camofox"]}
    assert not list(home.glob("*.bak-*"))


def test_a_missing_config_without_browser_settings_stays_missing(tmp_path: Path) -> None:
    home = home_with(tmp_path, {".env": "OPENAI_API_KEY=k\n"})
    start(home)
    assert not (home / "config.yaml").exists()


def test_the_written_file_holds_no_section_that_is_only_the_default(tmp_path: Path) -> None:
    config = ("_config_version: 12\nproviders: {}\nwhatsapp: {}\nterminal:\n  backend: local\n  docker_env: {}\n"
              "x_mine: {}\n")
    home = home_with(tmp_path, {"config.yaml": config})
    start(home)
    data = parse((home / "config.yaml").read_text())
    assert "providers" not in data and "whatsapp" not in data and "docker_env" not in data["terminal"]
    assert data["x_mine"] == {}  # no default there: the user's


def test_a_server_upgrades_a_served_profile_quietly(tmp_path: Path, capsys, caplog) -> None:
    """The gateway serving another profile runs the same pass before reading it; its line is logged, the
    terminal stays clean."""
    from hermes.core.home import Home
    from hermes.services.config_upgrade import on_start

    home = home_with(tmp_path, {"config.yaml": "_config_version: 56\nmodel:\n  default: m\n"})
    with caplog.at_level("WARNING", logger="hermes.config"):
        on_start(Home.at(home), {"HOME": str(tmp_path)}, quiet=True)
    assert capsys.readouterr().err == ""
    assert parse((home / "config.yaml").read_text())["_config_version"] == CONFIG_VERSION
    assert any(r.getMessage().startswith("Upgraded ~/h/config.yaml from version 56") for r in caplog.records)
    on_start(Home.at(home), {"HOME": str(tmp_path)}, quiet=True)  # nothing left to do: no second copy
    assert len(list(home.glob("config.yaml.bak-*"))) == 1


def migrate(home: Path, answers: str = "") -> subprocess.CompletedProcess[str]:
    env = {"HERMES_HOME": str(home), "HOME": str(home.parent), "NO_COLOR": "1", "PATH": os.environ["PATH"]}
    return subprocess.run([str(NEW), "config", "migrate"], env=env, capture_output=True, text=True,
                          input=answers, timeout=60, check=False)


def test_explicit_migration_validates_yaml_before_touching_dotenv(tmp_path: Path) -> None:
    files = {"config.yaml": "model: [", ".env": "  FIRST=test  \n"}
    home = home_with(tmp_path, files)
    assert migrate(home).returncode == 1
    assert {name: (home / name).read_text() for name in files} == files


def test_migration_keeps_the_originals_and_a_repeat_has_nothing_to_write(tmp_path: Path) -> None:
    files = {"config.yaml": "# preserve\nmodel: m1\n", ".env": "  FIRST=test  \n"}
    home = home_with(tmp_path, files)
    result = migrate(home)
    assert result.returncode == 0, result.stderr
    assert (home / ".env").read_text() == "FIRST=test\n"
    assert (home / "config.yaml").read_text().startswith("# preserve")
    for name, before in files.items():
        assert [p.read_bytes() for p in home.glob(name + ".bak-*")] == [before.encode()]

    def snapshot():
        return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in home.iterdir()
                if p.is_file() and not p.name.endswith(".lock")}

    first = snapshot()
    assert migrate(home).returncode == 0
    assert snapshot() == first


def test_config_migrate_accepts_a_skill_default_once_and_respects_disabled_skills(tmp_path: Path) -> None:
    home = home_with(tmp_path, {"config.yaml": f"_config_version: {CONFIG_VERSION}\nskills:\n  disabled: [off-duty]\n"})
    for skill in ("demo", "off-duty"):
        folder = home / "skills" / skill
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(
            f"---\nname: {skill}\nmetadata:\n  hermes:\n    config:\n"
            f"      - {{key: {skill}.region, description: Region, prompt: Which region, default: west}}\n---\nbody\n")
    result = migrate(home, "y\n\n")
    assert result.returncode == 0 and "Which region (default: west)" in result.stdout
    assert "off-duty" not in result.stdout
    assert parse((home / "config.yaml").read_text())["skills"]["config"] == {"demo": {"region": "west"}}
    assert "Configure skill settings" not in migrate(home).stdout


def test_a_marked_home_defers_startup_maintenance_until_it_runs_here(tmp_path: Path) -> None:
    home = home_with(tmp_path, {"config.yaml": "_config_version: 56\n", ".env": BROWSER_ENV})
    marked = home / "profiles_run_elsewhere" / "default.json"
    marked.parent.mkdir()
    marked.write_text("{}")
    before = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
    assert start(home).stderr == ""
    assert {p: p.read_bytes() for p in home.rglob("*") if p.is_file()} == before
    marked.unlink()
    assert "Upgraded" in start(home).stderr
    assert parse((home / "config.yaml").read_text())["_config_version"] == CONFIG_VERSION
