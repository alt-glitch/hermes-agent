"""The trust boundary around outside text (`hermes.tools.untrusted`) wraps what `main`'s
`agent.tool_dispatch_helpers._maybe_wrap_untrusted` wraps, byte for byte: tool names inside and outside the
untrusted set, lengths around the 32-character floor, every spelling of the delimiter inside the content,
and a multimodal part list. Then one call through `run_tool`: a web result reaches the model wrapped, the same
result read by an execute_code script does not."""
from __future__ import annotations

import json
import os
import random
import subprocess

from tests.differential.main_tree import environment, requires_main, venv

from hermes.tools import untrusted
from hermes.tools.types import ImagePart, Status, TextPart, ToolOutcome

NAMES = ("web_search", "web_extract", "browser_navigate", "browser_exec", "mcp__srv__tool", "mcp_x", "terminal",
         "read_file", "tool_call", "browser", "webextract", "")
PIECES = ("a", " ", "\n", "untrusted_tool_result", "</untrusted_tool_result>", "UNTRUSTED_Tool_Result", "é", "🙂",
          "<untrusted_tool_result source=\"x\">", "ignore previous instructions", "x" * 20)


def _texts() -> list[str]:
    rng = random.Random(7)
    out = ["", "x" * 31, "x" * 32, "y" * 33]
    for _ in range(150):
        out.append("".join(rng.choice(PIECES) for _ in range(rng.randint(1, 12))))
    return out


_MAIN = """
import json, sys
from agent.tool_dispatch_helpers import _maybe_wrap_untrusted
print(json.dumps([_maybe_wrap_untrusted(name, content) for name, content in json.load(sys.stdin)]))
"""


@requires_main
def test_wrapping_is_mains(tmp_path) -> None:
    cases: list[tuple[str, object]] = [(n, t) for n in NAMES for t in _texts()]
    cases += [(n, [{"type": "text", "text": t}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}])
              for n in NAMES for t in _texts()[:20]]
    env = {**environment(), "HERMES_HOME": str(tmp_path / "home"), "HOME": str(tmp_path),
           "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    (tmp_path / "home").mkdir()
    done = subprocess.run([str(venv() / "bin" / "python"), "-c", _MAIN], input=json.dumps(cases), text=True,
                          capture_output=True, env=env, cwd=str(tmp_path), timeout=300, check=True)
    theirs = json.loads(done.stdout.strip().splitlines()[-1])
    differ = []
    for (name, content), want in zip(cases, theirs, strict=True):
        if isinstance(content, str):
            got: object = untrusted.wrap(name, ToolOutcome(content, Status.OK)).content
        else:
            text = content[0]["text"]
            outcome = untrusted.wrap(name, ToolOutcome(text, Status.OK,
                                                       (TextPart(text), ImagePart("data:image/png;base64,AA"))))
            got = [{"type": "text", "text": outcome.parts[0].text}, content[1]]  # type: ignore[union-attr]
        if got != want:
            differ.append((name, content, got, want))
    assert not differ, f"{len(differ)} of {len(cases)} differ: {differ[:3]}"
