"""Desktop plugin management through a real profile-bound RPC process."""

import hashlib
import json
import subprocess
from pathlib import Path

from tests.integration.test_rpc_settings import Client

# Shipped with Hermes and listed in every profile, never on until a person enables them (as in `main`).
BUNDLED = {"disk-cleanup", "security-guidance"}


def own_plugins(rows: list[dict]) -> list[dict]:
    """The profile's own plugins: the listing without the bundled ones, which must be exactly BUNDLED and off."""
    bundled = [row for row in rows if row["source"] == "bundled"]
    assert {row["id"] for row in bundled} == BUNDLED
    assert not any(row["enabled"] for row in bundled)
    return [row for row in rows if row["source"] != "bundled"]

MANIFEST = """
[plugin]
id = "sample"
name = "Sample"
version = "1.0"
api = 1
secrets = ["SAMPLE_KEY"]

[settings.mode]
type = "string"
choices = ["quiet", "active"]
default = "quiet"

[settings.token]
type = "secret"
env = "SAMPLE_TOKEN"

[settings.fallback]
type = "string"
env = "SAMPLE_KEY"

[settings.limit]
type = "integer"
default = 2

[[rpc]]
method = "read"
handler = "access:read"
"""


def plugin(path: Path) -> Path:
    path.mkdir()
    (path / "plugin.toml").write_text(MANIFEST)
    (path / "access.py").write_text(
        "def read(params, call):\n    return {'mode': call.plugin.settings['mode'], "
        "'logged_in': bool(call.plugin.settings['token'])}\n")
    return path


def test_review_then_activate_configure_restart_and_remove(tmp_path: Path) -> None:
    source = plugin(tmp_path / "package")
    home = tmp_path / "home"
    home.mkdir()
    (home / ".env").write_text("SAMPLE_KEY=key-not-for-disclosure\n")
    (home / "config.yaml").write_text("# kept\nplugins:\n  enabled: [other]\n")
    invoke = {"plugin": "sample", "method": "read"}
    c = Client(home)
    try:
        c.ok("session.follow", {"session": None})
        spec = {"source": str(source)}
        reviewed = c.ok("plugins.inspect", spec)
        assert reviewed["id"] == "sample" and reviewed["compatible"]
        assert own_plugins(c.ok("plugins.list")["plugins"]) == []
        request = dict(spec, enabled=False, revision=reviewed["revision"])
        (source / "extra.py").write_text("raise RuntimeError()\n")
        assert c.fails("plugins.install", request) == "conflict"
        assert not (home / "plugins" / "sample").exists()
        request["revision"] = c.ok("plugins.inspect", spec)["revision"]
        row = c.ok("plugins.install", request)
        assert not row["enabled"] and row["revision"] == request["revision"]
        assert c.fails("plugin.call", invoke) == "not_found"
        assert c.events[-1] == {"kind": "config.changed", "keys": ["plugins"]}
        toggle = {"plugin": "sample", "enabled": True, "revision": row["revision"]}
        (home / "plugins" / "sample" / "extra.py").write_text("# reviewed\n")
        assert c.fails("plugins.enable", toggle) == "conflict"
        toggle["revision"] = own_plugins(c.ok("plugins.list")["plugins"])[0]["revision"]
        assert c.ok("plugins.enable", toggle)["enabled"]
        assert c.ok("plugin.call", invoke)["result"] == {"mode": "quiet", "logged_in": False}
        for bad in ({"mode": "wrong"}, {"token": "do-not-store"}, {"limit": True}, {"unknown": True}):
            values = {"limit": 3, **bad}
            assert c.fails("plugins.settings", {"plugin": "sample", "values": values}) == "invalid_params"
            assert "limit" not in (home / "config.yaml").read_text()
        c.ok("secrets.set", {"name": "SAMPLE_TOKEN", "value": "no-echo"})
        row = c.ok("plugins.settings", {"plugin": "sample", "values": {"mode": "active", "limit": 4}})
        fields = {v["key"]: v for v in row["settings"]}
        assert fields["token"]["has_value"] and fields["SAMPLE_KEY"]["has_value"]
        assert "no-echo" not in json.dumps(row) and "key-not-for-disclosure" not in json.dumps(row)
        assert fields["mode"]["value"] == "active" and fields["limit"]["value"] == 4
        assert c.ok("plugin.call", invoke)["result"] == {"mode": "active", "logged_in": True}
    finally:
        c.close()

    (home / "plugin-data" / "sample").mkdir(parents=True)
    data = home / "plugin-data" / "sample" / "state"
    data.write_text("saved")
    c = Client(home)
    try:
        assert c.ok("plugin.call", invoke)["result"]["mode"] == "active"
        assert not c.ok("plugins.enable", {**toggle, "enabled": False})["enabled"]
        assert c.fails("plugin.call", invoke) == "not_found"
        assert c.ok("plugins.remove", {"plugin": "sample", "revision": toggle["revision"]})["deleted"]
        assert own_plugins(c.ok("plugins.list")["plugins"]) == []
        assert data.read_text() == "saved"
        text = (home / "config.yaml").read_text()
        assert "active" in text and "other" in text and "# kept" in text
        assert "do-not-store" not in text and "no-echo" not in text
    finally:
        c.close()


def test_git_review_distinguishes_pins_and_rejects_unknown_refs(tmp_path: Path) -> None:
    repo = plugin(tmp_path / "repo")

    def git(*args: str) -> str:
        return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                        *args], cwd=repo, text=True).strip()

    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-qm", "initial")
    first = git("rev-parse", "HEAD")
    (repo / "plugin.toml").write_text(MANIFEST.replace('"1.0"', '"2.0"'))
    git("commit", "-qam", "next")
    c = Client(tmp_path)
    try:
        source = {"source": repo.as_uri()}
        head = c.ok("plugins.inspect", source)
        assert head["version"] == "2.0"
        assert c.fails("plugins.inspect", dict(source, ref="main")) == "invalid_params"
        assert c.fails("plugins.inspect", dict(source, ref="f"*40)) == "invalid_params"
        pinned = dict(source, ref=first)
        review = c.ok("plugins.inspect", pinned)
        assert review["revision"] == first and review["version"] == "1.0"
        row = c.ok("plugins.install", dict(pinned, revision=first, enabled=True))
        assert row["version"] == "1.0" and row["enabled"]
    finally:
        c.close()


def test_offline_shipped_port_and_unported_plugin_do_not_import_on_list(tmp_path: Path) -> None:
    legacy = tmp_path / "plugins" / "legacy"
    legacy.mkdir(parents=True)
    (legacy / "plugin.yaml").write_text("name: legacy\n")
    (legacy / "__init__.py").write_text("from pathlib import Path\nPath('imported').touch()\n")
    c = Client(tmp_path)
    try:
        row, = own_plugins(c.ok("plugins.list")["plugins"])
        assert not row["compatible"] and row["problems"]
        assert c.fails("plugins.enable", {"plugin": "legacy", "revision": row["revision"], "enabled": True}) \
            == "invalid_params"
        assert not (tmp_path / "imported").exists()
        source = {"source": "hermes-tern"}
        review = c.ok("plugins.inspect", source)
        assert "link_pull_request" in review["tools"]
        installed = c.ok("plugins.install", dict(source, revision=review["revision"], enabled=True))
        assert installed["enabled"]
        shown = c.ok("plugin.call", {"plugin": "hermes-tern", "method": "viewer.shown", "params": {"ids": ["a"]}})
        assert shown["result"] == {"shown": False}
    finally:
        c.close()


def test_offline_catalog_never_resolves_to_a_namesake_working_directory(tmp_path: Path) -> None:
    """The picker, review and install all resolve the same selected entry without a remote fetch."""
    plugin(tmp_path / "hermes-tern")
    client = Client(tmp_path)
    try:
        page = client.ok("plugins.search", {"tier": "included", "limit": 1})
        assert page["total"] >= 4 and len(page["plugins"]) == 1
        assert client.ok("plugins.search", {"tier": "included", "limit": 1, "page": 2}) != page
        hits = client.ok("plugins.search", {"query": "LINK_PULL_REQUEST"})
        offer = next(item for item in hits["plugins"] if item["id"] == "hermes-tern")
        assert offer["tier"] == "included" and not offer["ref"]
        assert client.fails("plugins.search", {"limit": -1}) == "invalid_params"
        assert client.fails("plugins.inspect", {"source": "catalog:../hermes-tern"}) == "invalid_params"
        assert own_plugins(client.ok("plugins.list")["plugins"]) == []
        source = {"source": "catalog:hermes-tern"}
        review = client.ok("plugins.inspect", source)
        assert review["id"] == "hermes-tern" and review["compatible"]
        installed = client.ok("plugins.install", {**source, "enabled": False, "revision": review["revision"]})
        assert installed["id"] == review["id"] and not installed["enabled"]
        assert (tmp_path / "plugins" / "hermes-tern" / "frontend" / "dist" / "entry.js").is_file()
        # An official catalog plugin this version can install (accent-picker, used before, is left out of v1.0).
        upstream = client.ok("plugins.search", {"query": "singularity", "tier": "official"})
        row = upstream["plugins"][0]
        assert row["id"] == "singularity" and len(row["ref"]) == 40
        assert client.fails("plugins.inspect", {"source": "catalog:singularity", "ref": "a" * 40}) == "conflict"
    finally:
        client.close()


def test_the_market_gets_each_offers_art_and_an_included_port_its_catalogue_category(tmp_path: Path) -> None:
    """The Market draws main's card art, docs link and screenshots from the catalogue (catalog-card.tsx
    CatalogImage); an included port whose manifest declares no category lists under its catalogue entry's, so Home
    Assistant shows among the messaging platforms as on main."""
    client = Client(tmp_path)
    try:
        hits = client.ok("plugins.search", {"query": "abeyance"})["plugins"]
        offer = next(item for item in hits if item["id"] == "abeyance")
        assert offer["image"].startswith("https://") and offer["image"].endswith("/assets/cover.jpg")
        assert offer["docs_url"] == "https://github.com/0xkinno/abeyance#readme" and len(offer["screenshots"]) == 3
        port = next(item for item in client.ok("plugins.search", {"query": "homeassistant"})["plugins"]
                    if item["id"] == "homeassistant")
        assert port["tier"] == "included" and port["category"] == "platform"
        assert port["image"].endswith("/assets/homeassistant.jpg") and port["docs_url"].endswith("/homeassistant")
    finally:
        client.close()


def test_a_plugin_left_out_of_this_version_is_offered_as_such_and_never_fetched(tmp_path: Path) -> None:
    """Operator 2026-12-13: a left-out plugin says so in one plain sentence. The Market's row carries it (so the
    card can say why instead of offering an install), and inspect/install over the wire refuse with it before
    anything is fetched, as `hermes plugins install feishu` does."""
    sentence = ("The Feishu/Lark chat platform is not available in this version of Hermes: the plugin stays off. "
                "Its folder, settings and data are kept as they are.")
    client = Client(tmp_path)
    try:
        row = next(item for item in client.ok("plugins.search", {"query": "feishu"})["plugins"]
                   if item["id"] == "feishu")
        assert row["unavailable"] == sentence
        assert all(not item["unavailable"] for item in client.ok("plugins.search", {"tier": "included"})["plugins"])
        for method, params in (("plugins.inspect", {"source": "catalog:feishu"}),
                               ("plugins.install", {"source": "catalog:feishu", "revision": "r", "enabled": True})):
            reply = client.call(method, params)
            assert reply["error"]["message"] == sentence and reply["error"]["data"]["kind"] == "invalid_params"
        assert not (tmp_path / "plugins" / "feishu").exists()
    finally:
        client.close()


PAGED = """
[plugin]
id = "paged"
name = "Paged"
version = "1.0"
api = "1.6"

[[page]]
surface = "desktop"
entry = "desktop/plugin.js"
label = "Paged"
"""


def test_an_enabled_plugins_desktop_page_comes_from_the_connected_hermes(tmp_path: Path) -> None:
    """`plugins.page`: the desktop half of an enabled plugin (`[[page]] surface = "desktop"`), its source and
    digest, from whichever Hermes the Desktop is connected to (main copied `plugins/<p>/desktop/plugin.js` from the
    local home only). Disabled, pageless, missing, escaping or non-UTF-8 pages are refused in words."""
    home = tmp_path / "home"
    folder = home / "plugins" / "paged"
    (folder / "desktop").mkdir(parents=True)
    (folder / "plugin.toml").write_text(PAGED)
    code = "export default {id: 'paged', name: 'Paged', register() {}} // é\n"
    (folder / "desktop" / "plugin.js").write_text(code)
    (home / "config.yaml").write_text("plugins:\n  disabled: [paged]\n")
    c = Client(home)
    try:
        [row] = [r for r in own_plugins(c.ok("plugins.list")["plugins"]) if r["id"] == "paged"]
        assert row["desktop_page"] == "Paged"
        assert c.fails("plugins.page", {"plugin": "paged"}) == "invalid_params"   # not enabled
        c.ok("plugins.enable", {"plugin": "paged", "enabled": True, "revision": row["revision"]})
        page = c.ok("plugins.page", {"plugin": "paged"})
        assert page == {"plugin": "paged", "label": "Paged", "source": code,
                        "sha256": hashlib.sha256(code.encode()).hexdigest()}
        assert c.fails("plugins.page", {"plugin": "nothing"}) == "invalid_params"
        assert c.fails("plugins.page", {"plugin": "disk-cleanup"}) == "invalid_params"   # no desktop page
        (folder / "desktop" / "plugin.js").write_bytes(b"\xff\xfe")
        assert c.fails("plugins.page", {"plugin": "paged"}) == "invalid_params"
        (folder / "desktop" / "plugin.js").unlink()
        (folder / "desktop" / "plugin.js").symlink_to(tmp_path / "outside.js")
        (tmp_path / "outside.js").write_text(code)
        assert c.fails("plugins.page", {"plugin": "paged"}) == "invalid_params"
    finally:
        c.close()
