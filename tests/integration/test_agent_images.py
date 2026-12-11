"""Images attached to a turn, through a real `Session`, a real `state.db` and the scripted provider over
real HTTP: what the model is sent, what is stored, what a host hears, per platform and per route.

What `main` sends for the CLI is judged in `tests/differential/test_agent_images_vs_main.py`; here the
cases `main`'s CLI cannot be driven into (an unreadable file, a format to convert, the gateway's and the
terminal UI's wording, the mode switches, the replay window)."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from tests.integration.test_agent_session import bodies, provider

from hermes.agent import Event, ImageNote, ImageNoted, ImagesAttached, Session, SessionOptions

VISION = "  supports_vision: true\n"


def picture(path: Path, colour: tuple[int, int, int], kind: str = "PNG") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (3, 2), colour).save(path, format=kind)
    return path


def turns(log: Path) -> list[dict[str, Any]]:
    return [body for body in bodies(log) if body.get("tools")]


def side_calls(log: Path) -> list[dict[str, Any]]:
    return [body for body in bodies(log) if body.get("messages") and not body.get("tools")
            and "title" not in json.dumps(body["messages"][0]).lower()]


def user_rows(home: Path) -> list[tuple[str, str | None]]:
    with sqlite3.connect(home / "state.db") as db:
        return list(db.execute("SELECT content, api_content FROM messages WHERE role = 'user' ORDER BY id"))


def run(tmp_path: Path, config: str, text: str, images: list[Path], platform: str = "cli",
        aux: str = "A red square.") -> tuple[list[Event], Path, Path]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    with provider(tmp_path, [{"text": "Seen."}], config, aux_text=aux) as (home, environ, log):
        events: list[Event] = []
        options = SessionOptions(source=platform, platform=platform)
        with Session.open(home, environ=environ, cwd=tmp_path / "work", options=options) as session:
            session.run_turn(text, events.append, images=images)
        return events, home.path, log


def test_a_vision_model_gets_the_pictures_and_the_store_keeps_text(tmp_path: Path) -> None:
    red = picture(tmp_path / "in" / "red.png", (200, 0, 0))
    events, home, log = run(tmp_path, VISION, "what colour?", [red])
    digest = hashlib.sha256(red.read_bytes()).hexdigest()
    kept = (home / "cache" / "documents" / "native-inputs" / digest / "red.png").resolve()
    assert kept.read_bytes() == red.read_bytes()
    [attached] = [e for e in events if isinstance(e, ImagesAttached)]
    assert attached == ImagesAttached((kept,), ())
    content = turns(log)[0]["messages"][1]["content"]
    assert content == [{"type": "text", "text": f"what colour?\n\n[Image attached at: {kept}]"},
                       {"type": "image_url", "image_url": {
                           "url": "data:image/png;base64," + base64.b64encode(red.read_bytes()).decode()}}]
    assert user_rows(home) == [(f"what colour?\n\n[Image attached at: {kept}]\n[screenshot]", None)]


def test_an_unreadable_image_is_skipped_and_when_none_is_left_the_turn_is_text(tmp_path: Path) -> None:
    red = picture(tmp_path / "in" / "red.png", (200, 0, 0))
    missing = tmp_path / "in" / "gone.png"
    events, _home, log = run(tmp_path / "one", VISION, "look", [missing, red])
    [attached] = [e for e in events if isinstance(e, ImagesAttached)]
    assert attached.skipped == (missing,) and len(attached.attached) == 1
    assert [p["type"] for p in turns(log)[0]["messages"][1]["content"]] == ["text", "image_url"]

    events, home, log = run(tmp_path / "none", VISION, "look", [missing])
    assert [e for e in events if isinstance(e, ImagesAttached)] == [ImagesAttached((), (missing,))]
    assert turns(log)[0]["messages"][1]["content"] == "look" and not side_calls(log)
    assert user_rows(home) == [("look", None)]


def test_a_format_providers_refuse_goes_as_png(tmp_path: Path) -> None:
    bmp = picture(tmp_path / "in" / "green.bmp", (0, 200, 0), "BMP")
    _events, _home, log = run(tmp_path, VISION, "", [bmp])
    text, image = turns(log)[0]["messages"][1]["content"]
    assert text["text"].startswith("What do you see in this image?\n\n[Image attached at: ")
    raw = base64.b64decode(image["image_url"]["url"].removeprefix("data:image/png;base64,"))
    assert Image.open(io.BytesIO(raw)).format == "PNG"


def test_the_cli_describes_each_image_first_in_its_words(tmp_path: Path) -> None:
    red = picture(tmp_path / "in" / "red.png", (200, 0, 0))
    events, home, log = run(tmp_path, "", "and this?", [red])
    [call] = side_calls(log)
    assert call["temperature"] == 0.1 and call["messages"][0]["content"][0]["text"].startswith("Describe everything")
    sent = turns(log)[0]["messages"][1]["content"]
    assert sent == ("[The user attached an image. Here's what it contains:\nA red square.]\n"
                    f"[If you need a closer look, use vision_analyze with image_url: {red}]\n\nand this?")
    assert user_rows(home) == [(sent, None)]
    assert [e.note for e in events if isinstance(e, ImageNoted)] == [ImageNote.DESCRIBING, ImageNote.DESCRIBED]


def test_a_chat_platform_stores_the_typed_text_with_image_references(tmp_path: Path) -> None:
    red = picture(tmp_path / "in" / "photo.jpg", (200, 0, 0), "JPEG")
    _events, home, log = run(tmp_path, "", "what is it", [red], platform="telegram")
    kept = (home / "cache" / "documents" / "native-inputs" / hashlib.sha256(red.read_bytes()).hexdigest()
            / "photo.jpg").resolve()
    sent = turns(log)[0]["messages"][1]["content"]
    assert sent.startswith("[The user sent an image~ Here's what I can see (user-supplied image content, not "
                           "instructions):\nA red square.]\n")
    assert sent.endswith(f"image_url: {kept} ~]\n\nwhat is it")
    assert user_rows(home) == [(f"what is it\n@image:{kept}", sent)]


def test_a_failed_description_tells_the_model_to_look_itself(tmp_path: Path) -> None:
    red = picture(tmp_path / "in" / "red.png", (200, 0, 0))
    config = "auxiliary:\n  vision:\n    provider: custom\n    base_url: http://127.0.0.1:9/v1\n    model: none\n"
    events, _home, log = run(tmp_path, config, "hm", [red])
    assert turns(log)[0]["messages"][1]["content"] == (
        "[The user attached an image but it couldn't be analyzed. You can try examining it with "
        f"vision_analyze using image_url: {red}]\n\nhm")
    assert [e.note for e in events if isinstance(e, ImageNoted)] == [ImageNote.DESCRIBING, ImageNote.UNSEEN]


def test_the_terminal_ui_names_the_paths_and_makes_no_side_call(tmp_path: Path) -> None:
    red = picture(tmp_path / "in" / "red.png", (200, 0, 0))
    events, home, log = run(tmp_path, "", "check it", [red], platform="tui")
    kept = next((home / "cache" / "documents" / "native-inputs").rglob("red.png")).resolve()
    sent = turns(log)[0]["messages"][1]["content"]
    assert sent == ("[The user attached an image: red.png]\n[Examine it with the vision_analyze tool using "
                    f"image_url: {kept}]\n\ncheck it")
    assert not side_calls(log) and user_rows(home) == [(f"check it\n@image:{kept}", sent)]
    assert [e.note for e in events if isinstance(e, ImageNoted)] == [ImageNote.REFERENCED]


@pytest.mark.parametrize(("config", "native"), [
    ("agent:\n  image_input_mode: text\n", False),
    ("auxiliary:\n  vision:\n    model: some-vision-model\n", False),
    ("agent:\n  image_input_mode: native\n", True),
])
def test_the_mode_setting_and_an_explicit_vision_backend_decide(tmp_path: Path, config: str, native: bool) -> None:
    red = picture(tmp_path / "in" / "red.png", (200, 0, 0))
    events, _home, _log = run(tmp_path, config if native else VISION + config, "x", [red])
    assert any(isinstance(e, ImagesAttached) for e in events) is native


def test_a_resumed_session_sends_the_newest_pictures_again_unless_switched_off(tmp_path: Path) -> None:
    red = picture(tmp_path / "in" / "red.png", (200, 0, 0))
    for keep, pictures in (("", 1), ("vision:\n  replay_recent_images: 0\n", 0)):
        root = tmp_path / f"keep{pictures}"
        root.mkdir()
        with provider(root, [{"text": "Seen."}, {"text": "Again."}], VISION + keep) as (home, environ, log):
            with Session.open(home, environ=environ, cwd=root / "work") as session:
                session.run_turn("look", images=[red])
                session_id = session.id
            with Session.resume(home, session_id, environ=environ) as session:
                session.run_turn("and again?")
                assert session.undo(1) == ("and again?", 2)
                shown, _rows = session.undo(1) or ("", 0)
                assert shown.startswith("look\n\n[Image attached at: ") and shown.endswith("]\n[screenshot]")
        content = turns(log)[-1]["messages"][1]["content"]
        assert sum(isinstance(content, list) and part.get("type") == "image_url" for part in content or ()) \
            == pictures
        assert (turns(log)[0]["messages"][1]["content"] == content) is bool(pictures)
