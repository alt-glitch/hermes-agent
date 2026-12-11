"""A tool result that carries a picture, through a real `Session`, a real `state.db` and the scripted
provider over real HTTP: what each request carries per route, what is stored, what a resumed session
sends. The tool is the real `vision_analyze` on a real PNG (on a route whose model sees pictures it
hands the image over instead of asking the side model).

What `main` sends on the same conversation is judged in `tests/differential/test_agent_tool_images_vs_main.py`;
here the routes `main`'s CLI cannot be pointed at a local stand-in for (a provider that refuses list-type
tool content mid-session, a route that takes pictures in tool results whose model is not known to see).
"""
from __future__ import annotations

import base64
import json
import sqlite3
from pathlib import Path
from typing import Any

from tests.integration.test_agent_images import picture
from tests.integration.test_agent_session import bodies, provider

from hermes.agent import Session, SessionOptions

VISION = "  supports_vision: true\n"
LOADED = "Image loaded into your context — you can see it natively now. Use your built-in vision to answer the user."


def look(path: Path, question: str = "what colour?") -> dict[str, Any]:
    return {"tool_calls": [{"name": "vision_analyze", "arguments": {"image_url": str(path), "question": question}}]}


def turns(log: Path) -> list[dict[str, Any]]:
    return [body for body in bodies(log) if body.get("tools")]


def tool_rows(body: dict[str, Any]) -> list[Any]:
    return [m["content"] for m in body["messages"] if m.get("role") == "tool"]


def stored_tool_rows(home: Path) -> list[str]:
    with sqlite3.connect(home / "state.db") as db:
        return [content for (content,) in db.execute("SELECT content FROM messages WHERE role = 'tool' ORDER BY id")]


def data_url(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()


def summary(path: Path) -> str:
    return (f"Image attached natively for the main model ({path.stat().st_size / 1024:.1f} KB). "
            "Answer using built-in vision.")


class Pillow:
    """`pm`'s answer on a host where the `vision` extra (Pillow) is installed."""

    def available(self, name: str) -> bool:
        return name == "vision"

    def supported(self, name: str) -> bool:
        return True

    def ensure(self, name: str) -> None:
        return None


def converse(tmp_path: Path, config: str, steps: list[dict[str, Any]], prompts: tuple[str, ...] = ("look",),
             resumed: tuple[str, ...] = (), environ: dict[str, str] | None = None) -> tuple[Path, Path]:
    with provider(tmp_path, steps, config, aux_text="A red square.") as (home, env, log):
        env = {**env, **(environ or {})}
        with Session.open(home, environ=env, cwd=tmp_path / "work", options=SessionOptions(),
                          packages=Pillow()) as session:
            for prompt in prompts:
                session.run_turn(prompt)
            session_id = session.id
        if resumed:
            with Session.resume(home, session_id, environ=env) as session:
                for prompt in resumed:
                    session.run_turn(prompt)
        return home.path, log


def test_a_vision_route_gets_the_picture_and_a_resumed_session_its_text(tmp_path: Path) -> None:
    red = picture(tmp_path / "in" / "red.png", (200, 0, 0))
    home, log = converse(tmp_path, VISION, [look(red), {"text": "Red."}, {"text": "Still red."}],
                         prompts=("look", "and again?"), resumed=("once more?",))
    first, second, third, fourth = turns(log)
    assert tool_rows(first) == []
    picture_row = [{"type": "text", "text": f"{LOADED}\n\nQuestion: what colour?"},
                   {"type": "image_url", "image_url": {"url": data_url(red)}}]
    assert tool_rows(second) == [picture_row]
    assert tool_rows(third) == [picture_row]          # the same conversation keeps sending the picture
    stored = f"{LOADED}\n\nQuestion: what colour?\n[screenshot]"
    assert stored_tool_rows(home) == [stored]
    assert tool_rows(fourth) == [stored]              # resumed: the stored text, as `main` resends it


def test_a_text_route_gets_the_side_models_words(tmp_path: Path) -> None:
    red = picture(tmp_path / "in" / "red.png", (200, 0, 0))
    home, log = converse(tmp_path, "", [look(red), {"text": "Red."}])
    [row] = tool_rows(turns(log)[1])
    assert isinstance(row, str) and json.loads(row) == {"success": True, "analysis": "A red square."}
    assert "\"type\": \"image_url\"" not in json.dumps([m for body in turns(log) for m in body["messages"][1:]])
    assert stored_tool_rows(home) == [row]


def test_a_refused_picture_goes_as_text_and_later_ones_too(tmp_path: Path) -> None:
    """The provider answers the picture with `main`'s "text is not set" refusal: the request is resent
    with the text alone, and every later picture of the session goes as its summary from the start."""
    red, blue = picture(tmp_path / "in" / "red.png", (200, 0, 0)), picture(tmp_path / "in" / "blue.png", (0, 0, 200))
    steps = [look(red), {"status": 400, "error": "text is not set"}, look(blue, "and this?"), {"text": "Blue."}]
    home, log = converse(tmp_path, VISION, steps)
    _first, refused, resent, last = turns(log)
    assert [p["type"] for p in tool_rows(refused)[0]] == ["text", "image_url"]
    assert tool_rows(resent) == [f"{LOADED}\n\nQuestion: what colour?"]
    assert tool_rows(last)[1] == summary(blue)
    assert stored_tool_rows(home)[1] == summary(blue)


def test_a_route_that_carries_pictures_for_a_model_not_known_to_see_sends_the_text(tmp_path: Path) -> None:
    """`agent.image_input_mode: native` on OpenRouter (which carries pictures in tool results) with a
    model the catalog does not know: the tool hands the picture over, the row carries its summary."""
    red = picture(tmp_path / "in" / "red.png", (200, 0, 0))
    config = "agent:\n  image_input_mode: native\n"
    with provider(tmp_path, [look(red), {"text": "Red."}], config, aux_text="A red square.") as (home, env, log):
        text = (home.path / "config.yaml").read_text().replace("provider: custom", "provider: openrouter")
        (home.path / "config.yaml").write_text(text)
        env = {**env, "OPENROUTER_API_KEY": "sk-or-fake"}
        with Session.open(home, environ=env, cwd=tmp_path / "work", options=SessionOptions()) as session:
            session.run_turn("look")
        assert tool_rows(turns(log)[1]) == [summary(red)]
        assert stored_tool_rows(home.path) == [summary(red)]

