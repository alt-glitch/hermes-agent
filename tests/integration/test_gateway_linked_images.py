"""Pictures a reply links, through the real gateway process to a Telegram stand-in (`telegram_standin.py`), with
`tests/e2e/fake_provider.py` as the model.

What a Telegram user sees when the model answers with `![alt](url)` (`main`'s `extract_images`): the text
without the tag, then the picture as a photo and a GIF as an animation, each by its URL with the alt text as
its caption; while the reply streams, no preview shows a tag (or the start of one) that the final message
then drops. The pictures are served on this host, so the profile allows private URLs
(`security.allow_private_urls`); without that the photo's URL is refused and goes as its link.
"""

import functools
import http.server
import importlib.util
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from telegram_standin import StandIn
from waiting import until

from hermes.gateway.delivery.writes import ATTEMPTS

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_linked", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
TOKEN = "123456:TEST-token"
GIF = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00"
       b"\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;")
pytestmark = pytest.mark.platforms("posix")


@pytest.fixture
def pictures(tmp_path: Path) -> Iterator[str]:
    """A file server on this host with `cat.png` and `dance.gif`."""
    root = tmp_path / "pictures"
    root.mkdir()
    (root / "dance.gif").write_bytes(GIF)
    (root / "cat.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def gateway(tmp_path: Path) -> Iterator[Callable[..., tuple[StandIn, Path]]]:
    procs: list[subprocess.Popen[bytes]] = []
    closers: list[Callable[[], None]] = []
    standin = StandIn(TOKEN)
    closers.append(standin.close)

    def start(steps: list[dict[str, Any]], config: str) -> tuple[StandIn, Path]:
        home = tmp_path / "home"
        home.mkdir()
        server = fake_provider.serve(steps, tmp_path / "requests.jsonl")
        closers.append(lambda: (server.shutdown(), server.server_close()))
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"telegram:\n  base_url: {standin.url}\n{config}")
        (home / ".env").write_text(f"OPENAI_API_KEY=sk-fake\nTELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_ALLOWED_USERS=111\n"
                                   "TELEGRAM_HOME_CHANNEL=999\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "TELEGRAM_"))}
        env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
        procs.append(subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, cwd=home,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        log = home / "logs" / "gateway.log"
        until(lambda: log.exists() and "telegram connected as" in log.read_text(), timeout=30,
              why=lambda: log.read_text() if log.exists() else "no gateway log")
        return standin, home

    yield start
    for proc in procs:
        proc.terminate()
        proc.wait(timeout=20)
    for close in reversed(closers):
        close()


def _writes(standin: StandIn) -> list[tuple[str, dict[str, Any]]]:
    with standin.lock:
        return [(name, params) for name, params in standin.calls
                if name in ("sendMessage", "editMessageText", "sendPhoto", "sendAnimation", "sendMessageDraft",
                            "sendMediaGroup")]


def test_linked_pictures_follow_the_text_as_a_photo_and_an_animation(gateway, pictures: str) -> None:
    reply = f"Here is the cat:\n\n![a cat]({pictures}/cat.png)\n\n\n\nAnd a dance <img src=\"{pictures}/dance.gif\">"
    standin, _home = gateway([{"text": reply}], "security:\n  allow_private_urls: true\n")
    standin.user_says("show me")
    standin.wait(lambda: standin.sent("sendAnimation") and standin.sent("sendPhoto"))
    writes = _writes(standin)
    # `main`'s Telegram sends a reply's GIFs one by one ahead of its photos (`send_multiple_images`)
    assert [name for name, _ in writes] == ["sendMessage", "sendAnimation", "sendPhoto"]
    assert writes[0][1]["text"] == "Here is the cat:\n\nAnd a dance"
    assert writes[1][1]["animation"] == f"{pictures}/dance.gif" and "caption" not in writes[1][1]
    assert (writes[2][1]["photo"], writes[2][1]["caption"]) == (f"{pictures}/cat.png", "a cat")


def test_a_photo_url_the_guard_refuses_goes_as_its_link(gateway, pictures: str) -> None:
    standin, _home = gateway([{"text": f"Look\n![a cat]({pictures}/cat.png)"}], "")
    standin.user_says("show me")
    standin.wait(lambda: len(standin.sent()) >= 2)
    assert [p["text"] for p in standin.sent()] == ["Look", f"a cat\n{pictures}/cat.png"]
    assert not standin.sent("sendPhoto")


def test_no_streamed_preview_shows_a_tag_the_final_message_drops(gateway, pictures: str) -> None:
    reply = (f"First a few words so the preview starts, then the picture ![a cat]({pictures}/cat.png) and "
             f"after it more words, enough for another frame or two of the preview to be shown.")
    config = ("security:\n  allow_private_urls: true\n"
              "streaming:\n  enabled: true\n  transport: edit\n  edit_interval: 0.05\n  buffer_threshold: 5\n")
    standin, _home = gateway([{"text": reply, "chunk_delay": 0.03}], config)
    standin.user_says("show me")
    standin.wait(lambda: standin.sent("sendPhoto"))
    texts = [params["text"] for name, params in _writes(standin) if name in ("sendMessage", "editMessageText")]
    assert len(texts) >= 3, texts   # previews were shown while it streamed
    for text in texts:
        assert "![" not in text and "](" not in text and "cat.png" not in text, text
    assert texts[-1].startswith("First a few words") and texts[-1].endswith("frame or two of the preview to be shown.")



def test_a_photo_telegram_refuses_by_url_is_downloaded_and_uploaded(gateway, pictures: str) -> None:
    standin, _home = gateway([{"text": f"Look\n![a cat]({pictures}/cat.png)"}],
                             "security:\n  allow_private_urls: true\n")
    for _ in range(ATTEMPTS):   # each of the gateway's attempts at the write
        standin.refuse("sendPhoto", 400, "Bad Request: wrong file identifier/HTTP URL specified")
    standin.user_says("show me")
    standin.wait(lambda: len(standin.sent("sendPhoto")) > ATTEMPTS)
    *by_url, uploaded = standin.sent("sendPhoto")
    assert [p["photo"] for p in by_url] == [f"{pictures}/cat.png"] * ATTEMPTS
    name, data = uploaded["photo"]
    assert (name, data[:8], uploaded["caption"]) == ("cat.png", b"\x89PNG\r\n\x1a\n", "a cat")
    assert [p["text"] for p in standin.sent()] == ["Look"]   # no link: the picture arrived



def test_a_photo_refused_by_url_and_as_a_photo_arrives_as_a_document_once(gateway, pictures: str) -> None:
    """Telegram's adapter sends a picture it will not take as a photo as a document (main's
    send_image_file did); the gateway then sends no link and nothing twice."""
    standin, _home = gateway([{"text": f"Look\n![a cat]({pictures}/cat.png)"}],
                             "security:\n  allow_private_urls: true\n")
    for _ in range(ATTEMPTS + 1):   # each attempt by URL, then the uploaded photo
        standin.refuse("sendPhoto", 400, "Bad Request: IMAGE_PROCESS_FAILED")
    standin.user_says("show me")
    standin.wait(lambda: standin.sent("sendDocument"))
    assert len(standin.sent("sendPhoto")) == ATTEMPTS + 1 and len(standin.sent("sendDocument")) == 1
    assert [p["text"] for p in standin.sent()] == ["Look"]


def test_a_replys_photos_arrive_as_one_album_after_its_gifs(gateway, pictures: str) -> None:
    """`main`'s Telegram `send_multiple_images`: the GIFs one by one, then the photos as one album, each photo
    with its own caption."""
    reply = f"Three:\n![a cat]({pictures}/cat.png)\n![]({pictures}/dance.gif)\n![a cat again]({pictures}/cat.png?2)"
    standin, _home = gateway([{"text": reply}], "security:\n  allow_private_urls: true\n")
    standin.user_says("show me")
    standin.wait(lambda: standin.sent("sendMediaGroup"))
    writes = _writes(standin)
    assert [name for name, _ in writes] == ["sendMessage", "sendAnimation", "sendMediaGroup"]
    assert [(m["media"], m.get("caption")) for m in writes[2][1]["media"]] == [
        (f"{pictures}/cat.png", "a cat"), (f"{pictures}/cat.png?2", "a cat again")]


def test_an_album_telegram_refuses_goes_photo_by_photo(gateway, pictures: str) -> None:
    standin, _home = gateway([{"text": f"Two:\n![a]({pictures}/cat.png)\n![b]({pictures}/cat.png?2)"}],
                             "security:\n  allow_private_urls: true\n")
    for _ in range(ATTEMPTS):   # each of the gateway's attempts at the album
        standin.refuse("sendMediaGroup", 400, "Bad Request: wrong file identifier/HTTP URL specified")
    standin.user_says("show me")
    standin.wait(lambda: len(standin.sent("sendPhoto")) >= 2)
    assert [(p["photo"], p["caption"]) for p in standin.sent("sendPhoto")] == [
        (f"{pictures}/cat.png", "a"), (f"{pictures}/cat.png?2", "b")]
    assert len(standin.sent("sendMediaGroup")) == ATTEMPTS and [p["text"] for p in standin.sent()] == ["Two:"]
