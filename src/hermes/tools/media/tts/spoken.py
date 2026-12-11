"""Assistant text as a voice should read it: a deterministic cleanup, never a rewrite.

One cleaner for every speech path (SPK-2). Reasoning blocks are cut by a pattern built from the one
list of reasoning tag names, so a tag a model emits is silent whatever its name or case, closed or
cut off mid-stream. Non-ASCII characters are written as escapes so no look-alike glyph hides here.
"""
from __future__ import annotations

import re
from collections.abc import Callable

# Every tag name a model wraps its reasoning in (matched case-insensitively). The CJK names are
# think, reflect, reason, deliberate; `mm:think` is MiniMax's namespaced form.
THINK_TAG_NAMES: tuple[str, ...] = (
    "think", "thinking", "reasoning", "thought", "REASONING_SCRATCHPAD",
    "\u601d\u8003", "\u53cd\u601d", "\u63a8\u7406", "\u63a8\u6577", "mm:think",
)

_NAMES = "|".join(re.escape(name) for name in sorted(THINK_TAG_NAMES, key=len, reverse=True))
_FLAGS = re.DOTALL | re.IGNORECASE
_THINK_CLOSED = re.compile(rf"<({_NAMES})(?=[\s>/])[^>]*>.*?</\1\s*>", _FLAGS)
_THINK_OPEN = re.compile(rf"<(?:{_NAMES})(?=[\s>/]|\Z).*\Z", _FLAGS)
_THINK_STRAY_CLOSE = re.compile(rf"</(?:{_NAMES})\s*>", _FLAGS)
_VERIFIER = re.compile("^\\s*\u26a0\ufe0f?\\s*File-mutation verifier:.*(?:\\n[ \\t]+\u2022.*)*", re.MULTILINE)

# A heading line is marked, not deleted, so the whitespace pass folds it into the next sentence.
_HEAD = "\x00"
_PAREN_URL = r"\((?:[^()]|\([^)]*\))*\)"
_MARKDOWN: tuple[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]], ...] = (
    (re.compile(r"```[\s\S]*?```"), " "),
    (re.compile(r"!\[([^\]]*)\]" + _PAREN_URL), lambda m: f" {m[1]} " if m[1] else " "),
    (re.compile(r"\[([^\]]+)\]" + _PAREN_URL), r"\1"),
    (re.compile(r"https?://\S+"), ""),
    # A local file link is a click target, not speech; its trailing full stop stays.
    (re.compile(r"MEDIA:\S+?(?=[.,;:!?)\]]*(?:\s|$))"), " "),
    (re.compile(r"`([^`]+)`"), r"\1"),
    (re.compile(r"\*\*(.+?)\*\*", re.DOTALL), r"\1"),
    (re.compile(r"__(.+?)__", re.DOTALL), r"\1"),
    (re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", re.DOTALL), r"\1"),
    (re.compile(r"(?<!_)_(?!_)(.+?)(?<!_)_(?!_)", re.DOTALL), r"\1"),
    (re.compile(r"~~(.+?)~~", re.DOTALL), r"\1"),
    (re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE), lambda m: m[1].rstrip() + _HEAD),
    (re.compile(r"^\s*>\s?", re.MULTILINE), ""),
    (re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+", re.MULTILINE), ""),
    (re.compile(r"^\s*[-*_]{3,}\s*$", re.MULTILINE), ""),
    (re.compile(r"\s*\|\s*"), "; "),          # table cells become pauses, not "vertical bar"
)

_NUMBER = r"([-+\u2212]?\d+(?:\.\d+)?)"
_DEGREES = (("C", "Celsius"), ("F", "Fahrenheit"))
_UNITS = ((r"km\s*/\s*h", "kilometres per hour"), (r"km/h", "kilometres per hour"), (r"mm", "millimetres"),
          (r"cm", "centimetres"), (r"m", "metres"))
_CURRENCIES = ((r"NZ\$", "New Zealand dollars", re.IGNORECASE), (r"A\$", "Australian dollars", re.IGNORECASE),
               (r"US\$", "US dollars", re.IGNORECASE), ("\u20ac", "euros", 0), ("\u00a3", "pounds", 0),
               (r"\$", "dollars", 0))
_EMOJI = re.compile(
    "[\U0001F1E6-\U0001F1FF\U0001F300-\U0001F5FF\U0001F600-\U0001F64F\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F77F\U0001F780-\U0001F7FF\U0001F800-\U0001F8FF\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF\u2600-\u27bf]+")

_EXTENSIONS = ("wav|ogg|mp3|flac|m4a|aac|py|pyc|ts|tsx|js|jsx|mjs|cjs|json|yaml|yml|toml|md|mdx|txt|csv|xlsx|xls|"
               "pdf|png|jpg|jpeg|gif|webp|svg|log|sql|sh|bash|zsh|rs|go|java|rb|php|html|css|lock|tar|gz|zip|db|"
               "sqlite|sqlite3|onnx|pt|bin|env|ini|conf|cfg|xml")
_FILENAME = re.compile(rf"[\w.-]{{0,60}}\.(?:{_EXTENSIONS})\b", re.IGNORECASE)
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_PREFIXED_HASH = re.compile(r"\b(?:sha(?:-?256|-?512|-?1|3)?|blake2[ab]?|md5|crc32?)[:\s]+[0-9a-fA-F]{7,64}",
                            re.IGNORECASE)
_HEX_RUN = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{7,64}(?![0-9a-fA-F])")
_TOKEN = re.compile(r"[A-Za-z0-9_./~@-]+")
_DATE = re.compile(r"\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?")
_CLOSE_COLON = re.compile(r"([^0-9])(?:[:;]\s*)+$")


def strip_reasoning(text: str) -> str:
    """Remove reasoning blocks (closed, cut off, or a stray closing tag) and the verifier footer."""
    for pattern in (_THINK_CLOSED, _THINK_OPEN, _THINK_STRAY_CLOSE, _VERIFIER):
        text = pattern.sub(" ", text)
    return text


def _strip_markdown(text: str) -> str:
    import html

    text = html.unescape(text)
    for pattern, repl in _MARKDOWN:
        text = pattern.sub(repl, text)
    return text


def _say_symbols(text: str) -> str:
    text = re.sub("[\u00a0\u2007\u202f]", " ", text).replace("\u2212", "-").replace("\u2026", "...")
    for unit, word in _DEGREES:   # "11-17\u00b0C": a range first, then single readings, then bare units
        text = re.sub(rf"(?<!\w){_NUMBER}\s*[\u2013\u2014-]\s*{_NUMBER}\s*\u00b0\s*{unit}\b",
                      lambda m, w=word: f"{m[1].replace(chr(0x2212), '-')} to "
                                        f"{m[2].replace(chr(0x2212), '-')} degrees {w}", text, flags=re.IGNORECASE)
    for unit, word in _DEGREES:
        text = re.sub(rf"(?<!\w)([-+]?\d+(?:\.\d+)?)\s*\u00b0\s*{unit}\b", rf"\1 degrees {word}", text,
                      flags=re.IGNORECASE)
    for unit, word in _DEGREES:
        text = re.sub(rf"\u00b0\s*{unit}\b", f"degrees {word}", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<!\w)([-+]?\d+(?:\.\d+)?)\s*\u00b0", r"\1 degrees", text).replace("\u00b0", " degrees")
    for pattern, word in _UNITS:
        text = re.sub(rf"(?<=\d)\s*{pattern}\b", " " + word, text, flags=re.IGNORECASE)
    text = re.sub(r"(?<=\d)\s*/\s*(?=[A-Za-z])", " per ", text)   # "5/month"; "and/or" and "N/A" stay
    for symbol, word, flags in _CURRENCIES:   # the amount ends in a digit so "A$50, ..." keeps its comma
        text = re.sub(symbol + r"\s*([\d,]*\d(?:\.\d+)?)", rf"\1 {word}", text, flags=flags)
    text = re.sub(r"(?<=\d)\s*%", " percent", text)
    text = re.sub("[\u2022\u25e6\u25aa\u25ab]", " ", text.replace("&", " and "))
    for symbol, word in (("\u2192", " to "), ("\u21d2", " to "), ("\u2248", " about "), ("~", " about ")):
        text = text.replace(symbol, word)
    return _EMOJI.sub("", re.sub("[\ufe0e\ufe0f]", "", text))


def _is_machine_token(token: str) -> bool:
    """A filename, path, hash, UUID or dense version id that a voice would spell letter by letter."""
    if "@" in token or _DATE.fullmatch(token):
        return False
    if token.startswith(("~/", "./", "../", "/")):
        return True
    has_digit = any(c.isdigit() for c in token)
    if "/" in token and (_FILENAME.search(token) or has_digit):
        return True
    if _FILENAME.search(token) or _UUID.search(token) or (_HEX_RUN.fullmatch(token) and has_digit):
        return True
    if not has_digit:
        return False
    separators = sum(token.count(c) > 0 for c in "_./")
    hyphens = token.count("-")
    return separators >= 2 or hyphens >= 2 or "/" in token or (hyphens >= 1 and separators >= 1)


def _silence_identifiers(text: str) -> str:
    text = _PREFIXED_HASH.sub(" ", text)
    return _TOKEN.sub(lambda m: " " if _is_machine_token(m[0]) else m[0], text)


def _sentences(text: str) -> str:
    """Lines become sentences; a heading leads into the line after it ("Weather, it will be sunny.")."""
    raw = text.splitlines()
    pauses = sum(1 for line in raw if line.replace(_HEAD, "").strip()) > 1
    out: list[str] = []
    heading: str | None = None
    for line in raw:
        is_heading = line.rstrip().endswith(_HEAD)
        line = line.replace(_HEAD, "").strip()
        if not line:
            if heading is None and out and out[-1] != "":
                out.append("")
            continue
        if is_heading:
            if heading is not None:
                out.append(heading + ".")
            heading = line.rstrip(".:;,")
            continue
        if heading is not None:
            line, heading = f"{heading}, {line}", None
        if pauses and line[-1] in ":;":
            line = line.rstrip(":;").rstrip() + "."   # an open colon would leave the voice hanging
        elif pauses and line[-1] not in ".!?":
            line += "."
        out.append(line)
    if heading is not None:
        out.append(heading + ".")
    text = "\n".join(out)
    for pattern, repl in ((r"\n{3,}", "\n\n"), (r"[ \t]{2,}", " "), (r"\s+([,.;:!?])", r"\1"),
                          (r"(?<![A-Za-z0-9])[,.;:!?](?=[A-Za-z])", r"\g<0> "), (r"\.{4,}", "...")):
        text = re.sub(pattern, repl, text)
    return _CLOSE_COLON.sub(r"\1.", text).strip()


def _one_line(text: str) -> str:
    """Some OpenAI-compatible servers stop at the first newline; every line already ends a sentence."""
    for pattern, repl in ((r"\n{2,}", ". "), (r"(?<=[.!?;:,])\n", " "), (r"\n", ". "), (r"\.\s*\.", "."),
                          (r"[ \t]{2,}", " ")):
        text = re.sub(pattern, repl, text)
    return _CLOSE_COLON.sub(r"\1.", text).strip()


def spoken_text(text: str, max_chars: int | None = None) -> str:
    """The script a voice reads for *text*: reasoning, Markdown, links, code and machine tokens are
    silenced, symbols and units spelled out, lines made sentences on one line; cut at *max_chars*."""
    spoken = str(text or "")
    for step in (strip_reasoning, _strip_markdown, _say_symbols, _silence_identifiers, _sentences, _one_line):
        spoken = step(spoken) if spoken else ""
    if max_chars and max_chars > 0 and len(spoken) > max_chars:
        spoken = spoken[:max_chars].rstrip()
    return spoken
