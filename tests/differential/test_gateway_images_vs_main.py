"""Which pictures a reply links, what its text becomes without them, and what a streaming preview shows:
`hermes.gateway.delivery.images` against `main`'s own functions over generated replies.

`main`: `gateway/platforms/base.py` `BasePlatformAdapter.extract_images` (the pictures and the cleaned text) and
`_is_animation_url` (sent as an animation), `gateway/stream_consumer_directives.py`
`strip_image_tags_for_display` (the preview) and `_PENDING_IMAGE_RE` (a preview frame held while its end may still
become a tag), checked on every prefix of each reply as a stream shows it.

Replies are built from the pieces those functions turn on: Markdown and HTML image tags with image extensions,
image hosts (fal.media, replicate.delivery), query strings and links that are not images; tags at the start, the
end and mid-sentence; blank-line runs around them; the same URL twice; sentences ending in "!"; a tag cut off.

Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""

import random

from baseline import requires_baseline, run_baseline

from hermes.gateway.delivery import images

_CODE = r"""
import json, sys
from gateway.platforms.base import BasePlatformAdapter
from gateway.stream_consumer_directives import _PENDING_IMAGE_RE, strip_image_tags_for_display
out = []
for text in json.load(sys.stdin):
    found, cleaned = BasePlatformAdapter.extract_images(text)
    out.append({
        "images": [[url, alt, BasePlatformAdapter._is_animation_url(url)] for url, alt in found],
        "text": cleaned,
        "preview": strip_image_tags_for_display(text),
        "pending": [i for i in range(len(text) + 1)
                    if _PENDING_IMAGE_RE.search(strip_image_tags_for_display(text[:i]))],
    })
print(json.dumps(out))
"""

URLS = ["https://fal.media/files/cat.png", "https://example.com/a.jpg?size=large", "https://example.com/fun.GIF",
        "https://cdn.example.com/x.gif?v=2", "https://replicate.delivery/pbxt/abc/out.webp",
        "https://example.com/page", "https://fal-cdn.example/img", "https://v3.fal.media/files/abc",
        "http://example.org/photo.jpeg"]
ALTS = ["", "a cat", "chart: Q3", "rocket 🚀", "multi\nline"]
PROSE = ["Here you go", "Done!", "Wow!", "Look at this:", "1. first\n2. second", "`code ![x](y)`", "**bold**",
         "see [docs](https://example.com/docs)", "chart:!", "end."]
GAPS = ["", " ", "\n", "\n\n", "\n\n\n\n", "\r\n"]


def _piece(rng: random.Random) -> str:
    url = rng.choice(URLS)
    match rng.randrange(5):
        case 0 | 1:
            return f"![{rng.choice(ALTS)}]({url})"
        case 2:
            return rng.choice([f'<img src="{url}">', f"<img src='{url}' />", f"<img src={url}></img>"])
        case 3:
            return f"![{rng.choice(ALTS)}]({url}"[: rng.randrange(2, 30)]   # cut off mid-tag
        case _:
            return rng.choice(PROSE)


def _replies(count: int) -> list[str]:
    rng = random.Random(7)
    out = ["", "plain text", "![](https://fal.media/a.png)", "Here:\n\n![a](https://x.io/a.gif)\n\n\n\nDone"]
    while len(out) < count:
        out.append("".join(_piece(rng) + rng.choice(GAPS) for _ in range(rng.randint(1, 6))))
    return out


@requires_baseline
def test_linked_pictures_and_previews_as_mains() -> None:
    replies = _replies(300)
    expected = run_baseline(_CODE, replies)
    for text, theirs in zip(replies, expected, strict=True):
        found, cleaned = images.extract(text)
        assert [[i.url, i.alt, i.animated] for i in found] == theirs["images"], text
        assert cleaned == theirs["text"], text
        assert images.hide(text) == theirs["preview"], text
        held = [i for i in range(len(text) + 1) if images.pending(images.hide(text[:i]))]
        assert held == theirs["pending"], text
