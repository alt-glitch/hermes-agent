"""`hermes doctor` on home shapes found in long-lived real homes: sign-ins, a state.db, named profiles
with alias wrappers, a Webapp setting, an external memory provider, a big checkpoint store.

Each shape made doctor refuse ("not in this build") on a copy of a real home. The homes are private,
so every test builds the same shape with invented values, runs the real `hermes doctor`, and checks
main's rows and that the home is left byte for byte as it was.
"""

import base64
import json
import subprocess
import sys
import time
from pathlib import Path

from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

HERMES = Path(sys.executable).parent / "hermes"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def doctor(tmp_path: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(tmp_path / "h"), "PATH": "/usr/bin:/bin", "NO_COLOR": "1"}
    return subprocess.run([str(HERMES), *argv, "doctor"], env=env, capture_output=True, text=True, timeout=120,
                          check=False)


def section(out: str, title: str) -> list[str]:
    lines = out.splitlines()
    start = lines.index(f"◆ {title}") + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith(("◆ ", "────"))), len(lines))
    return [line.strip() for line in lines[start:end] if line.strip()]


def jwt(exp: float) -> str:
    def part(obj: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{part({'alg': 'none'})}.{part({'exp': int(exp)})}.sig"


def test_sign_ins_are_read_from_the_store_a_named_profile_borrows(tmp_path: Path) -> None:
    """A Codex login in the root's auth.json is the profile's too; a provider with nothing stored
    names the profile in its sign-in command."""
    root = tmp_path / "h"
    write(root / "config.yaml", "model: m-default\n")
    write(root / "profiles" / "work" / "config.yaml", "model: m-work\n")
    login = {"tokens": {"access_token": jwt(time.time() + 3600), "refresh_token": "rt-invented-0001"},
             "auth_mode": "chatgpt"}
    write(root / "auth.json", json.dumps({"version": 1, "providers": {"openai-codex": login}}))
    before = files(root)

    done = doctor(tmp_path, "-p", "work")

    assert "not in this build" not in done.stderr, done.stderr
    assert section(done.stdout, "Auth Providers") == [
        "⚠ Nous Portal auth (not logged in)", "✓ OpenAI Codex auth (logged in)", "⚠ MiniMax OAuth (not logged in)",
        "⚠ xAI OAuth (not logged in)",
        "→ No xAI OAuth credentials stored. Select xAI Grok OAuth (SuperGrok / Premium+) in `hermes model`."]
    assert files(root) == before

    (root / "auth.json").unlink()
    rows = section(doctor(tmp_path, "-p", "work").stdout, "Auth Providers")
    assert ("→ No Codex credentials stored. Run `hermes -p work auth add openai-codex --type oauth` to authenticate."
            in rows)


def test_a_state_db_is_reported_without_writing_beside_it(tmp_path: Path) -> None:
    """main's count, stats and health rows; the WAL database is opened without leaving -wal/-shm."""
    root = tmp_path / "h"
    write(root / "config.yaml", "model: m-default\n")
    db = open_state(root)
    store = SessionStore(db)
    for n in range(3):
        record = SessionRecord(f"s{n}", "cli", "m-default", 100.0 + n, "/work", "default", None, "system", "[]",
                               "custom", "http://127.0.0.1:1/v1")
        store.create(record, MessageRecord("user", f"invented question {n}", 100.0 + n))
    db.close()
    before = files(root)

    done = doctor(tmp_path)

    rows = section(done.stdout, "Directory Structure")
    shown = str(root)
    assert f"✓ {shown}/state.db exists (3 sessions)" in rows
    stats = next(row for row in rows if row.startswith("→ state.db logical size"))
    assert stats.endswith(", WAL 0 B")
    assert "→ 3 messages, 3 sessions, journal_mode=wal, 0 process(es) holding the DB open" in rows
    assert "→ FTS tables: messages_fts, messages_fts_trigram" in rows
    assert not any("write-health" in row or "corrupt" in row for row in rows)
    assert files(root) == before


def test_named_profiles_wrappers_and_a_shared_bot_token(tmp_path: Path) -> None:
    """The Profiles rows: model, `.env`, alias; a wrapper whose profile is gone; a bot token two
    profiles hold, except where the profile turned that platform off."""
    root = tmp_path / "h"
    write(root / "config.yaml", "model: m-default\n")
    write(root / ".env", "TELEGRAM_BOT_TOKEN=123:invented\nDISCORD_BOT_TOKEN=invented-discord\n")
    write(root / "profiles" / "alpha" / "config.yaml", "model:\n  default: m-alpha\n")
    write(root / "profiles" / "alpha" / ".env", "TELEGRAM_BOT_TOKEN=123:invented\n")
    write(root / "profiles" / "beta" / "config.yaml",
          "model: m-beta\nplatforms:\n  discord:\n    enabled: false\n")
    write(root / "profiles" / "beta" / ".env", "DISCORD_BOT_TOKEN=invented-discord\n")
    bin_dir = tmp_path / "u" / ".local" / "bin"
    write(bin_dir / "alpha", '#!/bin/sh\nexec hermes -p alpha "$@"\n')
    write(bin_dir / "gone", '#!/bin/sh\nexec hermes -p gone "$@"\n')
    before = files(root)

    done = doctor(tmp_path)

    rows = section(done.stdout, "Profiles")
    assert rows[:3] == ["✓ 2 profile(s) found", "✓   alpha: m-alpha", "✓   beta: m-beta, no alias"]
    assert ("⚠ Orphan alias: gone → profile 'gone' no longer exists (remove with: hermes profile alias gone "
            "--remove)") in rows
    shared = [row for row in rows if row.startswith("⚠ Duplicate platform credential")]
    assert len(shared) == 1 and "Profiles 'default' and 'alpha' both hold the same telegram credential" in shared[0]
    assert "Profiles 'default' and 'alpha' both hold the same telegram credential" in done.stdout.split("Found")[1]
    assert files(root) == before


def test_a_webapp_setting_and_an_external_memory_provider_are_named_not_refused(tmp_path: Path) -> None:
    """This build serves no Webapp and loads no memory provider plugin: doctor says so, adds no issue."""
    root = tmp_path / "h"
    write(root / "config.yaml", "model: m-default\nwebapp:\n  enabled: true\n")
    write(root / "profiles" / "work" / "config.yaml", "model: m-work\nmemory:\n  provider: invented-memory\n")

    done = doctor(tmp_path, "-p", "work")

    assert section(done.stdout, "Web Surface & Sessions") == [
        "✓ gateway owns sessions",
        "⚠ gateway Webapp not served (webapp.enabled is true; this build's gateway has no Webapp yet)"]
    assert section(done.stdout, "Memory Provider") == [
        "⚠ invented-memory configured but not available (no memory provider plugin is written for this build's "
        "plugin API yet; built-in memory is used)"]
    summary = done.stdout.split("────")[-1]
    assert "Webapp" not in summary and "invented-memory" not in summary


def test_a_checkpoint_store_over_its_cap_is_named(tmp_path: Path) -> None:
    root = tmp_path / "h"
    write(root / "config.yaml", "model: m-default\ncheckpoints:\n  enabled: true\n  max_total_size_mb: 1\n")
    write(root / "checkpoints" / "store" / "HEAD", "ref: refs/heads/main\n")
    write(root / "checkpoints" / "store" / "projects" / "abc.json", json.dumps({"workdir": "/invented"}))
    (root / "checkpoints" / "store" / "objects.pack").write_bytes(b"\0" * (2 << 20))

    rows = section(doctor(tmp_path).stdout, "Directory Structure")

    assert ("⚠ Filesystem checkpoints (/rollback) are on: 2.0 MB across 1 project(s), above the 1 MB cap (one "
            "snapshot per project is always kept). Not using /rollback? `hermes config set checkpoints.enabled false` "
            "then `hermes checkpoints clear`; or lower `checkpoints.retention_days`.") in rows


def test_doctor_checks_each_profiles_own_bot_aliases_without_printing_values(tmp_path: Path) -> None:
    home = tmp_path / "h"
    for folder in (home, home / "profiles/alpha", home / "profiles/beta"):
        write(folder / "config.yaml", "model: local\n")
    token = "private-synthetic-bot"
    write(home / ".env", f"OWNER={token}\nTELEGRAM_BOT_TOKEN=${{OWNER}}\n")
    write(home / "profiles/alpha/.env", f"LOCAL={token}\nTELEGRAM_BOT_TOKEN=${{LOCAL}}\n")
    write(home / "profiles/beta/.env", "TELEGRAM_BOT_TOKEN=${OWNER}\n")
    before = files(home)
    done = doctor(tmp_path)
    assert files(home) == before
    assert token not in done.stdout + done.stderr
    reports = [row for row in section(done.stdout, "Profiles") if row.startswith("⚠ Duplicate platform credential")]
    assert len(reports) == 1
    assert "Profiles 'default' and 'alpha' both hold the same telegram credential" in reports[0]
