"""Build the benchmark's conversation: a long, real-shaped chat from the repository's own Markdown.

Each assistant reply is a stretch of a real document (prose, lists, tables, fenced code in many
languages); every seventh reply gains display and inline math, the shapes KaTeX draws. User turns
are the document's first heading as a question. Deterministic: the same tree gives the same file.

    python3 make-data.py <repo> <out.json> [turns]
"""

import json
import re
import sys
from pathlib import Path

MATH = (
    "\n\nThe loss is $L(\\theta) = -\\sum_i y_i \\log \\hat y_i$ and its gradient follows:\n\n"
    "$$\n\\nabla_\\theta L = \\frac{1}{N} \\sum_{i=1}^{N} (\\hat y_i - y_i) x_i\n$$\n\n"
    "With $\\alpha = 0.01$ the update is $\\theta \\leftarrow \\theta - \\alpha \\nabla_\\theta L$.\n"
)
FRONT = re.compile(r"\A---\n.*?\n---\n", re.S)
MDX = re.compile(r"^(import .*|export .*|<[A-Z][^>]*/?>|</[A-Z][^>]*>)$", re.M)


def replies(repo: Path) -> list[tuple[str, str]]:
    out = []
    for path in sorted((repo / "docs/content/en").rglob("*.md")):
        text = MDX.sub("", FRONT.sub("", path.read_text(encoding="utf-8")))
        if len(text) < 2500 or "```" not in text:
            continue
        title = next((line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("#")), path.stem)
        out.append((title, text[:6000]))
    return out


def main() -> None:
    repo, dest = Path(sys.argv[1]), Path(sys.argv[2])
    turns = int(sys.argv[3]) if len(sys.argv) > 3 else 200
    docs = replies(repo)
    messages = []
    for i in range(turns):
        title, body = docs[(i * 7) % len(docs)]
        messages.append({"id": f"u{i}", "role": "user", "text": f"Can you explain {title}?"})
        messages.append({"id": f"a{i}", "role": "assistant", "text": body + (MATH if i % 7 == 3 else "")})
    stream = docs[len(docs) // 2][1][:8000] + MATH
    dest.write_text(json.dumps({"messages": messages, "stream": stream}), encoding="utf-8")
    chars = sum(len(m["text"]) for m in messages)
    fences = sum(m["text"].count("```") // 2 for m in messages)
    print(f"{len(messages)} messages, {chars} chars, {fences} code blocks, from {len(docs)} documents")


if __name__ == "__main__":
    main()
