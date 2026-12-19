"""From an editable bundle to one turn. No model, credentials, network or live gateway involved."""

import json
import os
import subprocess
import sys
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest
from tests.integration.rpc_slash import TABLE as TERMINAL
from tests.integration.rpc_slash import terminal_host
from tests.integration.test_rpc_settings import Client
from tests.integration.test_session_preload import profile, skill

from hermes.agent import Session, SessionOptions
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.gateway.inbound.ledger import Ledger
from hermes.gateway.types import ChatRef, ChatType, Inbound, ReplyTarget, Sender, ids
from hermes.slash import Effect, Host, Surface, dispatch
from hermes.slash.skills import bundles, chat_command, invocation


@dataclass
class _SkillHost:
    """What a skill command reads of its host (`slash.skills.chat_command`): the profile, its folder, settings."""

    path: Path
    config: Mapping[str, Any] = field(default_factory=dict)
    surface: Surface = Surface.CLI

    @property
    def home(self) -> Home:
        return Home.at(self.path)

    @property
    def cwd(self) -> Path:
        return self.path

    @property
    def environ(self) -> Mapping[str, str]:
        return {"HOME": str(self.path.parent)}


def cli(home: Path, *args: str, text: str = "") -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "HERMES_HOME": str(home), "HERMES_BUNDLES_DIR": str(home / "skill-bundles")}
    return subprocess.run([str(Path(sys.executable).with_name("hermes")), "bundles", *args], cwd=home,
                          env=env, text=True, capture_output=True, input=text, timeout=30, check=False)


def test_create_show_and_delete_share_the_discovered_file(tmp_path: Path) -> None:
    name = "Turn Notes"
    assert cli(tmp_path, "create", name, text="trip\n").returncode == 1
    assert not bundles(tmp_path, {})
    result = cli(tmp_path, "create", name, "-d", "Notebook", "-i", "Count.", text="trip\nnight\n\n")
    assert result.returncode == 0 and "/turn-notes" in result.stdout
    path = tmp_path / "skill-bundles/turn-notes.yaml"
    before = path.read_bytes()
    assert "/turn-notes" in cli(tmp_path).stdout
    assert "Notebook" in cli(tmp_path, "list").stdout
    shown = cli(tmp_path, "show", "turn-notes")
    assert all(part in shown.stdout for part in ("Count.", "trip", "night"))
    assert cli(tmp_path, "create", name, "-s", "later").returncode == 1
    assert path.read_bytes() == before
    assert cli(tmp_path, "create", name, "-s", "later", "-s", "next", "--force").returncode == 0
    assert bundles(tmp_path, {})["/turn-notes"].skills == ("later", "next")
    path.rename(path.with_suffix(".yml"))
    assert "1 bundle(s) loaded" in cli(tmp_path, "reload").stdout
    assert cli(tmp_path, "delete", name).returncode == 0
    assert not bundles(tmp_path, {})
    assert cli(tmp_path, "delete", name).returncode == 1


def test_one_creator_wins_and_force_does_not_overwrite_a_link(tmp_path: Path) -> None:
    def create(name: str) -> int:
        return cli(tmp_path, "create", "map", "-s", name).returncode

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, ["north", "south"]))
    assert sorted(results) == [0, 1]
    bundle = bundles(tmp_path, {})["/map"]
    assert bundle.skills == (("north",) if results[0] == 0 else ("south",))
    target = tmp_path / "other"
    bundle.path.rename(target)
    original = target.read_bytes()
    bundle.path.symlink_to(target)
    assert cli(tmp_path, "create", "map", "-s", "later", "--force").returncode == 1
    assert target.read_bytes() == original


def test_bundle_wins_its_slug_tracks_same_size_edits_and_rechecks_permissions(tmp_path: Path) -> None:
    home, env = profile(tmp_path)
    skill(home, "trail", "Wrong instructions.")
    skill(home, "trip", "Find the bridge.")
    skill(home, "camp", "Find the tents.")
    skill(home, "secret", "Should never load.")
    folder = tmp_path / "skill-bundles"
    folder.mkdir()
    template = "skills: [{0}, secret, missing, {0}]\ninstruction: Take a torch.\n"
    path = folder / "trail.yaml"
    path.write_text(template.format("trip"))
    (folder / "broken.yaml").write_text("skills: [")
    (folder / "new.yaml").write_text(template.format("trip"))
    with terminal_host(tmp_path, environ=env) as host:   # the terminal UI's table, as commands.run dispatches
        assert "/trail" in dispatch("/bundles", host, TERMINAL).plain()
        assert dispatch("/new", host, TERMINAL).effect is not Effect.SKILL
        reply = dispatch("/trail walk", host, TERMINAL)
    assert reply.effect is Effect.SKILL and reply.payload == "/trail walk"
    assert not (tmp_path / "skills/.usage.json").exists()
    with Session.open(home, environ=env, cwd=tmp_path, options=SessionOptions(platform="desktop")) as session:
        before = path.stat()
        path.write_text(template.format("camp"))
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        config = ConfigStore(tmp_path)
        config.set(("skills", "disabled"), ["secret"])
        block = invocation(reply.payload, session.skill_context())
        assert block.count("Find the tents.") == 1
        assert "Take a torch." in block and "missing" in block and "secret" in block
        assert not any(part in block for part in ("Should never load.", "Find the bridge.", "Wrong instructions."))
        config.set(("skills", "disabled"), ["secret", "camp"])
        with pytest.raises(ValueError, match="unavailable"):
            invocation(reply.payload, session.skill_context())
    records = json.loads((tmp_path / "skills/.usage.json").read_text())
    assert list(records) == ["camp"] and records["camp"]["use_count"] == 1


def test_stack_stops_at_an_absolute_path_or_duplicate_and_respects_the_limit(tmp_path: Path) -> None:
    home, env = profile(tmp_path)
    keys = [f"walk-{n}" for n in range(6)]
    for key in keys:
        skill(home, key, f"Body {key}.")
    with Session.open(home, environ=env, cwd=tmp_path) as session:
        ctx = session.skill_context()
        assert invocation("/walk_0 /walk-1 /tmp/path /walk-2", ctx).count("Body ") == 2
        assert invocation("/walk-0 /walk-0 /walk-1", ctx).count("Body ") == 1
        block = invocation(" ".join("/" + key for key in keys), ctx)
        assert block.count("Body ") == 5 and "Body walk-5." not in block


def test_desktop_lists_one_command_and_does_not_launch_the_shadowed_skill(tmp_path: Path) -> None:
    home, _ = profile(tmp_path)
    skill(home, "travel", "An individual guide.")
    folder = tmp_path / "skill-bundles"
    folder.mkdir()
    (folder / "travel.yml").write_text("skills: [travel]\ndescription: A combined guide.\n")
    client = Client(tmp_path)
    try:
        commands = [c for c in client.ok("commands.list")["commands"] if c["name"] == "travel"]
        assert len(commands) == 1 and commands[0]["description"] == "A combined guide."
        assert not client.ok("skills.list")["skills"][0]["command"]
        assert "/travel" in client.ok("commands.run", {"line": "/bundles", "request": "show"})["output"]
    finally:
        client.close()


def test_replay_keeps_authorized_skill_intent_separate_from_plain_text(tmp_path: Path) -> None:
    db = tmp_path / "messages.db"
    chat = ChatRef("loopback", ids.chat_id("room"), ChatType.DM)
    ledger = Ledger(db)
    try:
        for index, is_skill in enumerate((True, False)):
            inbound = Inbound(chat, Sender(ids.user_id("sender")), ids.platform_message_id(str(index)), "/notes", 0.0)
            request = ledger.admit("loopback", "bot", inbound, ReplyTarget(chat), keep=False)
            assert request
            ledger.bind([request], "s1", inbound, skill=is_skill)
    finally:
        ledger.close()
    reopened = Ledger(db)
    try:
        first, second = reopened.unsent()
        assert first[3].text == second[3].text == "/notes"
        assert first[4] is True and second[4] is False
        reopened.started(first[1])
        assert reopened.unsent() == [second]
    finally:
        reopened.close()


def test_a_builtin_keeps_its_command_and_the_skill_has_an_explicit_route(tmp_path: Path) -> None:
    home, env = profile(tmp_path)
    skill(home, "help", "Include the house style.")
    line = "/skill help My question"
    with terminal_host(tmp_path, environ=env) as host:
        assert dispatch("/help", host, TERMINAL).effect is not Effect.SKILL
        reply = dispatch(line, host, TERMINAL)
    assert reply.effect is Effect.SKILL and reply.payload == line
    assert not (home.path / "skills/.usage.json").exists()
    with Session.open(home, environ=env, cwd=tmp_path) as session:
        ctx = session.skill_context()
        assert invocation(reply.payload, ctx).count("Include the house style.") == 1
        ConfigStore(tmp_path).set(("skills", "disabled"), ["help"])
        with pytest.raises(ValueError, match="unavailable"):
            invocation(reply.payload, session.skill_context())


def test_duplicate_skill_names_require_a_loadable_exact_path(tmp_path: Path) -> None:
    home, env = profile(tmp_path)
    skill(home, "daily/notes", "Only daily notes.")
    skill(home, "week/notes", "Only weekly notes.")
    with Session.open(home, environ=env, cwd=tmp_path) as session:
        ctx = session.skill_context()
        with pytest.raises(ValueError, match="unavailable"):
            invocation("/notes journal", ctx)
        with pytest.raises(ValueError, match=r"daily/notes.*week/notes"):
            invocation("/skill notes journal", ctx)
        selected = invocation("/skill week/notes journal", ctx)
        assert selected.count("Only weekly notes.") == 1 and "Only daily notes." not in selected
        for bad in ("../week/notes", "/week/notes", "week/../../notes", "unknown"):
            with pytest.raises(ValueError, match="unavailable"):
                invocation(f"/skill {bad}", ctx)


def test_a_user_skill_named_skill_keeps_its_shortcode(tmp_path: Path) -> None:
    home, env = profile(tmp_path)
    skill(home, "skill", "User-owned shortcut.")
    skill(home, "help", "Reserved elsewhere.")
    with Session.open(home, environ=env, cwd=tmp_path) as session:
        text = invocation("/skill help me", session.skill_context())
        assert "User-owned shortcut." in text and "Reserved elsewhere." not in text


@pytest.mark.parametrize("change", ["disabled", "selector", "bundle", "body"])
def test_queued_bundle_or_explicit_operation_cannot_be_retargeted(tmp_path: Path, change: str) -> None:
    home, env = profile(tmp_path)
    skill(home, "help", "Help guidance.")
    skill(home, "plain", "Before.")
    path = tmp_path / "skill-bundles/carry.yaml"
    path.parent.mkdir()
    path.write_text("skills: [plain, help]\ninstruction: Before.\n")
    key, args = ("/skill", "help test") if change == "selector" else ("/carry", "test")
    checked = chat_command(cast(Host, _SkillHost(tmp_path)), "loopback", key, args)
    assert checked and checked.revision and not checked.problem
    if change == "selector":
        skill(home, "skill", "Replacement selector.")
    elif change == "disabled":
        ConfigStore(tmp_path).set(("skills", "platform_disabled", "loopback"), ["plain"])
    elif change == "bundle":
        path.write_text("skills: [plain, help]\ninstruction: Edited.\n")
    else:
        skill(home, "plain", "Edited.")
    with (Session.open(home, environ=env, cwd=tmp_path, options=SessionOptions(platform="loopback")) as session,
          pytest.raises(ValueError, match="changed while queued")):
        invocation(f"{key} {args}", session.skill_context(), revision=checked.revision)
    assert not (tmp_path / "skills/.usage.json").exists()


def test_a_stored_skill_retry_reuses_the_original_context_without_rendering_twice(tmp_path: Path,
                                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.agent import UserMessage
    from hermes.agent.conversation import codec
    from hermes.slash.skills import load_invocation
    from hermes.tools.knowledge.skills import preload

    home, env = profile(tmp_path)
    skill(home, "plain", "Original.")
    prompt = "/plain check"
    with Session.open(home, environ=env, cwd=tmp_path) as session:
        ctx = session.skill_context()
        context, revision = load_invocation(prompt, ctx)
        plain = UserMessage.typed(prompt)
        for unbound in (plain, plain.with_context(context), UserMessage.literal(prompt, context)):
            assert unbound.skill is None
        row, metadata = codec.encode_message(plain.with_context(context, skill_revision=revision))
        assert row.content == prompt
        restored = codec.decode(metadata, row.content, row.api_content)
        assert restored and restored.skill and restored.skill.skill_revision == revision

        def unexpected(*args: object, **kwargs: object) -> None:
            pytest.fail("A retry must not repeat inline shell or setup actions.")

        monkeypatch.setattr(preload, "render_block", unexpected)
        again = load_invocation(restored.words, ctx, revision=revision, replay=restored.skill.text)
        assert again == (context, revision)
        skill(home, "plain", "New source.")
        with pytest.raises(ValueError, match="changed"):
            load_invocation(restored.words, ctx, revision=revision, replay=restored.skill.text)
