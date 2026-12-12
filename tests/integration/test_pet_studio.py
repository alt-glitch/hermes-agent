"""The real profile subprocess and a loopback, synthetic image provider."""

import base64
import io
import threading
from contextlib import closing
from pathlib import Path

from PIL import Image
from tests.integration.standin_http import Recorded, Reply, StandIn
from tests.integration.test_rpc_settings import Client

from hermes.core.config.store import Config
from hermes.store.pets import Pets
from hermes.tools.media import sprites

METHOD = "pets.studio"
GENERATE = {"action": "generate", "provider": "openai", "prompt": "a tiny blue triangle", "name": "Tess"}


def _picture(grid: bool, shade: int = 120) -> str:
    image = Image.new("RGB", (96, 64) if grid else (32, 32), (255, 0, 255))
    for i in range(6 if grid else 1):
        x, y = (i % 3)*32 + 4, (i // 3)*32 + 4
        image.paste((0, shade, 240), (x, y, x+9+i, y+24))
        image.paste((0, shade, 240), (x, y, x+22, y+9))
    data = io.BytesIO()
    image.save(data, "PNG")
    return base64.b64encode(data.getvalue()).decode("ascii")


def _reply(picture: str) -> Reply:
    return Reply({"data": [{"b64_json": picture}]})


def _configure(home: Path, stand: StandIn) -> None:
    (home / ".env").write_text("OPENAI_API_KEY=local-studio-key\n")
    (home / "config.yaml").write_text("image_gen:\n  provider: nous\n  model: krea-3\n"
                                      f"  openai:\n    base_url: {stand.url}/v1\n")


def test_generate_choose_hatch_then_adopt_is_explicit_and_survives_restart(tmp_path: Path) -> None:
    def respond(request: Recorded) -> Reply:
        return _reply(_picture(request.path.endswith("/edits"), 110 + len(stand.requests)))

    with StandIn(fallback=respond) as stand:
        _configure(tmp_path, stand)
        with closing(Client(tmp_path)) as first:
            assert first.ok(METHOD)["provider"] == "nous"
            assert first.fails(METHOD, {**GENERATE, "reference": "/etc/passwd"}) == "invalid_params"
            assert not stand.requests
            first.ok(METHOD, GENERATE)
            chosen = first.until(METHOD, lambda s: s["stage"] != "generating")
            assert chosen["stage"] == "choosing", chosen["error"]
            assert len(set(chosen["drafts"])) == chosen["progress"] == 4
            assert not first.ok("pets.list")["pets"]
            assert len(stand.requests) == 4
            assert all(r.path == "/v1/images/generations" and "triangle" in r.json()["prompt"] for r in stand.requests)
        other = tmp_path / "other"
        other.mkdir()
        hatch = {"action": "hatch", "token": chosen["token"], "choice": 2}
        with closing(Client(other)) as sibling:
            assert sibling.ok(METHOD)["stage"] == "empty"
            assert sibling.fails(METHOD, hatch) == "conflict"
        with closing(Client(tmp_path)) as second:
            assert second.ok(METHOD) == chosen
            assert second.fails(METHOD, {**hatch, "choice": -1}) == "conflict"
            second.ok(METHOD, hatch)
            assert second.fails(METHOD, hatch) == "conflict"
            preview = second.until(METHOD, lambda s: s["stage"] != "hatching")
            assert preview["stage"] == "preview", preview["error"]
            assert preview["progress"] == preview["total"] == 8
            assert not second.ok("pets.list")["pets"]
            for request in stand.requests[4:]:
                assert request.path == "/v1/images/edits"
                assert base64.b64decode(chosen["drafts"][2]) in request.body
            assert all(r.headers["authorization"] == "Bearer local-studio-key" for r in stand.requests)
        with closing(Client(tmp_path)) as last:
            assert last.ok(METHOD) == preview
            assert last.fails(METHOD, {"action": "adopt", "token": chosen["token"]}) == "conflict"
            assert last.ok(METHOD, {"action": "adopt", "token": preview["token"]})["stage"] == "empty"
            assert len(stand.requests) == 12
            [entry] = last.ok("pets.list")["pets"]
            assert entry["name"] == "Tess" and Pets(tmp_path).settings()["slug"] == entry["slug"]
            assert "provider: nous" in (tmp_path / "config.yaml").read_text()
            atlas = last.ok("pets.read", {"slug": entry["slug"]})["data"]
            assert atlas == preview["atlas"]
            with Image.open(io.BytesIO(base64.b64decode(atlas))) as sheet:
                assert sheet.size == (1536, 1872)
                alpha = sheet.getchannel("A")
                for row in range(9):
                    cells = [alpha.crop((i*192, row*208, (i+1)*192, (row+1)*208)) for i in range(8)]
                    assert all(frame.getbbox() for frame in cells[:6])
                    assert not any(frame.getbbox() for frame in cells[6:])
                    assert cells[0].tobytes() != cells[1].tobytes()


def test_cancellation_fences_late_results_and_never_retries(tmp_path: Path) -> None:
    reached, release = threading.Event(), threading.Event()

    def stalled(request: Recorded) -> Reply:
        reached.set()
        release.wait(8)
        return _reply(_picture(False))

    with StandIn(fallback=stalled) as stand:
        _configure(tmp_path, stand)
        with closing(Client(tmp_path)) as client, closing(Client(tmp_path)) as peer:
            try:
                job = client.ok(METHOD, {**GENERATE, "reference": _picture(False)})
                assert reached.wait(5)
                assert stand.requests[0].path == "/v1/images/edits"
                assert peer.fails(METHOD, {**GENERATE, "token": job["token"]}) == "conflict"
                stopped = peer.ok(METHOD, {"action": "cancel", "token": job["token"]})
                assert stopped["stage"] == "cancelled"
                assert stopped["token"] != job["token"]
            finally:
                release.set()
            assert client.ok(METHOD) == stopped
        with closing(Client(tmp_path)) as client:
            assert client.ok(METHOD) == stopped
            assert client.ok(METHOD, {"action": "discard", "token": stopped["token"]})["stage"] == "empty"
            assert not client.ok("pets.list")["pets"]
        assert len(stand.requests) == 1


def test_provider_failure_reports_no_secrets_and_preserves_partial_drafts(tmp_path: Path) -> None:
    with StandIn() as stand, closing(Client(tmp_path)) as client:
        _configure(tmp_path, stand)
        stand.fallback = lambda _: (_reply(_picture(False)) if len(stand.requests) == 1 else
                                    Reply({"error": {"message": "local-studio-key"}}, 403))
        client.ok(METHOD, GENERATE)
        failed = client.until(METHOD, lambda s: s["stage"] != "generating")
        assert failed["stage"] == "failed" and "provider" in failed["error"]
        assert len(failed["drafts"]) == 1
        assert len(stand.requests) == 2
        assert "local-studio-key" not in str(failed)
        assert "local-studio-key" not in (tmp_path / ".pet-studio.json").read_text()


def test_only_managed_krea_pins_the_top_level_image_model() -> None:
    for current in ("krea-3", "fal-ai/flux-2/klein/9b"):
        original = Config({"image_gen": {"provider": "nous", "model": current}})
        for choice in sprites.PROVIDERS:
            scoped = sprites.configuration(original, choice)
            assert scoped.get("image_gen.provider") == choice
            expected = "krea-3" if choice == "nous" and current == "krea-3" else None
            assert scoped.get("image_gen.model") == expected
            assert original.get("image_gen.model") == current


def test_process_loss_and_reconnect_do_not_reissue_a_paid_request(tmp_path: Path) -> None:
    reached, release = threading.Event(), threading.Event()

    def stalled(request: Recorded) -> Reply:
        reached.set()
        release.wait(8)
        return _reply(_picture(False))

    with StandIn(fallback=stalled) as stand:
        _configure(tmp_path, stand)
        client = Client(tmp_path)
        try:
            job = client.ok(METHOD, GENERATE)
            assert reached.wait(5)
        finally:
            client.proc.kill()
            client.proc.wait(timeout=5)
            release.set()
        with closing(Client(tmp_path)) as reopened:
            result = reopened.ok(METHOD)
            assert result["stage"] == "failed" and "interrupted" in result["error"]
            assert result["token"] == job["token"]
            assert reopened.fails(METHOD, GENERATE) == "conflict"
            assert len(stand.requests) == 1


def test_remix_is_an_explicit_edit_and_does_not_overwrite_installed_pets(tmp_path: Path) -> None:
    with StandIn(fallback=lambda _: _reply(_picture(False))) as stand:
        _configure(tmp_path, stand)
        existing = tmp_path / "pets" / "legacy"
        existing.mkdir(parents=True)
        sheet = existing / "sprite.png"
        Image.new("RGBA", (1152, 1248), (128, 72, 0, 255)).save(sheet)
        previous = sheet.read_bytes()
        with closing(Client(tmp_path)) as client:
            client.ok("pets.select", {"action": "select", "slug": "legacy"})
            client.ok(METHOD, GENERATE)
            initial = client.until(METHOD, lambda s: s["stage"] == "choosing")
            remix = {"action": "remix", "token": initial["token"], "choice": 1}
            client.ok(METHOD, remix)
            assert client.fails(METHOD, remix) == "conflict"
            result = client.until(METHOD, lambda s: s["stage"] == "choosing")
            assert len(stand.requests) == 8
            for request in stand.requests[4:]:
                assert request.path == "/v1/images/edits"
                assert base64.b64decode(initial["drafts"][1]) in request.body
            client.ok(METHOD, {"action": "discard", "token": result["token"]})
            assert Pets(tmp_path).settings()["slug"] == "legacy"
            assert sheet.read_bytes() == previous
