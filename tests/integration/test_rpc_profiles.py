"""Desktop profile actions through the same local server the CLI can reopen."""

import json
import os
import tarfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    home = tmp_path / ".hermes"
    home.mkdir()
    return home


def test_speech_pins_follow_new_profiles_without_expansion_or_clobbering_a_clone(root: Path) -> None:
    from hermes.core.config.store import ConfigStore

    (root / ".env").write_text("SPEECH_KEY=private-key\n")
    (root / "config.yaml").write_text(
        "tts:\n  provider: openai\n  openai:\n    api_key: ${SPEECH_KEY}\n"
        "stt:\n  provider: groq\nvoice:\n  stop_phrases: [done]\nwake_word:\n  enabled: true\n")
    first = Client(root)
    try:
        first.ok("profiles.create", {"name": "speaker"})
        folder = root / "profiles" / "speaker"
        raw = ConfigStore(folder).user()
        assert raw["tts"]["openai"]["api_key"] == "${SPEECH_KEY}"
        assert raw["stt"]["provider"] == "groq" and "wake_word" not in raw
        assert raw["voice"]["stop_phrases"] == ["done"]
        original = "tts:\n  provider: gemini\nvoice: {}\n"
        (folder / "config.yaml").write_text(original)
        first.ok("profiles.create", {"name": "other", "clone_from": "speaker"})
        cloned = ConfigStore(root / "profiles" / "other").user()
        assert cloned["tts"] == {"provider": "gemini"} and cloned["voice"] == {}
        assert cloned["stt"]["provider"] == "groq"
        assert (folder / "config.yaml").read_text() == original
    finally:
        first.close()


def test_profile_identity_created_and_edited_across_restart(root: Path) -> None:
    first = Client(root)
    try:
        agent = first.ok("profiles.create", {"name": "scout", "display_name": "Pathfinder", "soul": "Scout",
                                             "description": "Maps the terrain."})
        assert agent["display_name"] == "Pathfinder"
        assert agent["description"] == "Maps the terrain."
        folder = root / "profiles" / "scout"
        meta = folder / "profile.yaml"
        with meta.open("a") as write:
            write.write("source: private  # untouched\n")
        saved = first.ok("profiles.update", {"name": "scout", "description": "Reports findings."})
        assert saved["display_name"] == "Pathfinder"
        assert "source: private  # untouched" in meta.read_text()
        assert first.ok("profiles.update", {"name": "default", "display_name": "Workbench"})["name"] == "default"
        ref = {"name": "scout"}
        original = first.ok("profiles.get_soul", ref)
        assert original["content"] == "Scout"
        update = {**ref, "content": "🗺️\n", "revision": original["revision"]}
        revised = first.ok("profiles.set_soul", update)
        assert first.fails("profiles.set_soul", {**update, "content": "stale"}) == "conflict"
        assert (folder / "SOUL.md").read_text() == "🗺️\n"
        assert first.fails("profiles.get_soul", {"name": "gone"}) == "not_found"
        assert first.fails("profiles.get_soul", {"name": ".."}) == "invalid_params"
        first.ok("profiles.create", {"name": "twin", "clone_from": "scout", "soul": "Other"})
        assert (folder / "SOUL.md").read_text() == "🗺️\n"
    finally:
        first.close()
    next_client = Client(root)
    try:
        assert next_client.ok("profiles.get_soul", ref) == revised
        assert next_client.ok("profiles.get_soul", {"name": "twin"})["content"] == "Other"
        profiles = next_client.ok("profiles.list")["profiles"]
        assert profiles[0]["display_name"] == "Workbench"
        assert profiles[1]["description"] == "Reports findings."
    finally:
        next_client.close()


def test_portable_profile_carries_the_interface_and_skills_but_no_login(root: Path, tmp_path: Path) -> None:
    client = Client(root)
    try:
        client.ok("profiles.create", {"name": "guide", "soul": "Hello"})
        source = root / "profiles" / "guide"
        (source / ".env").write_text("PRIVATE=credential")
        (source / "auth.json").write_text("{}")
        (source / "skills" / "route").mkdir()
        (source / "skills" / "route" / "SKILL.md").write_text("Directions")
        if os.name != "nt":
            (source / "desktop.json").symlink_to(source / "SOUL.md")
        appearance = {"mode": "dark", "skin": "violet", "profile_color": "#6255ff",
                      "layout_tree": {"type": "group", "panes": ["chat"]}, "themes": {"violet": {"name": "violet"}}}
        output = tmp_path / "new archive.tgz"
        action = {"name": "guide", "destination": str(output), "desktop": appearance}
        assert client.fails("profiles.export", {**action, "destination": str(source / "SOUL.md")}) == "invalid_params"
        archive = client.ok("profiles.export", action)
        assert archive == {"archive": str(output)}
        assert (source / "SOUL.md").read_text() == "Hello"
        with tarfile.open(output) as bundle:
            assert "guide/auth.json" not in bundle.getnames()
            assert "guide/.env" not in bundle.getnames()
            overlay = bundle.extractfile("guide/desktop.json")
            assert overlay is not None
            assert json.load(overlay)["profileColor"] == "#6255ff"
        assert client.fails("profiles.import", archive) == "conflict"
        imported = client.ok("profiles.import", {**archive, "name": "explorer"})
        assert imported == {"name": "explorer", "desktop": appearance}
        folder = root / "profiles" / "explorer"
        assert (folder / "skills/route/SKILL.md").read_text() == "Directions"
        assert not (folder / ".env").exists()
        assert not (folder / "auth.json").exists()
        assert (source / ".env").read_text() == "PRIVATE=credential"
        assert client.fails("profiles.import", {**archive, "name": "default"}) == "conflict"
        output.write_bytes(b"malformed archive")
        assert client.fails("profiles.import", {**archive, "name": "broken"}) == "invalid_params"
        assert not (root / "profiles/broken").exists()
        assert not (root / "active_profile").exists()
    finally:
        client.close()


def test_default_profile_transfer_keeps_config_readable_when_export_masks_a_yaml_scalar(root: Path,
                                                                                       tmp_path: Path) -> None:
    from hermes.core.config import yaml

    original = "model:\n  default: trial\n  api_key: sk-proj-abcdefghijklmnopqrstuvwx1234 # private\n"
    notes = "notes: |\n  ***\nquoted: '***'\n"
    (root / "config.yaml").write_text(original + notes)
    client = Client(root)
    try:
        output = tmp_path / "default.tar.gz"
        action = {"name": "default", "destination": str(output),
                  "desktop": {"mode": "system", "skin": "nous", "profile_color": None,
                              "layout_tree": None, "themes": {}}}
        archive = client.ok("profiles.export", action)
        with tarfile.open(output) as bundle:
            config = bundle.extractfile("default/config.yaml")
            assert config is not None
            assert b"api_key: *** # private" in config.read()
        assert client.fails("profiles.import", archive) == "conflict"
        client.ok("profiles.import", {**archive, "name": "transferred"})
        text = (root / "profiles/transferred/config.yaml").read_text()
        assert yaml.parse(text)["model"] == {"default": "trial", "api_key": ""}
        assert "# private" in text and text.endswith(notes)
        assert (root / "config.yaml").read_text() == original + notes
    finally:
        client.close()


def test_agent_metadata_conflicts_across_clients_and_survives_rename(root: Path) -> None:
    from hermes.core.config import yaml

    with closing(Client(root)) as first, closing(Client(root)) as second:
        ref = {"name": "work"}
        first.ok("profiles.create", ref)
        meta = root / "profiles" / "work" / "profile.yaml"
        meta.write_text("# custom header\nui_meta:\n  hermes-bots:\n    sectionId: sec-old\n"
                        "    group: Team\n    opaque: abc  # keep me\n  other-plugin: {value: 3}\n"
                        "_ui_meta_revisions: {hermes-bots: 4, other-plugin: 12}\n")
        old = first.ok("profiles.list")["profiles"][1]
        assert old["revision"] == 4 and old["groups"] == ["Team"]
        assert old["section"] == {"id": "sec-old", "name": ""}
        changes = {**ref, "revision": 4, "section": {"id": "sec-client", "name": "Clients"}}
        with ThreadPoolExecutor(2) as pool:
            writers = [pool.submit(client.call, "profiles.update", {**changes, "groups": [label]})
                       for client, label in [(first, "A"), (second, "B")]]
        replies = [writer.result() for writer in writers]
        [winner] = [reply["result"] for reply in replies if "result" in reply]
        [loser] = [reply["error"] for reply in replies if "error" in reply]
        assert loser["data"]["kind"] == "conflict"
        assert winner["revision"] == 5 and winner["section"] == changes["section"]
        before = meta.read_bytes()
        assert first.fails("profiles.update", {**ref, "pinned": True}) == "invalid_params"
        assert first.fails("profiles.update", {**changes, "display_name": "Stale"}) == "conflict"
        assert first.fails("profiles.update", {**ref, "groups": ["x" * 66000], "revision": 5}) == "invalid_params"
        assert meta.read_bytes() == before
        clear = {**ref, "revision": 5, "section": {"id": "", "name": ""}, "pinned": True}
        updated = second.ok("profiles.update", clear)
        assert updated["revision"] == 6 and updated["section"] is None and updated["pinned"]
        assert first.fails("profiles.update", {**changes, "revision": 5}) == "conflict"
        renamed = first.ok("profiles.rename", {**ref, "to": "office"})
        assert renamed["groups"] == winner["groups"] and renamed["revision"] == 6
        assert first.fails("profiles.update", {**clear, "revision": 6}) == "not_found"
        saved = (root / "profiles" / "office" / "profile.yaml").read_text()
        assert "# custom header" in saved and "opaque: abc  # keep me" in saved
        fields = yaml.parse(saved)
        assert fields["ui_meta"]["other-plugin"] == {"value": 3}
        assert fields["ui_meta"]["hermes-bots"]["group"] == winner["groups"][0]
        assert fields["_ui_meta_revisions"] == {"hermes-bots": 6, "other-plugin": 12}


def test_unreadable_agent_metadata_never_overwritten_by_roster_edits(root: Path) -> None:
    with closing(Client(root)) as client:
        path = root / "profile.yaml"
        for text in ["invalid: [", "ui_meta: [bad]", "ui_meta: {hermes-bots: raw}",
                     "_ui_meta_revisions: {hermes-bots: not-a-number}"]:
            path.write_text(text)
            assert client.ok("profiles.list")["profiles"][0]["name"] == "default"
            assert client.fails("profiles.update", {"name": "default", "revision": 0, "pinned": True}) == "conflict"
            assert path.read_text() == text


def test_avatar_updates_follow_agent_metadata_revision(root: Path) -> None:
    from hermes.core.config import yaml

    with closing(Client(root)) as client:
        path = root / "profile.yaml"
        path.write_text("ui_meta:\n  hermes-bots:\n    color: '#00f2f2'\n    shape: orb:17:inv\n"
                        "    pinned: true\n    imageKind: photo\n    unrelated: 'keep'\n")
        first = client.ok("profiles.list")["profiles"][0]
        assert (first["color"], first["shape"]) == ("#00f2f2", "orb:17:inv")
        ref = {"name": "default", "revision": first["revision"]}
        updated = client.ok("profiles.update", {**ref, "color": "#b0124f"})
        assert (updated["color"], updated["shape"]) == ("#b0124f", "orb:17:inv")
        assert yaml.parse(path.read_text())["ui_meta"]["hermes-bots"]["imageKind"] == "photo"
        assert client.fails("profiles.update", {**ref, "shape": "orb:2"}) == "conflict"
        current = {**ref, "revision": updated["revision"]}
        before = path.read_bytes()
        for invalid in [{"shape": "orb:256"}, {"shape": "orb:1:bad"}, {"shape": "orb:-1"},
                        {"color": "url(https://example.com)"}, {"color": "#x0x0x0"}]:
            assert client.fails("profiles.update", {**current, **invalid}) == "invalid_params"
            assert path.read_bytes() == before
        changed = client.ok("profiles.update", {**current, "shape": "orb:255"})
        assert (changed["color"], changed["shape"]) == ("#b0124f", "orb:255")
        meta = yaml.parse(path.read_text())["ui_meta"]["hermes-bots"]
        assert meta["imageKind"] == "shape" and meta["custom"] and meta["pinned"]
        assert meta["unrelated"] == "keep"
        assert client.ok("profiles.list")["profiles"][0] == changed


def test_profile_photo_is_lazy_and_guards_against_outside_replacements(root: Path) -> None:
    import base64

    def png(blob: bytes) -> str:
        return "data:image/png;base64," + base64.b64encode(blob).decode()

    ref = {"name": "default"}
    assets = root / "assets"
    picture = assets / "avatar.png"
    image = b"\x89PNG\r\n\x1a\n" + b"test"
    with closing(Client(root)) as client:
        assert client.ok("profiles.avatar", ref) == {"data": None}
        profile = client.ok("profiles.list")["profiles"][0]
        change = {**ref, "revision": profile["revision"], "avatar": png(image)}
        for invalid in [png(b"not an image"), png(image + bytes(2_000_000)), "data:image/png;base64,***",
                        "data:image/svg+xml;base64,PHN2Zy8+"]:
            assert client.fails("profiles.update", {**change, "avatar": invalid}) == "invalid_params"
            assert not picture.exists()
            assert client.ok("profiles.list")["profiles"][0] == profile
        saved = client.ok("profiles.update", change)
        assert picture.read_bytes() == image
        assert saved["avatar_revision"] and saved["revision"] == profile["revision"] + 1
        assert png(image) not in json.dumps(client.ok("profiles.list"))
        assert client.ok("profiles.avatar", ref) == {"data": png(image)}
        clear = {**ref, "revision": saved["revision"], "avatar": ""}
        assert client.fails("profiles.update", clear) == "conflict"
        picture.write_bytes(image + b"another desktop")
        stale = {**clear, "avatar_revision": saved["avatar_revision"]}
        assert client.fails("profiles.update", stale) == "conflict"
        changed = client.ok("profiles.list")["profiles"][0]
        assert changed["avatar_revision"] != saved["avatar_revision"]
        assert client.fails("profiles.update", {**stale, "avatar": png(image)}) == "conflict"
        assert picture.read_bytes() == image + b"another desktop"
        updated = client.ok("profiles.update", {**clear, "avatar_revision": changed["avatar_revision"]})
        assert updated["avatar_revision"] is None
        assert not picture.exists()
        assert client.ok("profiles.avatar", ref) == {"data": None}


def test_avatar_skips_symlinks_and_migrates_older_photo_types(root: Path, tmp_path: Path) -> None:
    ref = {"name": "default"}
    assets = root / "assets"
    assets.mkdir()
    outside = tmp_path / "avatar.png"
    outside.write_bytes(b"\x89PNG\r\n\x1a\noutside")
    target = assets / "avatar.png"
    target.symlink_to(outside)
    with closing(Client(root)) as client:
        change = {**ref, "revision": 0, "avatar": "data:image/png;base64,iVBORw0KGgo="}
        assert client.ok("profiles.avatar", ref) == {"data": None}
        assert client.fails("profiles.update", change) == "conflict"
        assert outside.read_bytes().endswith(b"outside")
        target.unlink()
        previous = assets / "avatar.jpg"
        previous.write_bytes(b"\xff\xd8\xffhello")
        old = client.ok("profiles.list")["profiles"][0]
        assert client.ok("profiles.avatar", ref)["data"].startswith("data:image/jpeg;")
        client.ok("profiles.update", {**change, "avatar_revision": old["avatar_revision"]})
        assert target.read_bytes() == b"\x89PNG\r\n\x1a\n" and not previous.exists()


def test_avatar_write_restores_original_file_when_metadata_publication_fails(root: Path) -> None:
    from hermes.rpc.handlers import avatars

    assets = root / "assets"
    assets.mkdir()
    original = assets / "avatar.webp"
    blob = b"RIFF\x00\x00\x00\x00WEBP"
    original.write_bytes(blob)
    edit = avatars.change(root, "data:image/png;base64,iVBORw0KGgo=", avatars.revision(root))
    with pytest.raises(OSError, match="storage"), edit:
        assert (assets / "avatar.png").exists()
        raise OSError("storage full")
    assert original.read_bytes() == blob
    assert not (assets / "avatar.png").exists()


def test_screen_auto_open_follows_profile_and_rejects_stale_updates(root: Path) -> None:
    (root / "profile.yaml").write_text("ui_meta:\n  hermes-bots:\n    screenAutoOpen: true\n")
    with closing(Client(root)) as client:
        assert client.ok("profiles.list")["profiles"][0]["screen_auto_open"] is True
        toggle = {"name": "default", "screen_auto_open": False, "revision": 0}
        assert client.ok("profiles.update", toggle)["screen_auto_open"] is False
        assert client.fails("profiles.update", {**toggle, "screen_auto_open": True}) == "conflict"
        assert client.ok("profiles.list")["profiles"][0]["screen_auto_open"] is False


def test_empty_profile_keeps_essential_skills_only_after_sync_and_cannot_be_a_clone(root: Path) -> None:
    from hermes.core.home import Home
    from hermes.tools.knowledge.skills import ensure_bundled

    # Client points the host's bundle override at this folder.
    bundled = root / "no-bundled-skills"
    for name in ("hermes-agent", "daily-review"):
        skill = bundled / "notes" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: {name}\n---\nAn example\n")

    profiles = root / "profiles"
    with closing(Client(root)) as client:
        client.ok("profiles.create", {"name": "empty", "no_skills": True})
        client.ok("profiles.create", {"name": "regular", "no_skills": False})
        assert client.fails("profiles.create", {
            "name": "conflict", "clone_from": "regular", "no_skills": True}) == "invalid_params"
    assert not (profiles / "conflict").exists()
    assert not (root / ".no-bundled-skills").exists()
    for name in ("empty", "regular"):
        profile = profiles / name
        assert (profile / ".no-bundled-skills").exists() is (name == "empty")
        assert (profile / "skills/notes/hermes-agent/SKILL.md").exists()
        optional = profile / "skills/notes/daily-review/SKILL.md"
        assert optional.exists() is (name == "regular")
        sync = ensure_bundled(Home.at(profile), bundled_dir=bundled)
        assert sync.essential_only is (name == "empty") and not sync.copied
        assert optional.exists() is (name == "regular")


def test_a_fresh_agent_from_the_desktop_gets_the_default_plugins(root: Path) -> None:
    """As `hermes profile create`: main's desktop provisioned a fresh profile with the catalog's default plugins
    (profile_provision `ensure_defaults`); a clone keeps what its source has."""
    from hermes.core.config.store import ConfigStore
    from hermes.plugins.installation.defaults import shipped_defaults

    (root / "config.yaml").write_text("plugins:\n  disabled: [hermes-mobile-app-connector]\n")
    c = Client(root)
    try:
        c.ok("profiles.create", {"name": "fresh"})
        c.ok("profiles.create", {"name": "copy", "clone_from": "default"})
    finally:
        c.close()
    fresh = ConfigStore(root / "profiles" / "fresh").user()
    assert "hermes-mobile-app-connector" in fresh["plugins"]["enabled"]
    assert fresh["_default_plugins_enabled"] == sorted(shipped_defaults())
    copy = ConfigStore(root / "profiles" / "copy").user()
    assert "hermes-mobile-app-connector" not in (copy.get("plugins") or {}).get("enabled", [])
