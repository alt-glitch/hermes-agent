"""AC5 (send path writes through into persisted history) and AC3 (prompt-cache prefix forked mid-session),
for pictures a resumed conversation sends again.

A stored user row keeps each picture as a `[screenshot]` line beside its `[Image attached at: <path>]`
hint; each request rebuilds the newest kept pictures as `image_url` parts (`Transcript.rewire`, the
session's replay). Over generated conversations (rows from the store and rows still live as part lists,
zero to three pictures a row, some files swept or changed since, any replay window) this checks that:

- building a request never changes a byte of the transcript's rows, and building it twice gives the
  same request (`main` fixed the image-shrink write-through in e762a5a473; the rewrite's rows are the
  very dicts `wire()` hands out, so an in-place rebuild would write into the transcript and the store);
- each rebuilt row is its stored row again (stored form of the request row == the stored row);
- as the conversation grows, an earlier request's messages stay a prefix of the next one's unless the
  replay frontier moved (at most once per `keep` new pictures, `main`'s batched frontier);
- every picture a request sends is bytes the profile kept (their digest names a `native-inputs`
  directory): a file changed since keeps its text (`main` c1b4b62a49 replays only bytes whose digest
  still matches).

Broken variants shown to fail it: `_refs/tmp/agent2/img/broken/` (an in-place rebuild; a newest-`keep`
window without batches).
"""

import base64
import copy
import hashlib
import io
import itertools
import tempfile
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from PIL import Image as PILImage

from hermes.agent import Transcript
from hermes.agent.images import durable, frontier, native_parts, replay, retain
from hermes.core.home import Home


def png(colour: tuple[int, int, int]) -> bytes:
    """A real one-pixel PNG (the media type is read from the bytes by Pillow)."""
    out = io.BytesIO()
    PILImage.new("RGB", (1, 1), colour).save(out, format="PNG")
    return out.getvalue()
# A picture: its colour (bytes), and what happened to the kept file since: kept, swept, changed.
PICTURE = st.tuples(st.integers(0, 6), st.sampled_from(["kept", "kept", "kept", "swept", "changed"]))
ROW = st.tuples(st.sampled_from(["", "look", "and this?\nline two"]), st.lists(PICTURE, max_size=3),
                st.booleans())  # text, pictures, still live (a part list) rather than stored
CONVERSATION = st.lists(ROW, min_size=1, max_size=7)
ONE_KEPT = [("look", [(0, "kept")], False)]


def build(home: Home, conversation: list[tuple[str, list[tuple[int, str]], bool]]) -> list[dict[str, Any]]:
    """The rows as a resumed session holds them: stored rows as text, live ones as part lists."""
    rows: list[dict[str, Any]] = []
    for n, (text, pictures, live) in enumerate(conversation):
        sources = []
        for colour, _fate in pictures:
            source = home.path / "in" / f"{n}-{len(sources)}.png"
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(png((colour, n, len(sources))))
            sources.append(retain(home, source) or source)
        parts, _attached, _skipped = native_parts(text, sources)
        rows.append({"role": "user", "content": [dict(p) for p in parts] if live and sources else
                     durable(list(parts)) if sources else text or "hi"})
        for (_colour, fate), kept in zip(pictures, sources, strict=True):
            if fate == "swept":
                kept.unlink(missing_ok=True)
            elif fate == "changed" and kept.exists():
                kept.write_bytes(kept.read_bytes() + b"!")
        rows.append({"role": "assistant", "content": f"reply {n}"})
    return rows


def pictures_in(rows: list[dict[str, Any]]) -> int:
    count = 0
    for row in rows:
        content = row["content"]
        if row["role"] == "user":
            count += content.count("[screenshot]") if isinstance(content, str) else sum(
                p.get("type") == "image_url" for p in content)
    return count


def sent_pictures(request: tuple[Any, ...]) -> list[bytes]:
    """The bytes of every picture a request sends (each `image_url` part's `data:` URL decoded)."""
    out = []
    for message in request:
        content = message.get("content")
        for part in content if isinstance(content, list) else ():
            if part.get("type") == "image_url":
                url = part["image_url"]["url"]
                out.append(base64.b64decode(url.split(",", 1)[1]))
    return out


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(conversation=CONVERSATION, keep=st.integers(1, 4))
@example(conversation=ONE_KEPT, keep=3)
def test_replay_never_writes_into_the_rows_and_keeps_the_prefix(conversation: list, keep: int) -> None:
    with tempfile.TemporaryDirectory() as scratch:
        home = Home.at(Path(scratch))
        root = home.path.joinpath("cache", "documents", "native-inputs").resolve()
        rows = build(home, conversation)
        requests = []
        for end in range(2, len(rows) + 1, 2):
            transcript = Transcript.restore("system", rows[:end])
            transcript.rewire = lambda messages, typed: replay(messages, typed, keep, root)
            before = copy.deepcopy(transcript.messages)
            request = transcript.wire()
            assert transcript.messages == before, "building the request changed the transcript's rows"
            assert transcript.wire() == request
            for sent, row in zip(request[1:], before, strict=True):
                assert durable(sent["content"]) == durable(row["content"])
            for raw in sent_pictures(request):
                assert (root / hashlib.sha256(raw).hexdigest()).is_dir(), \
                    "a picture went to the model as bytes the profile did not keep (changed since)"
            requests.append((request, frontier(pictures_in(rows[:end]), keep)))
        for (earlier, moved_from), (later, moved_to) in itertools.pairwise(requests):
            if moved_from == moved_to:
                assert later[:len(earlier)] == earlier, "the cached prefix changed with the frontier still"
        if conversation == ONE_KEPT:  # the picture really went back
            [kept] = list(root.rglob("*.png"))
            assert hashlib.sha256(kept.read_bytes()).hexdigest() == kept.parent.name
            assert [p["type"] for p in requests[-1][0][1]["content"]] == ["text", "image_url"]
