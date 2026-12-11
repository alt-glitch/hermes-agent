"""What an IRC channel shows for a model's reply: the rewrite's lines (`irc.lines_for`) against
`main`'s (`IRCAdapter._strip_markdown`, then its byte-bounded line split for the target), on
real-looking replies and generated soups with long lines, multi-byte text and Markdown. Equal for
every case and target.
"""
from __future__ import annotations

import random

from baseline import requires_baseline, run_baseline

from hermes.gateway.platforms.irc import lines_for

pytestmark = requires_baseline

_PIECES = ["**", "*", "__", "_", "`", "```", "```sh\n", "\n", "\n\n", " ", "word", "snake_case", "é", "😀", "漢字",
           "[label](https://e.com/x)", "![img](https://e.com/i.png)", "x" * 120, "longword" * 30]
_CODE = r"""
import json, sys
from plugins.platforms.irc.adapter import IRCAdapter, _split_lines, _privmsg_budget
out = []
for text, target in json.load(sys.stdin):
    paragraphs = [p for p in IRCAdapter._strip_markdown(text).split("\n") if p.strip()]
    out.append(_split_lines(paragraphs, min(450, _privmsg_budget(target))) or [""])
print(json.dumps(out))
"""


def test_lines_match_main() -> None:
    rng = random.Random(3)
    cases = [("**Sure.**\n\nSee [the docs](https://d.io)\n\n`ok`", "alice")]
    cases += [("".join(rng.choice(_PIECES) for _ in range(rng.randint(1, 40))),
               rng.choice(["#lab", "alice", "#" + "c" * 60])) for _ in range(1500)]
    assert [lines_for(text, target) for text, target in cases] == run_baseline(_CODE, [list(c) for c in cases])
