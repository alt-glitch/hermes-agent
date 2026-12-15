"""`hermes profile install` and `hermes profile update` lay a distribution into a profile as `main` does.

`main` (`hermes_cli/profile_distribution.py`, `profile_cmd._profile_install/_profile_update`) stages a git URL or a
folder holding `distribution.yaml`, copies what the distribution owns (never the user's memories, sessions, `.env`
or credential stores), turns `.env.template` (or `env_requires`) into `.env.EXAMPLE`, merges shipped cron jobs by
id with new ones paused, records the source, and on update replaces the owned files again while keeping
`config.yaml` (unless `--force-config`) and whatever the user added. Each case runs both trees on their own homes
from the same source (a folder, or a git repository reached by a path ending in `.git`): the same printed lines
and exit code (paths and the install stamp normalized), the same files with the same bytes, the same manifest and
the same cron jobs (timestamps aside). Skipped without `HERMES_MAIN`.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main
from test_cli_repl_vs_main import stop_daemons

from hermes.core.config import yaml

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
MANIFEST = """name: Scout
version: 1.2.0
description: A research scout
author: Someone
license: MIT
env_requires:
  - name: SCOUT_KEY
    description: The scout key
  - name: SCOUT_OPT
    required: false
    default: abc
"""
JOBS = {"jobs": [{"id": "j1", "name": "daily", "prompt": "summarize the news", "schedule": "every 2h"},
                 {"id": "j2", "name": "weekly", "prompt": "plan", "schedule": "0 9 * * 1", "deliver": "local"}]}
_INSTALLED = re.compile(r"^(Installed: +)\S+$")
_STAMPS = ("paused_at", "created_at", "updated_at", "next_run_at", "installed_at")


def _source(root: Path, *, owned: list[str] | None = None, soul: str = "You are Scout.\n") -> Path:
    src = root / "src"
    if src.exists():
        shutil.rmtree(src)
    (src / "skills" / "research" / "digest").mkdir(parents=True)
    (src / "cron").mkdir()
    (src / "memories").mkdir()
    text = MANIFEST + ("distribution_owned:\n" + "".join(f"  - {p}\n" for p in owned) if owned else "")
    (src / "distribution.yaml").write_text(text)
    (src / "SOUL.md").write_text(soul)
    (src / "config.yaml").write_text("model:\n  default: m1\n")
    (src / "mcp.json").write_text('{"servers": {}}\n')
    (src / "skills" / "research" / "digest" / "SKILL.md").write_text("---\nname: digest\ndescription: d\n---\nbody\n")
    (src / "skills" / "research" / "DESCRIPTION.md").write_text("Research skills.\n")
    (src / "cron" / "jobs.json").write_text(json.dumps(JOBS))
    (src / "memories" / "MEMORY.md").write_text("an author's memory\n")
    (src / "auth.json").write_text("{}\n")
    (src / "notes.txt").write_text("extra top-level file\n")
    return src


def _git(src: Path) -> str:
    """*src* as a bare git repository whose path ends in `.git` (a git URL to both trees)."""
    work = src.parent / "work.git.tmp"
    shutil.copytree(src, work)
    env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    for argv in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "dist"]):
        subprocess.run(["git", *argv], cwd=work, env=env, check=True)
    bare = src.parent / "dist.git"
    if bare.exists():
        shutil.rmtree(bare)
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(bare)], env=env, check=True)
    shutil.rmtree(work)
    return str(bare)


def _run(side: str, home: Path, argv: list[str], stdin: str | None = None) -> tuple[int, list[str]]:
    work = home.parent / "work"
    work.mkdir(exist_ok=True)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "NO_COLOR": "1", "TERM": "dumb",
           "HERMES_NO_UPDATE_CHECK": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(work))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home), PATH=f"{NEW.parent}:/usr/bin:/bin")
    done = subprocess.run(command, capture_output=True, text=True, env=env, cwd=work, timeout=300,
                          input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL)
    if side == "main":
        stop_daemons(home)
    lines = [_INSTALLED.sub(r"\1<stamp>", line.replace(str(home), "<home>")) for line in done.stdout.splitlines()]
    return done.returncode, lines


def _tree(profile: Path) -> dict[str, object]:
    """Every file under *profile* with its bytes; the manifest and the cron store parsed, stamps left out."""
    found: dict[str, object] = {}
    for path in sorted(profile.rglob("*")):
        rel = path.relative_to(profile).as_posix()
        if path.is_dir() or rel.startswith(("cron/output", "logs/")) or path.name.endswith(".lock"):
            continue
        if rel == "distribution.yaml":
            data = yaml.parse(path.read_text())
            found[rel] = {k: v for k, v in data.items() if k not in _STAMPS}
        elif rel == "cron/jobs.json":
            jobs = json.loads(path.read_text())["jobs"]
            found[rel] = [{k: v for k, v in job.items() if k not in _STAMPS} for job in jobs]
        else:
            found[rel] = path.read_bytes()
    return found


def _homes(tmp_path: Path) -> dict[str, Path]:
    homes = {}
    for side in ("main", "new"):
        home = tmp_path / side / "home"
        home.mkdir(parents=True)
        homes[side] = home
    # main's first command on a home hands an hourly scratch prune to a detached process (hermes_constants.py
    # `prune_scratch_dir_if_due`); on a loaded host it starts after the command, `stop_daemons` and the test's own
    # process check, and outlives the run. Stamped as just pruned, main starts none; nothing compared lives there.
    (homes["main"] / "cache" / "scratch").mkdir(parents=True)
    (homes["main"] / "cache" / "scratch" / ".last_prune").touch()
    return homes


def _both(homes: dict[str, Path], argv: list[str], stdin: str | None = None) -> None:
    said = {side: _run(side, home, argv, stdin) for side, home in homes.items()}
    assert said["new"] == said["main"], said


def _same_profile(homes: dict[str, Path], name: str = "scout") -> None:
    trees = {side: _tree(home / "profiles" / name) for side, home in homes.items()}
    assert trees["new"] == trees["main"]


@pytest.mark.parametrize("transport", ["folder", "git"])
def test_install_lays_the_distribution_out_as_main(tmp_path: Path, transport: str) -> None:
    src = _source(tmp_path)
    source = str(src) if transport == "folder" else _git(src)
    homes = _homes(tmp_path)
    _both(homes, ["profile", "install", source, "-y"])
    _same_profile(homes)
    _both(homes, ["profile", "info", "scout"])
    _both(homes, ["profile", "install", source, "-y"])   # exists: refused, nothing changed
    _same_profile(homes)


def test_install_declined_and_named(tmp_path: Path) -> None:
    src = _source(tmp_path, owned=["SOUL.md", "skills/research", "cron", "notes.txt", "memories", "../escape"])
    homes = _homes(tmp_path)
    _both(homes, ["profile", "install", str(src)])   # nobody answers: cancelled, nothing written
    assert not any((home / "profiles").exists() and any((home / "profiles").iterdir()) for home in homes.values())
    _both(homes, ["profile", "install", str(src), "--name", "lab", "-y"])
    _same_profile(homes, "lab")


@pytest.mark.parametrize("case", ["default name", "no manifest", "symlink in source", "missing folder"])
def test_install_refusals_as_main(tmp_path: Path, case: str) -> None:
    src = _source(tmp_path)
    argv = ["profile", "install", str(src), "-y"]
    if case == "default name":
        argv += ["--name", "default"]
    elif case == "no manifest":
        (src / "distribution.yaml").unlink()
    elif case == "symlink in source":
        (src / "skills" / "link").symlink_to(src / "skills" / "research")
    else:
        argv[2] = str(tmp_path / "nowhere")
    homes = _homes(tmp_path)
    _both(homes, argv)
    assert not any((home / "profiles" / "scout").exists() for home in homes.values())


@pytest.mark.parametrize("force_config", [False, True])
def test_update_replaces_what_the_distribution_owns_and_keeps_the_rest(tmp_path: Path, force_config: bool) -> None:
    src = _source(tmp_path)
    homes = _homes(tmp_path)
    _both(homes, ["profile", "install", str(src), "-y"])
    for home in homes.values():   # what the user did since: their own skill, keys, a config edit, a resumed job
        profile = home / "profiles" / "scout"
        (profile / "skills" / "research" / "mine").mkdir()
        (profile / "skills" / "research" / "mine" / "SKILL.md").write_text("---\nname: mine\ndescription: m\n---\n")
        (profile / ".env").write_text("SCOUT_KEY=secret\n")
        (profile / "config.yaml").write_text("model:\n  default: my-model\n")
        (profile / "memories" / "MEMORY.md").write_text("my memory\n")
    _source(tmp_path, soul="You are Scout, second edition.\n")
    jobs = json.loads((src / "cron" / "jobs.json").read_text())
    jobs["jobs"][0]["prompt"] = "summarize the news twice"
    jobs["jobs"].append({"id": "j3", "name": "new", "prompt": "new job", "schedule": "every 1d"})
    (src / "cron" / "jobs.json").write_text(json.dumps(jobs))
    (src / "skills" / "research" / "digest" / "SKILL.md").write_text("---\nname: digest\ndescription: d2\n---\nv2\n")
    argv = ["profile", "update", "scout", "-y", *(["--force-config"] if force_config else [])]
    _both(homes, argv)
    _same_profile(homes)
    _both(homes, ["profile", "update", "scout"])   # nobody answers: cancelled


def test_update_refusals_as_main(tmp_path: Path) -> None:
    homes = _homes(tmp_path)
    for home in homes.values():   # a profile made by hand, not installed from a distribution
        (home / "profiles" / "plain").mkdir(parents=True)
        (home / "profiles" / "plain" / "config.yaml").write_text("model:\n  default: m\n")
    _both(homes, ["profile", "update", "plain", "-y"])
    _both(homes, ["profile", "update", "nobody", "-y"])


def test_a_symlinked_skills_folder_is_refused_before_any_write(tmp_path: Path) -> None:
    src = _source(tmp_path)
    homes = _homes(tmp_path)
    _both(homes, ["profile", "install", str(src), "-y"])
    for home in homes.values():
        profile = home / "profiles" / "scout"
        shared = home.parent / "shared-skills"
        shutil.move(profile / "skills", shared)
        (profile / "skills").symlink_to(shared)
    (src / "SOUL.md").write_text("changed\n")
    _both(homes, ["profile", "update", "scout", "-y"])
    for home in homes.values():
        assert (home / "profiles" / "scout" / "SOUL.md").read_text() == "You are Scout.\n"
