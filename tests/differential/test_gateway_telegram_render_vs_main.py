"""What a Telegram user sees for a model's reply: the rewrite's HTML against `main`'s MarkdownV2.

`main` sends a final reply as `to_markdown_v2(reply)` with `parse_mode=MarkdownV2` (its default
path; `extra.rich_messages` is off by default), and when Telegram refuses the entities it resends
`_strip_mdv2(chunk)` with no parse mode. The rewrite sends `to_html(reply)` with `parse_mode=HTML`,
and `to_plain(reply)` when refused. Both are parsed here the way Telegram parses them
(`telegram_parse`, after TDLib) into the plain text and the entities the user is shown, and the two
must be equal for every reply in the corpus except the ones in `INTENDED`, where `main` shows
something its own history says it did not mean.

`main` runs in its own interpreter (`HERMES_MAIN`, through `b.sh`), once for the whole corpus.
"""
# ruff: noqa: RUF001 -- the corpus holds the look-alike characters models write
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from typing import Any

import pytest
from main_tree import environment, launcher, requires_main
from telegram_parse import Rejected, Rendered, describe, render

from hermes.gateway.platforms.telegram._format import to_html, to_plain

LONG_PROSE = " ".join(["The quick brown fox jumps over the lazy dog, again and again."] * 50)

CORPUS: dict[str, str] = {
    # --- short real-looking replies -----------------------------------------------------------
    "plain": "Sure! I've set a reminder for 5 p.m. tomorrow.",
    "greeting_emoji": "Hey 👋 How can I help you today?",
    "done": "Done ✅",
    "did_you_mean": "I couldn't find that file. Did you mean `config.yaml`?",
    "question_list": "A few questions before I start:\n\n1. Which branch?\n2. Should I run the tests?\n3. Deadline?",
    "weather": "**Berlin, today**\n\n- 🌤️ Partly cloudy, high of 21°C\n- 💨 Wind 12 km/h (NW)\n- 🌧️ Rain chance: 10%\n\n"
               "Good day for a walk!",
    "git_help": "To undo the last commit but keep your changes:\n\n```bash\ngit reset --soft HEAD~1\n```\n\n"
                "Then check with `git status`.",
    "recipe": "## Pancakes\n\n**Ingredients**\n- 200 g flour\n- 2 eggs\n- 300 ml milk\n\n**Steps**\n1. Whisk "
              "everything.\n2. Rest 10 min.\n3. Fry ~2 min per side.\n\nEnjoy! 🥞",
    "traceback": "The error comes from a missing key:\n\n```\nTraceback (most recent call last):\n  File \"app.py\", "
                 "line 3, in <module>\n    print(cfg[\"name\"])\nKeyError: 'name'\n```\n\nAdd a default: "
                 "`cfg.get(\"name\", \"anon\")`.",
    "json_block": "Here's the payload:\n\n```json\n{\n  \"id\": 42,\n  \"tags\": [\"a\", \"b\"],\n"
                  "  \"ok\": true\n}\n```",
    "summary": "### Summary\n\nThe PR fixes **two bugs**:\n\n* a race in `worker.py` (see _line 42_)\n* a typo in the"
               " docs\n\nNo breaking changes.",
    # --- code ---------------------------------------------------------------------------------
    "fence_lang": "```python\ndef add(a, b):\n    return a + b  # *not* bold\n```",
    "fence_no_lang": "```\nplain block with <tags> & *stars* and _underscores_\n```",
    "fence_leadin": "Run this: ```bash\nls -la | grep '.py'\n```",
    "fence_backticks_backslashes": "```js\nconst s = `line\\n${x}`;\nconst re = /\\d+/;\n```",
    "fence_unclosed": "Streaming code:\n```python\nprint('hello')\n",
    "fence_tilde": "~~~\ncode in tildes\n~~~",
    "fence_in_list": "1. Install:\n    ```bash\n    pip install hermes\n    ```\n2. Run it.",
    "fence_indented_close": "```sh\necho hi\n   ```\nafter",
    "inline_code_markup": "Use `*args, **kwargs`, `[x](y)`, `a_b_c` and `<div>` freely.",
    "inline_code_backtick": "Double ticks: ``a `b` c`` and single `x`.",
    "inline_code_spaces": "Padded: ` x ` and empty `` here.",
    "inline_triple": "The syntax is ```x``` inline.",
    "inline_code_backslash": "Windows: `C:\\Users\\me` and `\\n`.",
    # --- lists and structure ------------------------------------------------------------------
    "nested_unordered": "- fruit\n  - apple\n  - pear\n- veg\n  - leek",
    "mixed_lists": "1. First\n   - sub a\n   - sub b\n2. Second\n   1. deep one\n   2. deep two\n3. Third",
    "star_bullets": "* one\n* two\n    * nested\n*   three spaced",
    "plus_bullets": "+ alpha\n+ beta",
    "paren_numbers": "1) first\n2) second",
    "checkboxes": "- [ ] write tests\n- [x] fix bug",
    "headings": "# Title\n## Section\n### Sub\n#### Deep\nbody text",
    "heading_markup": "## The **main** `idea` and _why_\ntext",
    "heading_no_space": "#hashtag is not a heading",
    "hr_rules": "above\n\n---\n\nmiddle\n\n***\n\nbelow\n\n___\nend",
    "paragraphs": "First paragraph.\n\nSecond paragraph,\nwith a soft break.\n\n\nThird after two blanks.",
    # --- emphasis -----------------------------------------------------------------------------
    "bold_italic": "**bold**, *italic*, ***both***, ~~struck~~.",
    "underscore_styles": "_under italic_ and __double under__ and ___triple___",
    "snake_case": "Call my_function_name() in __init__.py, not __dunder__ names.",
    "nested_emphasis": "**bold *nested italic* bold** and *italic **bold inside** italic*",
    "bold_star_inside": "**rm -rf *.tmp** removes temp files.",
    "escaped_star": "**Use \\*args** to accept many.",
    "math_stars": "2*3*4 = 24 and a * b = c; also **2*3 = 6**.",
    "bold_across_lines": "**bold that\ncontinues** here",
    "italic_across_lines": "*italic that\ncontinues* here",
    "bold_across_paragraph": "**opened\n\nnever closed here** maybe",
    "strike_bold": "~~**gone**~~ and ~~a~~b~~",
    "spoiler": "The answer is ||42||.",
    "unclosed_markers": "**bold without end, *star, `tick, ~~strike and [bracket",
    "intraword_stars": "un*frigging*believable and foo**bar**baz",
    "emphasis_with_code": "**Run `make test` first** then *check `out.log`*",
    # --- links and URLs -----------------------------------------------------------------------
    "link_simple": "See the [Python docs](https://docs.python.org/3/library/re.html).",
    "link_parens": "[Function](https://en.wikipedia.org/wiki/Function_(mathematics)) is defined there.",
    "link_query": "[search](https://example.com/a_b?q=1&lang=en_US#frag) now",
    "link_escaped_url": "[weird](https://example.com/a\\)b) and [pct](https://example.com/my%20file.pdf)",
    "link_markup_label": "[**bold** label_x](https://example.com) here",
    "link_bare_domain": "[docs](example.com/docs) and [Title](Title) and [chat](tg://resolve?domain=x)",
    "link_mailto": "Write to [me](mailto:me@example.com).",
    "link_ftp": "Get it from [mirror](ftp://ftp.example.com/file).",
    "image": "![diagram](https://example.com/img.png)",
    "bare_url": "Docs: https://example.com/some_path_name/file_v2.txt",
    "bare_url_punct": "See https://example.com/docs. Or (https://example.com/x), or https://example.com/?a=1!",
    "bare_url_stars": "**Visit https://example.com/a*b** today",
    "angle_url": "Link: <https://example.com/path>",
    "footnote": "A claim[^1].\n\n[^1]: Source.",
    # --- quotes -------------------------------------------------------------------------------
    "quote": "> To be or not to be.\n\n— Shakespeare",
    "quote_multi": "> line one\n> line two with **bold**\nafter the quote",
    "quote_no_space": ">quote without space\n>second",
    "quote_nested": "> outer\n>> inner\n> outer again",
    "quote_expandable": "**> hidden at first\n> more text||\nvisible",
    "quote_with_list": "> - item one\n> - item two",
    "quote_link_across": "> see [the\n> docs](https://example.com)",
    # --- tables -------------------------------------------------------------------------------
    "table": "| Name | Age | City |\n|------|-----|------|\n| Ann | 31 | Oslo |\n| Bob | 25 | Rome |",
    "table_row_labels": "| | Q1 | Q2 |\n|---|---|---|\n| Revenue | 10 | 12 |\n| Cost | 7 | 8 |",
    "table_code": "| Cmd | What |\n|:---|---:|\n| `ls -a` | list |\n| `rm *.tmp` | delete |",
    "table_two_rows_text": "Results:\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\nThat's all.",
    # --- math ---------------------------------------------------------------------------------
    "latex_inline": "We need $x \\leq y$ and \\alpha \\to \\beta.",
    "latex_display": "$$E = mc^2$$\n\nand \\frac{a}{b} stays.",
    "latex_sum": "The sum $\\sum_{i=1}^{n} i = \\frac{n(n+1)}{2}$ holds.",
    "currency": "Price: $5 and $10, total $15.",
    # --- reserved characters and HTML-looking text ---------------------------------------------
    "reserved_prose": "Use a+b=c, x-y, 3.14! {a|b} #tag (paren) [bracket] ~tilde `tick > gt.",
    "every_reserved": "_ * [ ] ( ) ~ ` > # + - = | { } . ! \\",
    "angle_amp": "if a < b && b > c then x &= 1; 5 <= 6",
    "html_looking": "<div class=\"x\">hello</div> <b>not bold</b> &amp; &lt; &#65; <br/>",
    "backslashes": "Path C:\\Users\\name\\file.txt and a \\n literal, \\_ escaped underscore.",
    "telegram_entities": "Ping @username about #release and run /start.",
    # --- unicode and odd whitespace ------------------------------------------------------------
    "astral": "🎉 **Done!** 𝔘𝔫𝔦𝔠𝔬𝔡𝔢 𝟙𝟚𝟛 👨‍👩‍👧 *ok* 🇩🇪",
    "astral_in_code": "`😀 x` then **𝔘** then [🔗](https://example.com)",
    "rtl_cjk": "مرحبا **بالعالم** and 你好 *世界*",
    "crlf": "Line one\r\n**bold**\r\n- item\r\n",
    "tabs": "col1\tcol2\n\tindented",
    "edge_whitespace": "\n\n  Leading and trailing  \n\n",
    "long_line": LONG_PROSE,
    # --- more of what models write ------------------------------------------------------------
    "bold_label_url": "**Docs:** https://docs.python.org/3/library/re.html#re.sub",
    "bold_url": "Open **https://example.com/a_b** now, or *https://example.com/c*.",
    "url_in_parens_bold": "**Note:** see the page (https://example.com/path_(x)).",
    "struck_url": "~~https://old.example.com~~ moved to https://new.example.com",
    "bold_list_items": "1. **Install** the package\n2. **Configure** `~/.hermes/config.yaml`\n3. **Run** `hermes`",
    "bold_spans_list": "**Warning: this deletes\n- every file** in the folder",
    "quote_code": "> Run `make` first\n> then [read this](https://example.com/guide).",
    "quote_paragraphs": "> First quoted paragraph.\n>\n> Second quoted paragraph.",
    "quote_spoiler_bold": "**||not hidden||** and ||**hidden bold**||",
    "model_escapes": "Use \\_\\_init\\_\\_ and \\*not bold\\* and 1\\. not a list",
    "code_entities": "HTML entity `&amp;` and `<br>` in code, &copy; outside.",
    "csharp_percent": "C++ and C# are languages; 50% off! Email a@b.co, cost ~$3.",
    "arrows": "Step 1 → Step 2 => Step 3 -> done <- back",
    "heading_emoji": "## 🚀 Launch plan\n\n- [ ] T-1: freeze\n- [x] T-0: ship",
    "long_code": "```python\n" + "\n".join(f"line_{i} = {i} * 2  # value {i}" for i in range(80)) + "\n```",
    "deep_nesting": "- a\n  - b\n    - c\n      - d **bold** `code`\n        1. e",
    "numbers_math": "Area = π·r² ≈ 3.14 × 5² = 78.5 m²; x^2 + y^2 = z^2",
    "dollar_tex_block": "Solve:\n\n$$\\int_0^1 x^2 \\, dx = \\frac{1}{3}$$\n\nso the answer is $\\frac{1}{3}$.",
    "path_backslash_macro": "Open C:\\temp\\new\\to_do.txt and %APPDATA%\\top",
    "inline_html_code": "Use <code>\\alpha</code> or <pre>x</pre> tags.",
    "mixed_star_underscore": "*__init__* and **_private_** and _*odd*_",
    "lone_stars": "Rating: * * * (3 stars). Wildcard *.py and **/*.md globs.",
    "nul_placeholder": "\n> word\n- item\x00PH0\x00",
}

# Cases where `main`'s rendering is a defect its history shows was not meant, and the rewrite keeps
# its own: case id -> the evidence.
INTENDED: dict[str, str] = {
    "nul_placeholder": "GD-02, the confirmed counterexample in notes/bugclasses/gateway-delivery.md: `main`'s "
                       "stash key in the input is replaced by an earlier stash, so the MarkdownV2 holds a bare `>` "
                       "mid-line, Telegram refuses it and the plain fallback shows `word` twice. The rewrite shows "
                       "the quote and the item, the NUL as a space.",
}

MAIN_CODE = r"""
import json, sys
from gateway.platforms.base import utf16_len
from plugins.platforms.telegram.adapter import TelegramAdapter
from plugins.platforms.telegram.telegram_chunking import split_formatted_mdv2
from plugins.platforms.telegram.telegram_markdown import to_markdown_v2
from plugins.platforms.telegram.telegram_split import _strip_mdv2
out = {}
for key, text in json.load(sys.stdin).items():
    chunks = split_formatted_mdv2(to_markdown_v2(text), TelegramAdapter.MAX_MESSAGE_LENGTH,
                                  TelegramAdapter.truncate_message, utf16_len)
    out[key] = [[chunk, _strip_mdv2(chunk)] for chunk in chunks]
print(json.dumps(out))
"""


def run_main(corpus: dict[str, str]) -> dict[str, list[list[str]]]:
    """Each reply's MarkdownV2 chunks as `main` sends them, each with its plain-text fallback."""
    with tempfile.TemporaryDirectory(prefix="hermes-tgfmt-") as home:
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {"BENCH_HOME": home}
        done = subprocess.run([str(launcher()), environment()["__HERMES_TEST_PYTHON"], "-c", MAIN_CODE],
                              input=json.dumps(corpus), capture_output=True, text=True, env=env, timeout=300,
                              check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def shown_by_main(chunk: str, fallback: str) -> Rendered | Rejected:
    shown = render(chunk, "MarkdownV2")
    return render(fallback, None) if isinstance(shown, Rejected) else shown


def shown_by_rewrite(reply: str) -> Rendered | Rejected:
    shown = render(to_html(reply), "HTML")
    return render(to_plain(reply), None) if isinstance(shown, Rejected) else shown


@pytest.fixture(scope="module")
def main_chunks() -> dict[str, list[list[str]]]:
    return run_main(CORPUS)


@requires_main
@pytest.mark.parametrize("case", sorted(CORPUS))
def test_reply_renders_as_main_does(case: str, main_chunks: dict[str, Any]) -> None:
    [(chunk, fallback)] = main_chunks[case]   # every reply fits one message
    main = shown_by_main(chunk, fallback)
    ours = shown_by_rewrite(CORPUS[case])
    assert isinstance(render(to_html(CORPUS[case]), "HTML"), Rendered), "Telegram refuses the rewrite's HTML"
    if case in INTENDED:
        assert ours != main, f"{case} is listed as an intended difference but renders as main does"
        return
    assert ours == main, f"\nmain:    {describe(main)}\nrewrite: {describe(ours)}\nmdv2: {chunk!r}"
