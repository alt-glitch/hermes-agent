"""A new profile from an existing home (`hermes.core.profiles.clone`), on real homes: what each mode takes and
leaves, what is refused before anything is written, and that a messaging channel never comes along unless asked
(two gateways on one bot token fight over it). The cli's `profile create --clone/--clone-all` comparisons with
`main` (`tests/differential/test_cli_profile_vs_main.py`) hold the same outputs through the command line."""

import os
import socket
import stat
from pathlib import Path

import pytest

from hermes.core.home import Home, ProfileId
from hermes.core.profiles.clone import (
    PLACEHOLDER_ENV,
    CloneMode,
    CloneRefused,
    CloneRequest,
    Refusal,
    build,
    prepare,
)

SOUL = "You are Hermes.\n"
CONFIG = """\
# my settings
model:
  default: some/model
  provider: openrouter
display:
  skin: dark
platforms:
  telegram:
    enabled: true
gateway:
  multiplex_profiles: true
  discord:
    token_ref: x
update:
  installs: {a: 1}
"""
ENV = "OPENROUTER_API_KEY=sk-live\nTELEGRAM_BOT_TOKEN=123:abc\nGATEWAY_ALLOWED_USERS=42\nEMAIL_PASSWORD=pw\n"


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "root"
    root.mkdir()
    (root / "auth.json").write_text("{}")   # the default profile's logins, shared with clones
    return root


def _profile(root: Path, name: str, files: dict[str, str]) -> Home:
    home = Home.of(root, ProfileId.parse(name)) if name != "default" else Home.of(root, ProfileId.DEFAULT)
    home.path.mkdir(parents=True, exist_ok=True)
    for relative, text in files.items():
        (home.path / relative).parent.mkdir(parents=True, exist_ok=True)
        (home.path / relative).write_text(text, encoding="utf-8")
    return home


def _clone(source: Home, launch: Home, staging: Path, **options: object) -> bool:
    prepared = prepare(CloneRequest(source=source, launch=launch, soul=SOUL, **options))
    staging.mkdir()
    return build(staging, prepared)


def _files(folder: Path) -> set[str]:
    return {str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file() or p.is_symlink()}


def test_a_clone_takes_the_identity_and_leaves_the_channels(tmp_path: Path) -> None:
    root = _root(tmp_path)
    source = _profile(root, "work", {"config.yaml": CONFIG, ".env": ENV, "SOUL.md": "Be brief.\n",
                                     "skills/mine/SKILL.md": "x", "skills/mine/__pycache__/a.pyc": "x",
                                     "memories/MEMORY.md": "m", "memories/USER.md": "u", "memories/other.md": "o",
                                     "sessions/s.json": "{}", "import-sync.json": "{}", "logs/agent.log": "l"})
    staging = tmp_path / "new"
    assert _clone(source, source, staging) is False
    taken = _files(staging)
    assert {"config.yaml", ".env", "SOUL.md", "skills/mine/SKILL.md", "memories/MEMORY.md",
            "memories/USER.md"} <= taken
    assert not taken & {"memories/other.md", "sessions/s.json", "import-sync.json", "logs/agent.log",
                        "skills/mine/__pycache__/a.pyc"}
    assert all((staging / d).is_dir() for d in ("memories", "sessions", "skills", "logs", "cron", "workspace"))
    env = (staging / ".env").read_text()
    assert env == "OPENROUTER_API_KEY=sk-live\nEMAIL_PASSWORD=pw\n"   # the bot, the allowlist gone; mail is a tool here
    assert stat.S_IMODE((staging / ".env").stat().st_mode) == 0o600
    config = (staging / "config.yaml").read_text()
    assert "# my settings" in config and "skin: dark" in config
    for gone in ("platforms", "telegram", "multiplex_profiles", "discord", "installs", "update"):
        assert gone not in config, gone
    assert stat.S_IMODE((staging / "config.yaml").stat().st_mode) & 0o007 == 0
    assert (staging / "SOUL.md").read_text() == "Be brief.\n"


def test_kept_channels_come_along_and_sync_imports_when_asked(tmp_path: Path) -> None:
    root = _root(tmp_path)
    source = _profile(root, "work", {"config.yaml": CONFIG, ".env": ENV, "import-sync.json": "{}"})
    staging = tmp_path / "new"
    _clone(source, source, staging, keep_channels=True, sync_imports=True)
    assert (staging / ".env").read_text() == ENV
    assert "telegram" in (staging / "config.yaml").read_text()
    assert "multiplex_profiles" not in (staging / "config.yaml").read_text()   # the multiplexer's flag never
    assert (staging / "import-sync.json").exists()
    assert prepare(CloneRequest(source=source, launch=source, soul=SOUL)).channels_left() == [
        "discord", "telegram"]
    assert prepare(CloneRequest(source=source, launch=source, soul=SOUL, keep_channels=True)).channels_left() == []


def test_a_running_mail_bot_is_a_channel_and_its_keys_stay_behind(tmp_path: Path) -> None:
    root = _root(tmp_path)
    mail = ("EMAIL_ADDRESS=a@b\nEMAIL_IMAP_HOST=i\nEMAIL_PASSWORD=pw\nEMAIL_SMTP_HOST=s\nOPENAI_API_KEY=k\n")
    source = _profile(root, "mail", {".env": mail})
    staging = tmp_path / "new"
    _clone(source, source, staging)
    assert (staging / ".env").read_text() == "OPENAI_API_KEY=k\n"


def test_a_clone_with_no_keys_of_its_own_takes_the_launch_profiles_without_its_bots(tmp_path: Path) -> None:
    root = _root(tmp_path)
    launch = _profile(root, "default", {".env": ENV})
    source = _profile(root, "bare", {"SOUL.md": "s"})
    staging = tmp_path / "new"
    assert _clone(source, launch, staging) is True
    # With no source to ask whether mail runs as a bot, a shared-prefix key counts as a channel key.
    assert (staging / ".env").read_text() == "OPENROUTER_API_KEY=sk-live\n"
    empty = _profile(root, "keyless-launch", {})
    staging2 = tmp_path / "new2"
    assert _clone(source, empty, staging2) is False
    assert (staging2 / ".env").read_text() == PLACEHOLDER_ENV
    assert (staging2 / "SOUL.md").read_text() == "s"


def test_a_source_without_soul_gets_the_default_and_a_seeded_one_is_replaced(tmp_path: Path) -> None:
    root = _root(tmp_path)
    plain = _profile(root, "plain", {})
    staging = tmp_path / "a"
    _clone(plain, plain, staging)
    assert (staging / "SOUL.md").read_text() == SOUL
    seeded = _profile(root, "seeded", {"SOUL.md": "old seed\n"})
    staging = tmp_path / "b"
    _clone(seeded, seeded, staging, seeded_souls=frozenset({"old seed"}))
    assert (staging / "SOUL.md").read_text() == SOUL


def test_clone_all_takes_the_whole_home_but_its_history_runtime_and_bots(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = _profile(root, "work", {
        "config.yaml": "display:\n  skin: dark\nplatforms:\n  slack: {}\n", ".env": ENV, "notes/todo.md": "t",
        "state.db": "db", "sessions/s.json": "{}", "backups/x": "b", "cron/jobs.json": "[]", "checkpoints/c": "c",
        "gateway.pid": "1", "processes.json": "{}", "bot-desktop/env": "e", "gateway-connections.json": "{}",
        "telegram_sessions/x": "t", "pairing/p": "p", "channel_directory.json": "{}",
        "runtime/provider-plugins/a": "a", "runtime/keep": "k", "plugins/p/plugin.yaml": "name: p"})
    (source.path / "linked.md").symlink_to(source.path / "notes" / "todo.md")
    real_config = tmp_path / "elsewhere.yaml"
    real_config.write_text("model: m/x\n")
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(source.path / "agent.sock"))
    try:
        staging = tmp_path / "new"
        _clone(source, source, staging, mode=CloneMode.CLONE_ALL)
    finally:
        sock.close()
    taken = _files(staging)
    assert {"config.yaml", ".env", "notes/todo.md", "linked.md", "runtime/keep", "plugins/p/plugin.yaml"} <= taken
    assert (staging / "linked.md").is_symlink()
    for left in ("state.db", "sessions/s.json", "backups/x", "cron/jobs.json", "checkpoints/c", "gateway.pid",
                 "processes.json", "bot-desktop/env", "gateway-connections.json", "telegram_sessions/x",
                 "pairing/p", "channel_directory.json", "runtime/provider-plugins/a", "agent.sock"):
        assert left not in taken, left
    assert (staging / "sessions").is_dir() and (staging / "cron").is_dir()   # empty, so the clone runs
    assert "slack" not in (staging / "config.yaml").read_text()
    assert "TELEGRAM" not in (staging / ".env").read_text()


def test_clone_all_never_edits_through_a_link(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    real = tmp_path / "real.env"
    real.write_text(ENV)
    source = _profile(root, "work", {})
    (source.path / ".env").symlink_to(real)
    staging = tmp_path / "new"
    _clone(source, source, staging, mode=CloneMode.CLONE_ALL)
    assert not (staging / ".env").is_symlink()
    assert real.read_text() == ENV                       # the source's file is untouched
    assert "TELEGRAM" not in (staging / ".env").read_text()


def test_clone_all_from_the_default_home_leaves_the_installation(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    source = _profile(root, "default", {"hermes-agent/x.py": "x", "profiles/other/config.yaml": "",
                                        "node_modules/a": "a", "bin/hermes": "h", "mine.txt": "m"})
    staging = tmp_path / "new"
    _clone(source, source, staging, mode=CloneMode.CLONE_ALL)
    assert _files(staging) >= {"mine.txt"}
    assert not any(f.startswith(("hermes-agent", "profiles", "node_modules", "bin")) for f in _files(staging))


@pytest.mark.parametrize(("files", "options", "reason"), [
    ({".env": "A=${B}\n"}, {}, Refusal.ENV_REFERENCE),
    ({"config.yaml": "model: [broken\n"}, {}, Refusal.UNREADABLE_CONFIG),
    ({"plugins/p/plugin.yaml": "name: p"}, {}, Refusal.SOURCE_PLUGINS),
    ({"config.yaml": "memory:\n  provider: honcho\n"}, {}, Refusal.MEMORY_PROVIDER),
    ({"auth.json": "{}"}, {"mode": CloneMode.CLONE_ALL}, Refusal.SOURCE_LOGINS),
    ({"vault/x": "v"}, {"mode": CloneMode.CLONE_ALL}, Refusal.SOURCE_LOGINS),
    ({"auth.json": "{}"}, {}, Refusal.COPIES_LOGINS),
    ({}, {"isolated_auth": True}, Refusal.COPIES_LOGINS),
    ({"config.yaml": "model: {provider: x}\n"}, {"launch_config": "model: {provider: p, default: d}\n"},
     Refusal.LAUNCH_MODEL),
    ({}, {"launch_config": "tts:\n  provider: edge\n"}, Refusal.LAUNCH_VOICE),
])
def test_what_this_build_cannot_clone_is_refused_before_anything_is_written(
        tmp_path: Path, files: dict[str, str], options: dict[str, object], reason: Refusal) -> None:
    root = _root(tmp_path)
    launch_config = options.pop("launch_config", None)
    launch = _profile(root, "launcher", {"config.yaml": str(launch_config)} if launch_config else {})
    source = _profile(root, "src", files)
    before = _files(tmp_path)
    with pytest.raises(CloneRefused) as refused:
        prepare(CloneRequest(source=source, launch=launch, soul=SOUL, **options))
    assert refused.value.reason is reason and refused.value.source == source.path
    assert _files(tmp_path) == before


def test_a_missing_source_is_refused(tmp_path: Path) -> None:
    root = _root(tmp_path)
    launch = _profile(root, "default", {})
    with pytest.raises(CloneRefused) as refused:
        prepare(CloneRequest(source=Home.of(root, ProfileId.parse("ghost")), launch=launch, soul=SOUL))
    assert refused.value.reason is Refusal.SOURCE_MISSING


def test_a_clone_config_is_upgraded_to_this_schema_owner_only(tmp_path: Path) -> None:
    root = _root(tmp_path)
    source = _profile(root, "old", {"config.yaml": "_config_version: 52\ndisplay:\n  skin: dark\n"})
    os.chmod(source.path / "config.yaml", 0o644)
    staging = tmp_path / "new"
    _clone(source, source, staging)
    text = (staging / "config.yaml").read_text()
    assert "_config_version: 52" not in text and "skin: dark" in text
    assert stat.S_IMODE((staging / "config.yaml").stat().st_mode) == 0o600
    needs_effects = _profile(root, "older", {"config.yaml": "_config_version: 40\n"})
    with pytest.raises(CloneRefused) as refused:
        prepare(CloneRequest(source=needs_effects, launch=needs_effects, soul=SOUL))
    assert refused.value.reason is Refusal.NEEDS_EFFECTS
    whole = tmp_path / "whole"
    _clone(source, source, whole, mode=CloneMode.CLONE_ALL)   # a whole-home copy stays as it was
    assert "_config_version: 52" in (whole / "config.yaml").read_text()
