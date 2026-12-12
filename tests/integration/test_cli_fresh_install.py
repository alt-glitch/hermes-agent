"""A fresh install, as a user meets it: `hermes` runs where ruamel.yaml's C extension is missing,
and the first conversation leaves the home with its layout and a SOUL.md the user can edit."""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from hermes.agent.prompt import DEFAULT_IDENTITY, SEEDED_SOULS
from hermes.core.home import SKELETON, initialize

# Imported before anything else in the child: libyaml's binding cannot be found, as on a platform
# without a ruamel.yaml.clib wheel or an install that skipped it.
WITHOUT_CLIB = textwrap.dedent("""
    import importlib.abc, sys
    class Missing(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path, target=None):
            if name == "_ruamel_yaml" or name.split(".")[:3] == ["ruamel", "yaml", "clib"]:
                raise ModuleNotFoundError(f"No module named {name!r}", name=name)
            return None
    sys.meta_path.insert(0, Missing())
""")

DOCUMENTS = (
    "model:\n  default: gpt-5\n  provider: custom\n",
    "flags: [on, off, yes, no, y, n]\nmode: 0755\nwhen: 2024-01-02\nnothing: ~\n",
    "anchor: &a {x: 1}\nmerged:\n  <<: *a\n  y: 2\n",
    "# only a comment\n",
    "text: 'quoted: value'\nblock: |\n  line one\n  line two\n",
)


def _child(code: str, home: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON"))}
    env.update(HERMES_HOME=str(home), NO_COLOR="1", COLUMNS="100", HERMES_NO_UPDATE_CHECK="1")
    return subprocess.run([sys.executable, "-c", code, *argv], env=env, capture_output=True, text=True, timeout=120,
                          check=False)


def test_simultaneous_first_reads_wait_for_the_yaml_package(tmp_path: Path) -> None:
    # During package initialization the error classes are visible before the constructors.
    # A second parse used to claim the constructor import while waiting for the first,
    # whose C extension was itself about to import the constructor.
    probe = textwrap.dedent("""
        import sys
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from hermes.core.config.yaml import parse

        midway, resume = Event(), Event()
        def pause(event, args):
            if event == 'import' and args[0] == 'ruamel.yaml.reader' and not midway.is_set():
                midway.set()
                assert resume.wait(10)

        sys.addaudithook(pause)
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(parse, 'flag: yes')
            assert midway.wait(5)
            second = pool.submit(parse, 'flag: off')
            try:
                second.result(timeout=0.2)
            except TimeoutError:
                pass
            finally:
                resume.set()
            assert first.result() == {'flag': True}
            assert second.result() == {'flag': False}
    """)
    result = _child(probe, tmp_path)
    assert result.returncode == 0, result.stderr


def test_config_reads_the_same_without_the_c_extension(tmp_path: Path) -> None:
    probe = "import json, sys\nfrom hermes.core.config import yaml\n" \
            "print(json.dumps([repr(yaml.parse(d)) for d in json.loads(sys.argv[1])]))\n"
    import json

    docs = json.dumps(DOCUMENTS)
    with_c = _child(probe, tmp_path, docs)
    without = _child(WITHOUT_CLIB + probe + "assert '_ruamel_yaml' not in sys.modules\n", tmp_path, docs)
    assert with_c.returncode == 0, with_c.stderr
    assert without.returncode == 0, without.stderr
    assert without.stdout == with_c.stdout


@pytest.mark.parametrize("argv", [["--version"], ["config", "show"], ["config", "get", "model.default"]])
def test_commands_run_without_the_c_extension(tmp_path: Path, argv: list[str]) -> None:
    (tmp_path / "config.yaml").write_text("model:\n  default: fake-model\n  provider: custom\n")
    run = "import sys\nfrom hermes.cli.entry import main\nsys.argv = ['hermes', *sys.argv[1:]]\nsys.exit(main())\n"
    with_c = _child(run, tmp_path, *argv)
    without = _child(WITHOUT_CLIB + run, tmp_path, *argv)
    assert (without.returncode, without.stdout) == (with_c.returncode, with_c.stdout) == (0, with_c.stdout), \
        without.stderr


def test_a_new_home_gets_the_layout_owner_only(tmp_path: Path) -> None:
    home = tmp_path / "home"
    initialize(home, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)
    initialize(home, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)
    assert sorted(p.relative_to(home).as_posix() for p in home.rglob("*")) == sorted((*SKELETON, "SOUL.md"))
    for part in (".", *SKELETON):
        assert (home / part).stat().st_mode & 0o777 == 0o700, part
    assert (home / "SOUL.md").read_text() == DEFAULT_IDENTITY
    assert (home / "SOUL.md").stat().st_mode & 0o777 == 0o600


def test_soul_md_the_user_wrote_is_never_replaced(tmp_path: Path) -> None:
    (tmp_path / "SOUL.md").write_text("You are a pirate.\n")
    initialize(tmp_path, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)
    assert (tmp_path / "SOUL.md").read_text() == "You are a pirate.\n"


@pytest.mark.parametrize("seed", sorted(SEEDED_SOULS))
def test_an_earlier_seed_is_upgraded_in_place(tmp_path: Path, seed: str) -> None:
    (tmp_path / "SOUL.md").write_text("﻿" + seed.replace("\n", "\r\n") + "\n\n")
    initialize(tmp_path, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)
    assert (tmp_path / "SOUL.md").read_text() == DEFAULT_IDENTITY


@pytest.mark.parametrize("target", ["missing-dir/SOUL.md", "SOUL.md"])
def test_a_link_that_cannot_hold_a_file_is_replaced_not_followed(tmp_path: Path, target: str) -> None:
    (tmp_path / "SOUL.md").symlink_to(target)  # dangling into a missing directory, or a cycle
    initialize(tmp_path, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)
    assert not (tmp_path / "SOUL.md").is_symlink()
    assert (tmp_path / "SOUL.md").read_text() == DEFAULT_IDENTITY
    assert not (tmp_path / "missing-dir").exists()


def test_a_linked_home_keeps_the_operators_permissions(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir(mode=0o755)
    (tmp_path / "home").symlink_to(real)
    initialize(tmp_path / "home", DEFAULT_IDENTITY)
    assert real.stat().st_mode & 0o777 == 0o755
    assert (real / "SOUL.md").read_text() == DEFAULT_IDENTITY
