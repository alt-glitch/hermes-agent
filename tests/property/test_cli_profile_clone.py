"""PP-13: a clone's credentials are owner-only, and no mode change lands outside the Hermes home.

Hypothesis builds a source home whose `.env` and config.yaml have any mode, are plain files or
links to a sentinel file outside the home (or a dangling link), and clones it with `--clone`,
`--clone-from` or `--clone-all` through the real command entry. Afterwards the clone's `.env` is
owner-only, its config.yaml gives others nothing, the sentinel keeps its mode and bytes, and the
source is byte-for-byte and mode-for-mode what it was.

Reproduced counterexample class (main before 2f23ce707c): `--clone-all` copied a `.env` with the
source's loose mode (`0644`), so the clone's keys were readable by every account on the machine;
the `@example` clones a world-readable `.env` that way. A linked `.env` must be copied, never
chmod-ed through the link (the sentinel would turn owner-only).
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import stat
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.cli.argv import scan
from hermes.cli.entry import run

FORMS = {"clone": ["--clone"], "clone-from": ["--clone-from", "src"], "clone-all": ["--clone-all"],
         "clone-all-from": ["--clone-all", "--clone-from", "src"]}
SHAPES = ["file", "link", "dangling"]
file_modes = st.sampled_from([0o600, 0o640, 0o644, 0o660, 0o664, 0o666, 0o700, 0o755, 0o777])


def snapshot(folder: Path) -> dict[str, tuple]:
    found = {}
    for path in sorted(folder.rglob("*")):
        info = path.lstat()
        content = os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else b""
        found[str(path.relative_to(folder))] = (stat.S_IFMT(info.st_mode), stat.S_IMODE(info.st_mode), content)
    return found


def place(path: Path, shape: str, text: str, mode: int, outside: Path) -> None:
    if shape == "file":
        path.write_text(text)
        path.chmod(mode)
    elif shape == "link":
        target = outside / f"{path.name}.target"
        target.write_text(text)
        target.chmod(mode)
        path.symlink_to(target)
    else:
        path.symlink_to(outside / "missing")


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(form=st.sampled_from(sorted(FORMS)), env_shape=st.sampled_from(SHAPES), env_mode=file_modes,
       config_shape=st.sampled_from(SHAPES), config_mode=file_modes,
       channels=st.booleans())
@example(form="clone-all", env_shape="file", env_mode=0o644, config_shape="file", config_mode=0o644, channels=False)
def test_clone_credentials_are_owner_only(form: str, env_shape: str, env_mode: int, config_shape: str,
                                          config_mode: int, channels: bool) -> None:
    case = Path(tempfile.mkdtemp(prefix="pp13-", dir=os.environ.get("PP13_TMP")))
    try:
        root, account, outside = case / "h", case / "u", case / "outside"
        for folder in (root, account, outside):
            folder.mkdir()
        source = root / "profiles" / "src" if form.endswith("-from") else root
        source.mkdir(parents=True, exist_ok=True)
        (root / "config.yaml").write_text("_config_version: 57\n") if source != root else None
        place(source / ".env", env_shape, "OPENAI_API_KEY=sk-1\nTELEGRAM_BOT_TOKEN=1:a\n", env_mode, outside)
        place(source / "config.yaml", config_shape, "model: m\nplatforms:\n  telegram: {}\n", config_mode, outside)
        (source / "SOUL.md").write_text("soul\n")
        before_source, before_outside = snapshot(source), snapshot(outside)
        argv = ["profile", "create", "work", *FORMS[form], "--no-alias", *(["--clone-channels"] if channels else [])]
        environ = {"HOME": str(account), "HERMES_HOME": str(root), "PATH": "/usr/bin:/bin"}
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = run(scan(argv), environ)
        assert code == 0
        clone = root / "profiles" / "work"
        env, config = clone / ".env", clone / "config.yaml"
        assert not env.is_symlink() and stat.S_IMODE(env.stat().st_mode) & 0o077 == 0
        if os.path.lexists(config):
            assert not config.is_symlink() and stat.S_IMODE(config.stat().st_mode) & 0o007 == 0
        assert snapshot(outside) == before_outside
        after_source = {k: v for k, v in snapshot(source).items() if not k.startswith("profiles")}
        assert after_source == {k: v for k, v in before_source.items() if not k.startswith("profiles")}
    finally:
        subprocess_safe_rmtree(case)


def subprocess_safe_rmtree(case: Path) -> None:
    for path in case.rglob("*"):
        with contextlib.suppress(OSError):
            if path.is_dir() and not path.is_symlink():
                path.chmod(0o700)
    shutil.rmtree(case, ignore_errors=True)
