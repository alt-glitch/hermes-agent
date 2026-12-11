"""Properties of `hermes backup` and `hermes import` over generated homes and archives.

BK-1 round trip: a home backed up and imported into an empty home comes back file for file with the
same bytes, less exactly the paths the exclusion rule names; nothing else appears.

BK-2 a damaged archive changes nothing (`main` #121258: `namelist()` passed, a rotten member broke
the restore half way, after earlier members had replaced the user's files).

PP-13 (`notes/bugclasses/profiles-paths.md`) and containment: whatever the member names and the
links already in the home, nothing is written or chmodded outside the home, and credential files
arrive owner-only whatever mode the archive recorded.

The handlers run in-process (one `hermes` process per example would make these minutes long); the
integration and differential tests drive the real process.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import stat
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.home import Home
from hermes.services.backup import backup_command, import_command

NAMES = ["config.yaml", ".env", "auth.json", "a.md", "x", "node_modules", "backups", "cache", "images", "skills",
         "profiles", "work", "models", "installs", "gateway.pid", "state.db-wal", "z.pyc", "hermes-agent"]
CREDENTIALS = {".env", "auth.json", "vault.key"}


def call(handler, home: Path, user: Path, **args: object) -> tuple[int, str]:
    ctx = SimpleNamespace(home=Home.at(home), environ={"HOME": str(user)}, args=argparse.Namespace(**args))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = handler(ctx)
    return code, out.getvalue()


def tree(root: Path) -> dict[str, bytes]:
    out = {}
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            path = Path(dirpath) / name
            if stat.S_ISREG(path.lstat().st_mode):
                out[path.relative_to(root).as_posix()] = path.read_bytes()
    return out


def build(root: Path, files: dict[tuple[str, ...], bytes]) -> None:
    for parts, data in files.items():
        path = root.joinpath(*parts)
        if any(p.is_file() for p in [*path.parents][: len(parts) - 1]):
            continue  # a name used both as a file and a folder: keep the first
        if path.is_dir():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


paths = st.lists(st.sampled_from(NAMES), min_size=1, max_size=4).map(tuple)
homes = st.dictionaries(paths, st.binary(max_size=64), min_size=1, max_size=12)


def left_out(rel: str) -> bool:
    """The exclusion rule restated for this alphabet (independent of `_rules`): what a round trip loses."""
    parts = tuple(rel.split("/"))
    folders, name = parts[:-1], parts[-1]
    inner = parts[2:] if len(parts) >= 3 and parts[0] == "profiles" else parts  # within its profile home
    return (any(f in ("node_modules", "backups") for f in folders)
            or folders[:1] == ("hermes-agent",)
            or inner[0] in ("models", "installs")
            or (len(inner) >= 2 and inner[0] == "cache" and inner[1] != "images")
            or name in ("gateway.pid", "state.db-wal", "z.pyc", ".backup.lock"))


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(homes)
@example({("cache", "images", "a.md"): b"media", ("cache", "x"): b"rebuilt", ("config.yaml",): b"c"})
@example({("skills", "work", "models", "a.md"): b"skill data", ("models", "x"): b"machine", (".env",): b"k"})
def test_bk1_round_trip_is_the_source_less_the_rule(files: dict[tuple[str, ...], bytes]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src, dst, user = Path(tmp, "src"), Path(tmp, "dst"), Path(tmp, "user")
        build(src, {("config.yaml",): b"model: m\n", **files})
        code, out = call(backup_command, src, user, output=str(Path(tmp, "b.zip")), quick=False, keep=0,
                         routines_paused=False)
        assert code == 0, out
        code, out = call(import_command, dst, user, zipfile=str(Path(tmp, "b.zip")), force=True, keep_host=False,
                         messaging_off=False, routines_paused=False)
        assert code == 0, out
        expected = {rel: data for rel, data in tree(src).items() if not left_out(rel)}
        assert tree(dst) == expected


def archive(path: Path, members: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)


member_names = st.lists(st.sampled_from(["config.yaml", "a.md", "memories", "skills", "b.txt"]), min_size=1,
                        max_size=3).map("/".join)


@settings(max_examples=60, deadline=None)
@given(st.dictionaries(member_names, st.binary(min_size=200, max_size=400), min_size=1, max_size=6),
       st.data())
@example({"config.yaml": b"c" * 200, "memories/a.md": b"m" * 200}, None)
def test_bk2_a_damaged_archive_changes_nothing(members: dict[str, bytes], data: st.DataObject | None) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        zpath, home, user = Path(tmp, "a.zip"), Path(tmp, "home"), Path(tmp, "user")
        members = {"config.yaml": b"c" * 200, **members}
        archive(zpath, members)
        names = sorted(members)
        victim = names[-1] if data is None else data.draw(st.sampled_from(names))
        with zipfile.ZipFile(zpath) as zf:
            info = zf.getinfo(victim)
        raw = bytearray(zpath.read_bytes())
        start = info.header_offset + 30 + len(info.filename.encode())
        raw[start + info.compress_size // 2] ^= 0x55
        zpath.write_bytes(bytes(raw))
        build(home, {("config.yaml",): b"mine", ("a.md",): b"mine too", ("skills", "b.txt"): b"kept"})
        before = tree(home)
        code, out = call(import_command, home, user, zipfile=str(zpath), force=True, keep_host=False,
                         messaging_off=False, routines_paused=False)
        assert code == 1, out
        assert "nothing was restored" in out
        assert tree(home) == before


hostile = st.lists(st.sampled_from(["..", "a", "memories", "C:", "", ".", "\\..", "skills", ".env", "auth.json"]),
                   min_size=1, max_size=4).map("/".join)


@settings(max_examples=80, deadline=None)
@given(st.dictionaries(hostile, st.binary(max_size=16), min_size=1, max_size=8),
       st.sampled_from(["memories", "skills", None]), st.sampled_from([0o644, 0o666, 0o755]))
@example({"memories/.env": b"K=v", "../x": b"no"}, "memories", 0o644)
@example({".env": b"K=v", "a/auth.json": b"{}"}, None, 0o666)
def test_pp13_nothing_lands_outside_and_credentials_are_owner_only(members: dict[str, bytes], linked: str | None,
                                                                 mode: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        outside, home, user = Path(tmp, "outside"), Path(tmp, "home"), Path(tmp, "user")
        outside.mkdir()
        (outside / "sentinel").write_bytes(b"s")
        os.chmod(outside, 0o755)
        home.mkdir()
        if linked:
            (home / linked).symlink_to(outside)
        zpath = Path(tmp, "h.zip")
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("config.yaml", "c")
            for name, data in members.items():
                info = zipfile.ZipInfo(name)
                info.external_attr = (stat.S_IFREG | mode) << 16
                info.create_system = 3
                zf.writestr(info, data)
        call(import_command, home, user, zipfile=str(zpath), force=True, keep_host=False, messaging_off=False,
             routines_paused=False)
        assert sorted(p.name for p in Path(tmp).iterdir()) == ["h.zip", "home", "outside"]
        assert tree(outside) == {"sentinel": b"s"} and stat.S_IMODE(outside.stat().st_mode) == 0o755
        for dirpath, _dirs, names in os.walk(home):
            for name in names:
                path = Path(dirpath) / name
                if name in CREDENTIALS and not path.is_symlink():
                    assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0, path
