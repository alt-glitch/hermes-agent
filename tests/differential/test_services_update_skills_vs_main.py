"""The bundled skills inside `hermes update`, against `main` (`_print_bundled_skills_sync_report`, then
`_sync_profiles_after_update`): the same screen, the same skills in every profile afterwards, and the same
placeholder `.env` seeded into a named profile that had none.

Both sides start from a home `main` itself synced from a first bundle (the upgrade case: the rewrite meets
`main`'s manifest), in which the person edited one skill; then the update brings a second bundle (one skill
changed, one added, one gone). Both sides read the bundle from `HERMES_BUNDLED_SKILLS`. Our side is the new
launcher's hidden `hermes update --sync-skills`, exactly as the updater runs it.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import environment, launcher, requires_main

pytestmark = requires_main

NEW = Path(sys.executable).parent / "hermes"
_MEASURED = {k: os.environ[k] for k in ("COVERAGE_PROCESS_START", "PYTHONPATH") if k in os.environ}

_MAIN_SYNC = """
from tools.skills_sync import sync_skills
sync_skills(quiet=True)
"""
_MAIN_UPDATE = """
from hermes_cli import update_cmd_maint
print()  # the caller's heading (_run_post_update_maintenance, "Skills sync during update")
print("→ Syncing bundled skills...")
update_cmd_maint._print_bundled_skills_sync_report()
update_cmd_maint._sync_profiles_after_update()
"""


def _skill(bundle: Path, category: str, name: str, body: str) -> None:
    folder = bundle / category / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {name} for the test\n---\n\n{body}\n")


def _bundles(root: Path) -> tuple[Path, Path]:
    first, second = root / "bundle-1", root / "bundle-2"
    for name, body in (("alpha", "first alpha"), ("beta", "first beta"), ("gamma", "first gamma")):
        _skill(first, "notes", name, body)
    for name, body in (("alpha", "second alpha"), ("beta", "second beta"), ("delta", "new delta")):
        _skill(second, "notes", name, body)
    return first, second


def _main(script: str, user: Path, home: Path, bundle: Path) -> subprocess.CompletedProcess[str]:
    env = environment() | {"BENCH_HOME": str(home), "BENCH_CWD": str(user), "HOME": str(user),
                           "HERMES_HOME": str(home), "HERMES_BUNDLED_SKILLS": str(bundle), "LC_ALL": "C.UTF-8",
                           "NO_COLOR": "1", "TZ": "UTC"}
    done = subprocess.run([str(launcher()), "python", "-c", script], env=env, capture_output=True, text=True,
                          timeout=300, check=False, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr
    return done


def _home(user: Path, first: Path) -> Path:
    """`main`'s home after its own sync of the first bundle: the default and two named profiles (one opted out of
    bundled skills, one without a `.env`); the person edited `beta` in the default."""
    home = user / ".hermes"
    for profile in (home, home / "profiles" / "work", home / "profiles" / "lean"):
        profile.mkdir(parents=True)
        (profile / "config.yaml").write_text("model:\n  default: m\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-test\n")
    (home / "profiles" / "lean" / ".env").write_text("")
    (home / "profiles" / "lean" / ".no-bundled-skills").write_text("")
    for profile in (home, home / "profiles" / "work", home / "profiles" / "lean"):
        _main(_MAIN_SYNC, user, profile, first)
    edited = next((home / "skills").rglob("beta/SKILL.md"))
    edited.write_text(edited.read_text() + "\nmy own note\n")
    return home


def _tree(home: Path) -> dict[str, object]:
    found: dict[str, object] = {}
    for profile in (home, home / "profiles" / "work", home / "profiles" / "lean"):
        skills = profile / "skills"
        mds = sorted(skills.rglob("SKILL.md")) if skills.is_dir() else []
        found[f"{profile.name}/skills"] = [(p.relative_to(skills).as_posix(), p.read_text()) for p in mds]
        env = profile / ".env"
        found[f"{profile.name}/.env"] = (env.read_text(), oct(env.stat().st_mode & 0o777)) if env.exists() else None
    return found


# What the `work` profile holds when the update comes: its config.yaml (the skills sync reads it for external skill
# folders) sound, one no parser reads, one whose sections have the wrong types; or a skills manifest that is not
# UTF-8 (a damaged disk, an editor's encoding).
_WORK = {
    "sound": ("config.yaml", b"model:\n  default: m\n"),
    "unparseable": ("config.yaml", b"model: [unclosed\n"),
    "wrong-typed": ("config.yaml",
                    b"_config_version: 40\nmodel: just-a-name\nmcp_servers: []\ndisplay: 3\nskills: 5\n"),
    "manifest-not-utf8": ("skills/.bundled_manifest", b"\xff\xfealpha:\x80\x81\n"),
}


@pytest.mark.parametrize("config", _WORK)
@pytest.mark.parametrize("update", ["a second bundle", "the same bundle"])
def test_the_update_syncs_every_profiles_skills_as_main_does(tmp_path: Path, update: str, config: str) -> None:
    first, second = _bundles(tmp_path)
    bundle = second if update == "a second bundle" else first
    main_user, ours_user = tmp_path / "main", tmp_path / "ours"
    main_home = _home(main_user, first)
    name, content = _WORK[config]
    (main_home / "profiles" / "work" / name).write_bytes(content)
    shutil.copytree(main_user, ours_user, symlinks=True)
    home = ours_user / ".hermes"

    theirs = _main(_MAIN_UPDATE, main_user, main_home, bundle)
    ours = subprocess.run([str(NEW), "update", "--sync-skills"], cwd=ours_user, capture_output=True, text=True,
                          timeout=300, check=False, stdin=subprocess.DEVNULL,
                          env=_MEASURED | {"PATH": "/usr/bin:/bin", "HOME": str(ours_user), "HERMES_HOME": str(home),
                                           "HERMES_BUNDLED_SKILLS": str(bundle), "LC_ALL": "C.UTF-8",
                                           "NO_COLOR": "1", "TZ": "UTC"})
    assert ours.returncode == 0, ours.stdout + ours.stderr

    assert ours.stdout.replace(str(ours_user), "<user>").splitlines() == \
        theirs.stdout.replace(str(main_user), "<user>").splitlines()
    assert _tree(home) == _tree(main_home)
