"""The rewrite's start-up config upgrade equals `main`'s first start on every config generation `main` wrote.

The homes: one per `_config_version` `main` shipped (12 to 57) and variant (`template`, `user`, `chosen`,
`seeded`), each written by that version's own code (`scripts/compat/main_config_fixtures.py`, whose
docstring says what each variant holds). For every home, one copy goes through `main` HEAD's first start
(`hermes config path` with no boot record: its boot maintenance runs `migrate_config`) and one through the
rewrite's (`hermes config path`: `hermes.services.config_upgrade.on_start`). Then:

- `config.yaml` is equal as data, `.env` as parsed assignments, every profile's `SOUL.md` the fixture
  had is equal byte for byte, and `hermes config show` prints the same once the home's and the
  install's paths are placeholders; where the pass crossed v23, `logs/curator` exists on both or
  neither;
- the rewrite's second start changes nothing in the home;
- when the rewrite changed `config.yaml`, its `config.yaml.bak-*` (and `.env.bak-*` when there was a
  `.env`) holds the bytes from before, and `main` kept a copy too.

Not compared: what `main` seeds on any start and the rewrite does not (a default `SOUL.md` where there was
none, a `SOUL.md` still holding a text an installer seeded rewritten to today's default, `logs/curator`
and the other folders, `cache/`, `installs/`, launchers in the user's home): for those the rewrite must
leave the fixture's bytes as they were (`contracts/intended/REASONS.md`, "home seeding on a start").
Lock files are not compared either. Both sides run with an unreachable proxy, so a start that would
fetch fails fast the same way.

Needs `HERMES_MAIN`. `HERMES_CONFIG_FIXTURES` names an already built fixture directory (the script's
OUT_DIR) to skip the build, which takes several minutes.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main, venv

from hermes.agent.prompt._texts import SEEDED_SOULS
from hermes.core.config.env import EnvFile
from hermes.core.config.yaml import parse

pytestmark = requires_main

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "compat" / "main_config_fixtures.py"
NEW = Path(sys.executable).parent / "hermes"
BASE_ENV = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC",
            "PATH": "/usr/bin:/bin", "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9"}


def _script():
    spec = importlib.util.spec_from_file_location("main_config_fixtures", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIXTURES = _script()
# (version, variant) -> why `main`'s result is not the one to match (a row in contracts/intended/REASONS.md).
INTENDED: dict[tuple[int, str], str] = {}
CASES = [pytest.param(v, k, marks=pytest.mark.xfail(reason=INTENDED[(v, k)], strict=True))
         if (v, k) in INTENDED else (v, k) for v in FIXTURES.VERSIONS for k in FIXTURES.VARIANTS]


@pytest.fixture(scope="module")
def fixtures(tmp_path_factory: pytest.TempPathFactory) -> Path:
    given = os.environ.get("HERMES_CONFIG_FIXTURES")
    if given:
        return Path(given)
    out = tmp_path_factory.mktemp("config-fixtures")
    env = dict(os.environ, HERMES_MAIN=str(CHECKOUT), MAIN_PYTHON=str(venv() / "bin" / "python"))
    done = subprocess.run([sys.executable, str(SCRIPT), str(out)], env=env, capture_output=True, text=True,
                          timeout=3600, check=False)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    return out


def start(root: Path, argv: list[str], *, main: bool) -> tuple[str, str, int]:
    env = dict(BASE_ENV, HOME=str(root / "u"), HERMES_HOME=str(root / "h"))
    if main:
        base = environment()
        env.update({k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
        command, cwd = [str(hermes()), *argv], CHECKOUT
    else:
        command, cwd = [str(NEW), *argv], REPO
    done = subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=180, check=False)
    return done.stdout, done.stderr, done.returncode


def snapshot(home: Path) -> dict[str, bytes | None]:
    found: dict[str, bytes | None] = {}
    for dirpath, dirs, files in os.walk(home):
        found.update({os.path.join(dirpath, d): None for d in dirs})
        found.update({os.path.join(dirpath, f): Path(dirpath, f).read_bytes() for f in files})
    return found


def config_data(home: Path, root: Path) -> dict:
    path = home / "config.yaml"
    return parse(path.read_text(encoding="utf-8").replace(str(root), "<ROOT>")) if path.exists() else {}


def env_data(home: Path) -> dict[str, str]:
    path = home / ".env"
    return dict(EnvFile.parse(path.read_bytes()).raw) if path.exists() else {}


def souls(home: Path) -> list[Path]:
    """Every profile's SOUL.md, relative to the home."""
    found = [Path("SOUL.md")] if (home / "SOUL.md").is_file() else []
    profiles = home / "profiles"
    if profiles.is_dir():
        found += [p.relative_to(home) for p in sorted(profiles.glob("*/SOUL.md"))]
    return found


def backups(home: Path, name: str) -> list[Path]:
    return sorted(home.glob(f"{name}.bak-*"))


def delta(new: object, old: object, path: str = "") -> list[str]:
    """Each path where the rewrite's data differs from main's, with both values."""
    if isinstance(new, dict) and isinstance(old, dict):
        return [line for key in dict.fromkeys([*new, *old])
                for line in delta(new.get(key, "<absent>"), old.get(key, "<absent>"), f"{path}.{key}")]
    return [] if new == old and type(new) is type(old) else [f"{path or '.'}: rewrite {new!r} main {old!r}"]


def shown(text: str, root: Path, install: Path) -> str:
    text = text.replace(str(root), "<ROOT>").replace(str(install), "<INSTALL>")
    return re.sub(r"[ \t]+$", "", text, flags=re.MULTILINE)


@pytest.mark.parametrize(("version", "variant"), CASES)
def test_upgrade_matches_main(version: int, variant: str, fixtures: Path, tmp_path: Path) -> None:
    source = fixtures / f"v{version}" / variant
    assert source.is_dir(), f"no fixture home {source}"
    roots = {side: tmp_path / side for side in ("main", "new")}
    for root in roots.values():
        shutil.copytree(source, root / "h", symlinks=True)
        (root / "u").mkdir()
    old, new = roots["main"], roots["new"]

    _out, err, code = start(new, ["config", "path"], main=False)
    assert code == 0, err
    first = snapshot(new / "h")
    _out, err, code = start(new, ["config", "path"], main=False)
    assert code == 0, err
    assert snapshot(new / "h") == first, "the rewrite's second start changed the home"
    _out, err, code = start(old, ["config", "path"], main=True)
    assert code == 0, err

    assert not (found := delta(config_data(new / "h", new), config_data(old / "h", old))), found
    assert not (found := delta(env_data(new / "h"), env_data(old / "h"))), found
    stamp = parse((source / "config.yaml").read_text(encoding="utf-8")).get("_config_version")
    curator = (new / "h/logs/curator").is_dir()
    if isinstance(stamp, int) and stamp < 23:  # the pass crossed v23, which gives the curator its folder
        assert curator == (old / "h/logs/curator").is_dir()
    else:  # main's start seeds the folder whatever the stamp: home seeding, not the upgrade
        assert curator == (source / "logs/curator").is_dir()
    for soul in souls(source):
        text = (source / soul).read_text(encoding="utf-8-sig")
        if text.replace("\r\n", "\n").strip() in SEEDED_SOULS:  # main's start rewrites a seeded text in place
            assert (new / "h" / soul).read_bytes() == (source / soul).read_bytes(), soul
        else:
            assert (new / "h" / soul).read_bytes() == (old / "h" / soul).read_bytes(), soul

    if (new / "h/config.yaml").read_bytes() != (source / "config.yaml").read_bytes():
        assert [p.read_bytes() for p in backups(new / "h", "config.yaml")] == [(source / "config.yaml").read_bytes()]
        if (source / ".env").exists():
            assert [p.read_bytes() for p in backups(new / "h", ".env")] == [(source / ".env").read_bytes()]
        assert backups(old / "h", "config.yaml"), "main kept no copy of a config it upgraded"

    mine = start(new, ["config", "show"], main=False)
    if mine[2] == 69:
        pytest.skip(mine[1].strip())
    theirs = start(old, ["config", "show"], main=True)
    assert CHECKOUT is not None
    assert (shown(mine[0], new, REPO), mine[2]) == (shown(theirs[0], old, CHECKOUT), theirs[2])
