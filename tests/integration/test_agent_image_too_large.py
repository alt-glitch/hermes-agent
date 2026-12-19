"""A picture the provider refuses as too large is sent again shrunk, and stays shrunk (harness invariant 16a).

Real `Session`s against the scripted provider over real HTTP. `main` (agent/turn_recovery.py:691-701,
agent/conversation_compression_image_shrink.py) answers `image_too_large` by re-encoding the request's data-URL
pictures to 4 MB, or to the per-side pixel cap the refusal names (`_image_error_max_dimension`, 8000 px when it names
none), and retrying once; only when nothing could be shrunk does the error stand (and the fallback chain is tried,
#112473). Before this, the rewrite had no repair for the reason: the turn failed, and every later turn sent the same
refused picture again, so the conversation stayed dead. Here the shrunk form is also what later requests send, so a
refusal is paid once per route, not once per request as in `main`.
"""

import base64
import io
import os
import threading
from pathlib import Path
from typing import Any

from PIL import Image
from tests.integration.test_agent_session import bodies, provider

from hermes.agent import Session, SessionOptions, Upload
from hermes.agent.events import RowStored

VISION = "  supports_vision: true\n"
LIMIT = 4 * 1024 * 1024   # main's _IMAGE_SHRINK_TARGET_BYTES, as the length of the data URL


def noise(path: Path, size: tuple[int, int]) -> Path:
    """A PNG that does not compress (random pixels), so its size follows its dimensions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3)).save(path, format="PNG")
    return path


def pictures(body: dict[str, Any]) -> list[str]:
    return [part["image_url"]["url"] for message in body["messages"] if isinstance(message.get("content"), list)
            for part in message["content"] if part.get("type") == "image_url"]


def side(url: str) -> int:
    with Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))) as image:
        return max(image.size)


def conversation(tmp_path: Path, refusal: str, picture: Path) -> list[dict[str, Any]]:
    steps = [{"status": 400, "error": refusal}, {"text": "Seen."}, {"text": "Hi."}]
    with provider(tmp_path, steps, VISION) as (home, environ, log):
        with Session.open(home, environ=environ, cwd=tmp_path / "work", options=SessionOptions()) as session:
            first = session.run_turn("what is this?", images=[picture])
            second = session.run_turn("never mind, say hi")
        assert (first.text, second.text) == ("Seen.", "Hi.")
        return [body for body in bodies(log) if body.get("tools")]


def test_a_picture_over_the_byte_limit_is_shrunk_once_and_later_turns_send_the_shrunk_one(tmp_path: Path) -> None:
    big = noise(tmp_path / "in" / "big.png", (1400, 1400))
    sent = conversation(tmp_path, "image exceeds 5 MB maximum: 6123456 bytes > 5242880 bytes", big)
    assert len(sent) == 3                                    # the refused request, its retry, the next turn
    [refused], [retried], [later] = (pictures(body) for body in sent)
    assert len(refused) > LIMIT and len(retried) <= LIMIT
    assert later == retried                                  # the same bytes: the cached prefix holds


def test_a_picture_over_the_named_side_limit_is_shrunk_to_it(tmp_path: Path) -> None:
    wide = noise(tmp_path / "in" / "wide.png", (3000, 200))
    refusal = ("messages.0.content.1.image.source.base64.data: At least one of the image dimensions exceed max "
               "allowed size for many-image requests: 2000 pixels")
    sent = conversation(tmp_path, refusal, wide)
    assert len(sent) == 3
    [refused], [retried], [later] = (pictures(body) for body in sent)
    assert side(refused) == 3000 and side(retried) <= 2000
    assert later == retried


def test_a_steered_picture_the_provider_refuses_as_too_large_is_shrunk_like_an_idle_one(tmp_path: Path) -> None:
    """Harness invariants 31 and 16 together: a picture sent as a steer joins the running turn as the route takes
    pictures, so a refusal of its size is answered as an idle picture's is (shrunk once, the turn goes on), and the
    conversation is not dead for the next message."""
    big = noise(tmp_path / "in" / "big.png", (1400, 1400))
    asked = threading.Event()
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "printf hi"}}], "until": asked},
             {"status": 400, "error": "image exceeds 5 MB maximum: 6123456 bytes > 5242880 bytes"},
             {"text": "Seen."}, {"text": "Hi."}]
    with provider(tmp_path, steps, VISION) as (home, environ, log):
        with Session.open(home, environ=environ, cwd=tmp_path / "work", options=SessionOptions()) as session:
            outcome: list[Any] = []
            running = threading.Event()
            # the person's row stored: the turn is running and takes steers (its reply is held until `asked`)
            turn = threading.Thread(target=lambda: outcome.append(session.run_turn(
                "run the command", lambda event: running.set() if isinstance(event, RowStored) else None)))
            turn.start()
            try:
                assert running.wait(30), "the turn never started"
                assert session.steer("and look at this", uploads=(Upload("u1", big.name, "image/png"),),
                                     pictures=(big,))
            finally:
                asked.set()
                turn.join(60)
            second = session.run_turn("never mind, say hi")
        assert ([r.text for r in outcome], second.text) == (["Seen."], "Hi.")
        sent = [body for body in bodies(log) if body.get("tools")]
    assert len(sent) == 4                     # the command, the refused steer, its retry, the next turn
    [], [refused], [retried], [later] = (pictures(body) for body in sent)
    assert len(refused) > LIMIT and len(retried) <= LIMIT
    assert later == retried
