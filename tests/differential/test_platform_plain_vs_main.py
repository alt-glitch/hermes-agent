"""What a plain-text platform (SMS, iMessage, LINE, IRC) shows for a model's reply: the rewrite's
`strip_markdown` against `main`'s (`gateway/platforms/helpers.py`), on real-looking replies and on
generated Markdown soups (emphasis runs, underscores inside words, fences with info words, inline
code, headings, links with web and other targets, blank-line runs), with link targets dropped and
kept. Equal for every case: the text a phone shows is the text `main` sent.
"""
from __future__ import annotations

import random

from baseline import requires_baseline, run_baseline

from hermes.gateway.platforms.plain_text import strip_markdown

pytestmark = requires_baseline

REPLIES = [
    "**Done.** See `notes.md` and [the doc](https://x.io)",
    "## Plan\n\n1. *Check* the logs\n2. Run `make test`\n\n\n\nThanks!",
    "```python\ndef f(a, b):\n    return a*b*2\n```\nThat's `f`.",
    "Use snake_case_names and __init__ freely; _this_ is italic, __this__ bold.",
    "[mail me](mailto:a@b.c) or [https://x.io](https://x.io) or [docs](/local/path)",
    "Price: 5 * 3 = 15, and 2*4*6 too.",
]
_PIECES = ["**", "*", "__", "_", "`", "```", "```py\n", "# ", "### ", "\n", "\n\n\n", " ", "word", "snake_case",
           "[label](https://e.com/x)", "[l](mailto:x@y)", "[a](b", "]", "(", ")", "https://bare.io", "é", "😀"]


def _soups(count: int) -> list[str]:
    rng = random.Random(5)
    return ["".join(rng.choice(_PIECES) for _ in range(rng.randint(1, 30))) for _ in range(count)]


_CODE = r"""
import json, sys
from gateway.platforms.helpers import strip_markdown
print(json.dumps([[strip_markdown(t), strip_markdown(t, keep_link_targets=True)] for t in json.load(sys.stdin)]))
"""


def test_plain_text_matches_main() -> None:
    texts = REPLIES + _soups(2000)
    theirs = run_baseline(_CODE, texts)
    ours = [[strip_markdown(t), strip_markdown(t, keep_link_targets=True)] for t in texts]
    assert ours == theirs
