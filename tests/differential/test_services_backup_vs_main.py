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


def _agent(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


SOURCE = {
    "config.yaml": "# mine\nmodel:\n  default: gpt-5\nplatforms:\n  telegram:\n    enabled: true\n"
                   "display:\n  skin: mono\ndashboard:\n  port: 1\n",
    ".env": "OPENAI_API_KEY=src\nNOUS_API_KEY=src\nTELEGRAM_BOT_TOKEN=1:a\nDISCORD_BOT_TOKEN=d\n",
    "auth.json": '{"version": 1, "providers": {"openai": {"k": "src"}, "nous": {"k": "src"}}, '
                 '"active_provider": "openai"}',
    "cron/jobs.json": '{"jobs": [{"id": "j1", "name": "daily", "enabled": true, "state": "scheduled", '
                      '"schedule": {"kind": "cron", "expr": "0 9 * * *"}}]}',
    "profiles/work/config.yaml": "platforms:\n  discord:\n    enabled: true\n",
    "profiles/work/.env": "SLACK_BOT_TOKEN=x\n", "skills/a/SKILL.md": "a", "install_id": "SRC", "webapp/t": "src",
}
HOST = {
    "config.yaml": "model:\n  default: hermes-4\n  provider: nous\ndashboard:\n  oauth: true\ncron:\n  max: 2\n"
                   "terminal:\n  backend: docker\n",
    ".env": "NOUS_API_KEY=dst\nHERMES_GATEWAY=on\nAPI_SERVER_KEY=k\nOLD=1\n",
    "auth.json": '{"version": 1, "providers": {"nous": {"k": "dst"}, "anthropic": {"k": "a"}}, '
                 '"active_provider": "nous"}',
    "install_id": "DST", "webapp/t": "dst", "skills/gone/SKILL.md": "g", "profiles/old/config.yaml": "o: 1\n",
    "workspace/f.txt": "w",
}


def _state(home: Path) -> dict[str, object]:
    """What a keep-host import leaves, in terms both programs write alike (data, not formatting or stamps)."""
    import json

    from hermes.core.config import yaml

    skip = ("backups/", "logs/", "installs/", "cache/", "SOUL.md", "memories/", "cron/executions.db", "hooks",
            "pairing")
    files = sorted(p.relative_to(home).as_posix() for p in home.rglob("*") if p.is_file()
                   and not p.name.endswith(".lock") and not p.relative_to(home).as_posix().startswith(skip))
    jobs = json.loads((home / "cron/jobs.json").read_text())["jobs"]
    auth = json.loads((home / "auth.json").read_text())
    auth.pop("updated_at", None)
    return {"files": files, "config": yaml.parse((home / "config.yaml").read_text()),
            "work": yaml.parse((home / "profiles/work/config.yaml").read_text()),
            ".env": (home / ".env").read_text(), "auth": auth, "install_id": (home / "install_id").read_text(),
            "jobs": [{k: j.get(k) for k in ("enabled", "state", "paused_reason", "skip_missed_on_resume")}
                     for j in jobs]}


def test_keep_host_leaves_what_main_leaves_and_its_undo_puts_the_agent_back(tmp_path: Path) -> None:
    source = _agent(tmp_path / "src", SOURCE)
    run("ours", source, tmp_path / "u", "backup", "-o", str(tmp_path / "src.zip"))
    states, screens = {}, {}
    for which in ("main", "ours"):
        host = _agent(tmp_path / which / "home", HOST)
        code, out = run(which, host, tmp_path / which / "user", "import", str(tmp_path / "src.zip"), "--force",
                        "--keep-host", "--messaging-off", "--routines-paused")
        assert code == 0, out
        states[which], screens[which] = _state(host), out
    assert states["ours"] == states["main"]
    for line in ("Keeping what this host set up (--keep-host):", "  config.yaml: model, dashboard, cron",
                 "  .env: API_SERVER_KEY, HERMES_GATEWAY, NOUS_API_KEY", "  auth.json: its Nous Portal sign-in",
                 "Routines paused: 1",
                 "  Left as they are (not in this backup): profile(s) old"):
        assert line in screens["main"].splitlines() and line in screens["ours"].splitlines(), line
    assert "  Removed 1 file(s) the backup does not have." in screens["ours"]  # `main` also removes what its boot made
    switched = {w: set(next(x for x in screens[w].splitlines() if x.startswith("Messaging switched off: "))
                       .removeprefix("Messaging switched off: ").split(", ")) for w in screens}
    assert switched["ours"] == switched["main"] == {"Telegram", "Discord", "Slack"}
    host = tmp_path / "ours" / "home"
    undo = next((host / "backups").glob("pre-transfer-*.zip"))
    code, out = run("ours", host, tmp_path / "ours" / "user", "import", str(undo), "--force", "--keep-host")
    assert code == 0, out
    for rel, text in HOST.items():
        assert (host / rel).read_text() == text, rel
    assert not (host / "profiles" / "work").exists() and not (host / "skills" / "a").exists()


def test_quick_snapshots_hold_what_mains_hold(tmp_path: Path) -> None:
    import json

    source = home(tmp_path / "src")
    for rel in ("kanban/boards/b1/kanban.db", "kanban/boards/b1/workspaces/w.txt", "platforms/pairing/p.json",
                "channel_directory.json", "processes.json"):
        (source / rel).parent.mkdir(parents=True, exist_ok=True)
        (source / rel).write_text("x")
    seen = {}
    for which, (h, user) in pair(tmp_path).items():
        shutil.copytree(source, h)
        code, out = run(which, h, user, "backup", "-q", "-l", "pre")
        assert code == 0, out
        (snap,) = (h / "state-snapshots").iterdir()
        meta = json.loads((snap / "manifest.json").read_text())
        files = sorted(p.relative_to(snap).as_posix() for p in snap.rglob("*") if p.is_file())
        seen[which] = (sorted(meta), sorted(meta["files"]), files, meta["label"], snap.name.endswith("-pre"),
                       [line for line in out.splitlines() if not line.startswith("State snapshot created")
                        and "Restore with" not in line])
    assert seen["ours"][:5] == seen["main"][:5]
    assert [x.replace(str(tmp_path / "ours"), "@") for x in seen["ours"][5]] == \
           [x.replace(str(tmp_path / "main"), "@") for x in seen["main"][5]]
