"""`hermes.tools.media.vision.pixels.fit`: what the retry after an `image_too_large` refusal sends, and what a session sends from
then on (harness invariant 16a).

Properties mined from `main`'s image-shrink fixes (agent/conversation_compression_image_shrink.py):
- a picture is only replaced by one within the limit, on the axis that was over: a pixel downscale may re-encode a
  PNG to more bytes, and a byte-only gate on a side refusal wedges the conversation (the "accept gate MUST use the
  axis that triggered the shrink" fix);
- a picture that cannot be brought within the limit is reported, so no retry resends the refused bytes;
- links are the provider's to fetch and pictures within the limit are left alone (copy-on-write, never degraded);
- here also: the same picture under the same limit shrinks to the same bytes, and fitting is idempotent, so every
  later request carries identical bytes and the cached prefix holds.
"""

import base64
import io
import random

from hypothesis import given, settings
from hypothesis import strategies as st
from PIL import Image

from hermes.model.pictures import PictureLimit
from hermes.tools.media.vision.pixels import fit, fitted_url


def picture(width: int, height: int, kind: str, seed: int, noisy: bool) -> str:
    rng = random.Random(seed)
    if noisy:
        image = Image.frombytes("RGB", (width, height), rng.randbytes(width * height * 3))
    else:
        image = Image.new("RGB", (width, height), (rng.randrange(256), rng.randrange(256), rng.randrange(256)))
    out = io.BytesIO()
    image.save(out, format=kind)
    mime = "image/png" if kind == "PNG" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(out.getvalue()).decode()}"


def size(url: str) -> tuple[int, int]:
    with Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))) as image:
        return image.size


pictures = st.builds(picture, st.integers(64, 900), st.integers(64, 900), st.sampled_from(["PNG", "JPEG"]),
                     st.integers(0, 2**16), st.booleans())
limits = st.builds(PictureLimit, st.integers(20_000, 1_500_000), st.integers(512, 1200))


@settings(max_examples=40, deadline=None)
@given(pictures, limits)
def test_a_fitted_picture_is_within_the_limit_or_reported_unfittable(url: str, limit: PictureLimit) -> None:
    fitted = fitted_url(url, limit)
    within = len(url) <= limit.max_bytes and max(size(url)) <= limit.max_side
    if within:
        assert fitted == url                       # never degraded when it already fits
    elif fitted is not None:
        assert len(fitted) <= limit.max_bytes and max(size(fitted)) <= limit.max_side
        assert fitted_url(fitted, limit) == fitted   # idempotent: the next request sends the same bytes
    assert fitted_url(url, limit) == fitted          # deterministic


@settings(max_examples=25, deadline=None)
@given(st.lists(pictures, min_size=1, max_size=3), limits)
def test_fit_replaces_only_pictures_over_the_limit_and_says_when_one_cannot_fit(urls: list[str],
                                                                                limit: PictureLimit) -> None:
    messages = ({"role": "system", "content": "s"},
                {"role": "user", "content": [{"type": "text", "text": "look"},
                                             *({"type": "image_url", "image_url": {"url": u}} for u in urls),
                                             {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}]})
    out, whole = fit(messages, limit)
    assert out[0] == messages[0]
    sent = [part["image_url"]["url"] for part in out[1]["content"] if part["type"] == "image_url"]
    assert sent[-1] == "https://example.com/a.png"
    expected = [fitted_url(u, limit) for u in urls]
    assert whole == all(e is not None for e in expected)
    assert sent[:-1] == [e if e is not None else u for e, u in zip(expected, urls, strict=True)]
    shrunk: dict = {}
    assert fit(messages, limit, shrunk) == (out, whole) == fit(messages, limit, shrunk)
