"""The local gallery uses an isolated home and generated solid-color fixture sheets."""

import base64
import io
import json
import zipfile
from contextlib import closing
from pathlib import Path

import pytest
from PIL import Image
from tests.integration.test_rpc_settings import Client

from hermes.store import pets
from hermes.tools.media import petdex


def _sheet() -> bytes:
    image = Image.new("RGBA", (1536, 1872), (1, 2, 3, 255))
    data = io.BytesIO()
    image.save(data, "PNG")
    return data.getvalue()


def test_gallery_reuses_the_existing_sheet_and_preserves_the_active_profile(tmp_path: Path) -> None:
    folder = tmp_path / "pets" / "local"
    folder.mkdir(parents=True)
    (folder / "sprite.png").write_bytes(_sheet())
    (folder / "pet.json").write_text('{"displayName":"Local"}')
    client = Client(tmp_path)
    try:
        local = {"slug": "local"}
        assert client.ok("pets.list")["pets"] == [{**local, "name": "Local", "installed": True, "sheet_url": ""}]
        client.ok("pets.select", {**local, "action": "select"})
        state = pets.Pets(tmp_path)
        assert state.settings()["enabled"] and state.settings()["slug"] == "local"
        loaded = client.ok("pets.read", local)
        assert base64.b64decode(loaded["data"]) == _sheet()
        archive = client.ok("pets.read", {**local, "export": True})
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(archive["data"]))) as z:
            assert z.read("local/sprite.png") == _sheet()
            assert json.loads(z.read("local/pet.json"))["displayName"] == "Local"
        client.ok("pets.select", {**local, "action": "rename", "name": "Renamed Pet"})
        assert state.settings()["slug"] == "renamed-pet"
        assert client.fails("pets.read", local) == "not_found"
        assert client.ok("pets.select", {"slug": "renamed-pet", "action": "remove"})["pets"] == []
        assert not state.settings()["enabled"]
    finally:
        client.close()


def test_pet_cannot_read_or_delete_outside_the_gallery(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "sprite.png").write_bytes(_sheet())
    root = tmp_path / "pets"
    root.mkdir()
    (root / "sibling").symlink_to(outside, target_is_directory=True)
    folder = root / "escape"
    folder.mkdir()
    (folder / "pet.json").write_text('{"spritesheetPath":"../../outside/sprite.png"}')
    (folder / "sprite.png").symlink_to(outside / "sprite.png")
    client = Client(tmp_path)
    try:
        assert client.ok("pets.list")["pets"] == []
        for slug in ("sibling", "escape", "../outside", ".", ""):
            assert client.fails("pets.read", {"slug": slug}) in ("conflict", "not_found")
            assert client.fails("pets.select", {"slug": slug, "action": "remove"}) == "invalid_params"
        assert (outside / "sprite.png").is_file()
    finally:
        client.close()


def test_install_from_a_synthetic_gallery_cannot_follow_foreign_redirects(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    class Fixture:
        def __init__(self) -> None:
            self.target = "https://cdn.petdex.dev/sprite.png"

        def request(self, request: httpx.Request) -> httpx.Response:
            assert request.url.host in ("petdex.dev", "cdn.petdex.dev")
            if request.url.path == "/api/manifest":
                return httpx.Response(200, json={"pets": [{"slug": "example", "spritesheetUrl": self.target}]})
            if request.url.path == "/redirect":
                return httpx.Response(302, headers={"location": "https://foreign.invalid/test.png"})
            return httpx.Response(200, content=_sheet())

    fixture = Fixture()
    constructor = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: constructor(transport=httpx.MockTransport(fixture.request), **kw))
    state = pets.Pets(tmp_path)
    assert petdex.install(state, "example", {}).read_sheet() == _sheet()
    fixture.target = "https://cdn.petdex.dev/redirect"
    with pytest.raises(pets.PetError, match="unsupported download"):
        petdex.install(state, "example", {}, force=True)
    assert state.select("example").read_sheet() == _sheet()


def test_pets_cli_and_rpc_share_installation_and_enabled_state(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    def run(*args: str, code: int = 0) -> str:
        result = subprocess.run([sys.executable, "-I", "-m", "hermes.cli", "pets", *args],
                                env={**os.environ, "HOME": str(tmp_path), "HERMES_HOME": str(tmp_path)},
                                cwd=tmp_path, capture_output=True, text=True)
        assert result.returncode == code, (args, result.stderr, result.stdout)
        return result.stdout + result.stderr

    assert "No pets installed" in run("list", "--installed")
    folder = tmp_path / "pets" / "local"
    folder.mkdir(parents=True)
    (folder / "spritesheet.png").write_bytes(_sheet())
    assert "active pet set" in run("select", "local")
    assert "ready" in run("doctor")
    assert "not a number" in run("scale", "bad", code=1)
    assert "scale set to 3" in run("scale", "12")
    state = pets.Pets(tmp_path)
    assert state.settings()["enabled"] and state.settings()["scale"] == 3
    state.config.set(("display", "pet", "enabled"), "false")
    doctor = run("doctor")
    assert "pet display is disabled" in doctor and "ready" not in doctor
    state.config.set(("display", "pet", "enabled"), "true")
    assert "ready" in run("doctor")
    assert "disabled" in run("off")
    assert not state.settings()["enabled"]
    assert "removed local" in run("remove", "local")
    assert "not installed" in run("remove", "local", code=1)

def test_short_pet_rows_skip_transparent_padding() -> None:
    from hermes.cli.commands.pets import _frames

    sheet = Image.new("RGBA", (1536, 1872), (1, 2, 3, 0))
    sheet.paste((1, 2, 3, 255), (0, 0, 1536, 208))
    sheet.paste((1, 2, 3, 255), (0, 3 * 208, 4 * 192, 4 * 208))
    assert len(_frames(sheet, 0)) == 6
    assert len(_frames(sheet, 3)) == 4
    assert not _frames(sheet, 4)


def _corner_sheet() -> bytes:
    """A sheet whose idle frame (the top-left 192x208 cell) is red and everything else blue."""
    image = Image.new("RGBA", (1536, 1872), (0, 0, 255, 255))
    image.paste((255, 0, 0, 255), (0, 0, 192, 208))
    data = io.BytesIO()
    image.save(data, "PNG")
    return data.getvalue()


def _frame(data_uri: str) -> Image.Image:
    assert data_uri.startswith("data:image/png;base64,")
    return Image.open(io.BytesIO(base64.b64decode(data_uri.split(",", 1)[1])))


def test_the_picker_thumb_is_the_idle_frame_of_an_installed_pet_and_is_cached(tmp_path: Path) -> None:
    """main's pet.thumb: the top-left cell, 96 px wide (drawn at ~40 px), cached under pets/.thumbs."""
    folder = tmp_path / "pets" / "local"
    folder.mkdir(parents=True)
    (folder / "sprite.png").write_bytes(_corner_sheet())
    with closing(Client(tmp_path)) as client:
        frame = _frame(client.ok("pets.thumb", {"slug": "local"})["data_uri"])
        assert frame.size == (96, 104)
        assert frame.convert("RGBA").getcolors() == [(96 * 104, (255, 0, 0, 255))]
        assert (tmp_path / "pets" / ".thumbs" / "local.png").is_file()
        # The cache directory sits beside the pets (main's place) and is never listed as one.
        assert client.ok("pets.list")["pets"] == [{"slug": "local", "name": "local", "installed": True,
                                                    "sheet_url": ""}]
        (folder / "sprite.png").unlink()   # the cache answers from now on
        assert client.ok("pets.thumb", {"slug": "local"})["data_uri"].startswith("data:image/png;base64,")
        assert client.ok("pets.thumb", {"slug": "missing"}) == {"slug": "missing", "data_uri": ""}
        assert client.ok("pets.thumb", {"slug": "../local"})["data_uri"] == ""


def test_a_gallery_pets_thumb_comes_only_from_a_petdex_address(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """main fetches a not-installed pet's sheet only from petdex hosts (anti-SSRF); anything else draws nothing."""
    import httpx

    asked: list[str] = []

    def request(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, content=_corner_sheet())

    constructor = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: constructor(transport=httpx.MockTransport(request), **kw))
    store = pets.Pets(tmp_path)
    assert petdex.thumbnail(store, "faraway", "https://evil.example/sheet.png", {}) is None
    assert petdex.thumbnail(store, "faraway", "http://cdn.petdex.dev/sheet.png", {}) is None
    assert asked == []
    found = petdex.thumbnail(store, "faraway", "https://cdn.petdex.dev/sheet.png", {})
    assert found is not None and Image.open(io.BytesIO(found)).size == (96, 104)
    assert asked == ["https://cdn.petdex.dev/sheet.png"]
    assert store.load("faraway") is None   # a thumb never installs the pet
