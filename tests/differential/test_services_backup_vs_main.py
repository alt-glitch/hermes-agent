"""`hermes backup` and `hermes import` against `main`: the same screens and exit codes for the same
inputs, and each program's archive restores with the other.

`main` boots before it runs a command (it seeds `SOUL.md`, `logs/`, `memories/` ...), so each case
gives `main` and this tree their own copy of the same generated home, and screens are compared
line by line where they report the same facts.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from main_tree import environment, hermes, launcher, requires_main

pytestmark = requires_main
NEW = Path(sys.executable).parent / "hermes"


def run(which: str, home: Path, user: Path, *args: str, stdin: str = "") -> tuple[int, str]:
    env = {"HOME": str(user), "LC_ALL": "C.UTF-8", "NO_COLOR": "1", "TERM": "dumb", "TZ": "UTC"}
    if which == "main":
        env |= environment() | {"BENCH_HOME": str(home), "BENCH_CWD": str(user)}
        argv = [str(launcher()), str(hermes()), *args]
    else:
        env |= {"HERMES_HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        argv = [str(NEW), *args]
    env["HERMES_HOME"] = str(home)
    user.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(argv, env=env, input=stdin, capture_output=True, text=True, timeout=300, check=False)
    return proc.returncode, proc.stdout


def home(root: Path) -> Path:
    for rel, text in {"config.yaml": "model:\n  default: m\n", ".env": "K=v\n", "SOUL.md": "soul\n",
                      "skills/a/SKILL.md": "---\nname: a\n---\n", "memories/MEMORY.md": "m\n",
                      "profiles/work/config.yaml": "model: w\n", "cron/jobs.json": '{"jobs": []}',
                      "node_modules/x/a.js": "x", "gateway.pid": "1", "cache/images/p.png": "img"}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    conn = sqlite3.connect(root / "state.db")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("CREATE TABLE sessions(id); CREATE TABLE messages(id); INSERT INTO sessions VALUES (1);")
    conn.close()
    return root


def pair(tmp: Path) -> dict[str, tuple[Path, Path]]:
    return {w: (tmp / w / "home", tmp / w / "user") for w in ("main", "ours")}


@pytest.mark.parametrize("case", ["missing", "not-zip", "not-a-backup", "empty-zip", "decline", "eof", "damaged"])
def test_import_refusals_read_as_mains(tmp_path: Path, case: str) -> None:
    archive = tmp_path / "in.zip"
    if case == "not-zip":
        archive.write_text("hello")
    elif case == "not-a-backup":
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("notes.txt", "x")
    elif case == "empty-zip":
        zipfile.ZipFile(archive, "w").close()
    elif case in ("decline", "eof", "damaged"):
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("config.yaml", "model: x\n" * 50)
            zf.writestr("memories/MEMORY.md", "remember\n" * 50)
        if case == "damaged":
            raw = bytearray(archive.read_bytes())
            info = zipfile.ZipFile(archive).getinfo("memories/MEMORY.md")
            raw[info.header_offset + 30 + len(info.filename) + 2] ^= 0xFF
            archive.write_bytes(bytes(raw))
    results = {}
    for which, (h, user) in pair(tmp_path).items():
        h.mkdir(parents=True)
        if case in ("decline", "eof"):
            (h / "config.yaml").write_text("mine\n")
        stdin = "n\n" if case == "decline" else ""
        flags = ["--force"] if case == "damaged" else []
        results[which] = run(which, h, user, "import", str(archive), *flags, stdin=stdin)
    assert results["ours"][0] == results["main"][0]
    assert results["ours"][1].replace(str(tmp_path / "ours"), "@") == results["main"][1].replace(
        str(tmp_path / "main"), "@")


def _report(out: str) -> list[str]:
    """The lines that state facts both programs share (sizes and seconds differ by machine and code)."""
    keep = ("Backing up", "Backup complete", "  Files:", "Restore with", "  Target:", "Backup contains", "Target:",
            "Checking", "Importing", "Done.", "To re-enable", "  hermes -p", "Note: The hermes-agent")
    return [line for line in out.splitlines() if line.startswith(keep)]


def test_backup_and_import_screens_and_files_match_main(tmp_path: Path) -> None:
    source = home(tmp_path / "src")
    outputs = {}
    for which, (h, user) in pair(tmp_path).items():
        shutil.copytree(source, h)
        code, out = run(which, h, user, "backup", "-o", str(tmp_path / f"{which}.zip"), "-k", "0")
        outputs[which] = (code, out)
    main_members = set(zipfile.ZipFile(tmp_path / "main.zip").namelist())
    our_members = set(zipfile.ZipFile(tmp_path / "ours.zip").namelist())
    # `main` archives what its own boot wrote into the home just before (its logs); nothing else differs.
    assert {m for m in main_members - our_members if not m.startswith("logs/")} == set()
    assert our_members - main_members == set()
    assert outputs["ours"][0] == outputs["main"][0] == 0
    for which in ("main", "ours"):  # each archive into the other program, then into its own
        for importer in ("main", "ours"):
            target = tmp_path / f"{which}-by-{importer}"
            code, out = run(importer, target, tmp_path / f"u-{which}-{importer}", "import",
                            str(tmp_path / f"{which}.zip"))
            assert code == 0, out
            outputs[f"{which}-by-{importer}"] = (code, out)
            members = {m for m in zipfile.ZipFile(tmp_path / f"{which}.zip").namelist() if m != "gateway.pid"}
            if importer == "main":  # `main` archives the bots' media under cache/ and never restores it
                assert not (target / "cache" / "images" / "p.png").exists()
                members = {m for m in members if not m.startswith("cache/")}
            for member in members:
                restored = target / member
                assert restored.is_file(), member
                if member.endswith(".db"):
                    continue
                assert restored.read_bytes() == zipfile.ZipFile(tmp_path / f"{which}.zip").read(member), member
            assert stat.S_IMODE((target / ".env").stat().st_mode) == 0o600
            assert sqlite3.connect(target / "state.db").execute("SELECT COUNT(*) FROM sessions").fetchone() == (1,)
    for which in ("ours", "main"):
        ours = _report(outputs[f"{which}-by-ours"][1].replace(str(tmp_path / f"{which}-by-ours"), "@"))
        theirs = _report(outputs[f"{which}-by-main"][1].replace(str(tmp_path / f"{which}-by-main"), "@"))
        assert ours == theirs
        restored = {who: int(outputs[f"{which}-by-{who}"][1].split("Import complete: ")[1].split()[0])
                    for who in ("ours", "main")}
        assert restored["ours"] == restored["main"] + 1  # `main` leaves out the media
        assert "Preserved" not in outputs[f"{which}-by-ours"][1]
        assert "Preserved 1 runtime state file(s)" in outputs[f"{which}-by-main"][1]
