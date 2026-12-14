"""What a provider takes of a picture, as its `image_too_large` refusal states it (`PictureLimit`), and the shape of
the function that brings a request's pictures within it (`Fitter`; the resizer is `hermes.tools.media.vision.pixels.
fit`, handed to the `Caller` by the session, since resizing needs Pillow and the tools layer owns it).
"""

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

IMAGE_PARTS = frozenset({"image_url", "input_image"})
SHRINK_TARGET = 4 * 1024 * 1024   # main: 4 MB leaves headroom under Anthropic's 5 MB
SIDE_CAP = 8000                   # main: Anthropic's per-side cap, when the refusal names none
_PATCHES = re.compile(r"exceeding the limit of\s*(\d{2,7})")
_SIDE = re.compile(r"max allowed size(?:\s+for [^:]+)?:\s*(\d{3,5})\s*pixels?")


@dataclass(frozen=True, slots=True)
class PictureLimit:
    """The largest picture a provider takes, as its `image_too_large` refusal states it: the data URL's length in
    bytes, and the longer edge in pixels."""

    max_bytes: int = SHRINK_TARGET
    max_side: int = SIDE_CAP

    @classmethod
    def of(cls, refusal: str) -> PictureLimit:
        """main's `_image_error_max_dimension`: OpenAI's Codex Responses names a budget of 32 px patches (a square
        is the worst case, so a side of isqrt(budget) * 32 px); Anthropic names a per-side cap in pixels. A side
        outside 512..8000 px is not believed."""
        text = refusal.lower()
        side = None
        if "patches after processing" in text:
            if match := _PATCHES.search(text):
                side = math.isqrt(int(match.group(1))) * 32
        elif "image" in text and "dimension" in text and (match := _SIDE.search(text)):
            side = int(match.group(1))
        return cls(max_side=side if side is not None and 512 <= side <= SIDE_CAP else SIDE_CAP)

    def tighter(self, other: PictureLimit) -> PictureLimit:
        return PictureLimit(min(self.max_bytes, other.max_bytes), min(self.max_side, other.max_side))


type Fitter = Callable[[Sequence[Mapping[str, object]], PictureLimit], tuple[tuple[Mapping[str, object], ...], bool]]
"""`fit(messages, limit) -> (messages with every data-URL picture within limit, whether all fit)`."""
