"""TS11 (cap before redact): a page web_extract shows inside its character budget never carries a
fragment of the profile's own secret, wherever the head+tail cut falls across it, and the full text
it saves for paging carries none either.

The page is a long filler with the secret planted at an offset near either cut boundary. `main`
cut tool output first and scrubbed after, so an 83-char `sk-ant-api03-...` key starting one
character before the tail boundary came out 82 characters long (`k-ant-api03-Zq7x...`); its
offset is the `@example`. Broken variant evidence: `_refs/tmp/tools3/media/broken/ts11-web.txt`.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.tools.net import exact_redactor
from hermes.tools.web._pages import present

LIMIT = 2000
SECRET = "sk-ant-api03-Zq7x" + "Kp9Lm2Qr8Ts4Vw6Yz1Bc3Df5Gh7Jk0Mn2Pq4Rs6Tu8Vx0Wz2Ab4Cd6Ef8Gh0Ij2Kl4Mn6Op8Qr0St2AA"


def _longest_shared(a: str, b: str) -> int:
    best = 0
    for i in range(len(b)):
        for j in range(i + best + 1, len(b) + 1):
            if b[i:j] in a:
                best = j - i
            else:
                break
    return best


@settings(max_examples=150, deadline=None)
@given(total=st.integers(LIMIT + 200, 9000), near=st.sampled_from(["head", "tail"]), shift=st.integers(-90, 90),
       newline_every=st.sampled_from([0, 40, 97]))
@example(total=6000, near="tail", shift=-1, newline_every=0)
def test_no_secret_fragment_survives_the_window(total: int, near: str, shift: int, newline_every: int) -> None:
    head_budget = int(LIMIT * 0.75)
    boundary = head_budget if near == "head" else total - (LIMIT - head_budget)
    offset = max(0, min(total - len(SECRET), boundary + shift))
    filler = "".join("\n" if newline_every and i % newline_every == 0 else "x" for i in range(total))
    page = filler[:offset] + SECRET + filler[offset + len(SECRET):]
    with tempfile.TemporaryDirectory() as tmp:
        cache = Path(tmp)
        shown = present([{"url": "https://example.com/p", "title": "t", "content": page, "raw_content": page}],
                        LIMIT, cache, exact_redactor({"ANTHROPIC_API_KEY": SECRET}))
        text = shown[0]["content"]
        saved = "".join(p.read_text() for p in cache.glob("*.md"))
    assert _longest_shared(text, SECRET) < 8
    assert _longest_shared(saved, SECRET) < 8
