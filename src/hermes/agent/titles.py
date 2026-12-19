"""Session titles, as `main` names a conversation: an instant title derived from the user's message
(no model, cannot fail), then one side call to the `title_generation` model that replaces it.

Provenance orders them: `derived` < `llm` < `user`. A host stores a title at its authority and
never over a higher one (`hermes.store.catalog.Catalog.auto_title`); the store decides, this
module only words. The prompt, the response format and the guards are `main`'s
(`agent/title_generator.py`), so a model sees the same request and a reply is judged the same way.
"""

import contextlib
import itertools
import json
import re
import unicodedata
from collections.abc import Mapping
from typing import Any, Literal

from hermes.agent.conversation.legacy import user_typed
from hermes.model.think import visible

type Source = Literal["derived", "llm"]

MAX_INPUT_CHARS = 1000
MAX_DERIVED_CHARS = 48
MAX_TOKENS = 512
TIMEOUT = 30.0                         # `auxiliary.title_generation`'s default timeout, seconds
_MAX_WORDS = 12
_MAX_CJK = 20
_MAX_UNPUNCTUATED_CJK = 40
_GOOD = ("Fix login button on mobile", "Postgres connection pool exhaustion", "Friendly greeting")
_VAGUE = "Code changes"
_ECHOES = frozenset(t.lower() for t in _GOOD if t != "Friendly greeting") | {_VAGUE.lower()}
_GREETING = "friendly greeting"

PROMPT = (
    "You name chat sessions. Given the user's opening message, write a title "
    "that lets them find this conversation again in a list.\n\n"
    "Rules:\n"
    "- 3 to 7 words, sentence case (capitalize only the first word and proper nouns).\n"
    "- Name what the user wants DONE, not that they asked a question.\n"
    "- Keep technical terms, filenames, numbers, and error codes exact.\n"
    "- Drop filler words: the, this, my, a, an.\n"
    "- No trailing punctuation, no quotes, no tool names, no 'Title:' prefix.\n"
    "- Never answer the message. Name it.\n"
    "- Always produce something, even for a bare greeting.\n"
    "__LANGUAGE_RULE__\n"
    + "".join(f'Good: {{"title": "{t}"}}\n' for t in _GOOD)
    + f'Too vague: {{"title": "{_VAGUE}"}}\n'
    'Too long: {"title": "Investigate and fix the issue where the login button '
    'does not respond on mobile devices"}\n\n'
    'Reply with JSON only: {"title": "..."}'
)
RESPONSE_FORMAT: Mapping[str, Any] = {
    "type": "json_schema",
    "json_schema": {"name": "session_title", "strict": True, "schema": {
        "type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"],
        "additionalProperties": False}},
}
# Hermes' own machine-written openers: never a title (nor any notice `notices.recognise` knows).
_MACHINE = ("[CONTEXT COMPACTION", "[CONTEXT SUMMARY]:", "[Runtime note:", "[System note:", "[SYSTEM]",
            "[System: The active model for this chat has changed to ")
_WRAPPERS = tuple((f"<{tag}>", f"</{tag}>") for tag in (
    "command-message", "command-name", "command-args", "local-command-caveat", "local-command-stderr",
    "local-command-stdout", "task-notification", "system-reminder", "ide_opened_file", "ide_selection"))
_REFERENCE = re.compile(r"(?<![\w/])@(?:file|folder):(?:`[^`\n]+`|\"[^\"\n]+\"|'[^'\n]+'|\S+)")
_FOOTER = re.compile(r"\n+--- (?:Context Warnings|Attached Context) ---\n.*", re.DOTALL)
_CJK = (("\u3000", "\u303f"), ("\u3040", "\u30ff"), ("\u3400", "\u4dbf"), ("\u4e00", "\u9fff"),
        ("\uac00", "\ud7af"), ("\uff01", "\uff9f"), ("\U00020000", "\U0003134f"))
_SENTENCE = re.compile("[\u3002!?,]|\\.(?:\\s|$)")


def titleable(text: str) -> bool:
    """False for Hermes' own openers and for a message that is only file references."""
    return bool(text.strip()) and not text.lstrip().startswith(_MACHINE) and user_typed(text) \
        and bool(_unwrapped(text).strip()) \
        and bool(_REFERENCE.sub("", _FOOTER.sub("", text)).strip())


def derive(text: str) -> str | None:
    """The instant title: the first meaningful line, cut at a word boundary."""
    if not titleable(text):
        return None
    line = " ".join(_first_line(_unwrapped(text)[:MAX_INPUT_CHARS]).split())
    if len(line) > MAX_DERIVED_CHARS:
        cut = line[:MAX_DERIVED_CHARS]
        space = cut.rfind(" ")
        line = (cut[:space] if space > MAX_DERIVED_CHARS // 2 else cut).rstrip(" ,.;:—-") + "…"
    return line or None


def messages(text: str, language: str = "") -> tuple[dict[str, str], ...]:
    """The side request's messages; *language* pins the title's language ("" follows the user)."""
    rule = f"- Write the title in {language}." if language else \
        "- Write the title in the same language as the user's message."
    return ({"role": "system", "content": PROMPT.replace("__LANGUAGE_RULE__", rule)},
            {"role": "user", "content": _unwrapped(text)[:MAX_INPUT_CHARS]})


def judge(reply: str, reasoning: str = "", *, source: str = "") -> tuple[str, Source] | None:
    """The model's reply as a title and its authority, or None when it is not one (empty, cut
    off, an answer instead of a name, one of the prompt's own examples, or text whose bytes the
    model damaged beyond repair). *source* is the user's message the title was asked for: the
    characters they typed are what a reply's mojibake is restored to. The greeting placeholder
    stays `derived`, so a later turn may still name the session."""
    raw = _extracted(reply) or _json_title(reasoning.strip()) or ""
    title = _cleaned(raw, _unwrapped(source)[:MAX_INPUT_CHARS] if source else "")
    if title is None or _answer_shaped(" ".join(raw.split())) or _bare(title) in _ECHOES:
        return None
    return title, "derived" if _bare(title) in (_GREETING, _GREETING + " in chat") else "llm"


def _unwrapped(text: str) -> str:
    current = text.strip()
    for _ in range(len(_WRAPPERS) * 2):
        lowered, stripped = current.lower(), current
        for opening, closing in _WRAPPERS:
            if lowered.startswith(opening):
                end = lowered.find(closing)
                stripped = current[len(opening):].strip() if end == -1 else \
                    (current[end + len(closing):].strip() or current[len(opening):end].strip())
                break
        if stripped == current:
            return current
        current = stripped
    return current


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def _json_title(raw: str) -> str | None:
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict) and isinstance(parsed.get("title"), str):
        return parsed["title"].strip()
    match = re.search(r'"title"\s*:\s*"((?:[^"\\]|\\.)*)"', raw)
    if match is None:
        return None
    try:
        return json.loads(f'"{match.group(1)}"').strip()
    except ValueError:
        return match.group(1).strip()


def _extracted(content: str) -> str:
    raw = content.strip()
    if fenced := re.match(r"^```(?:json)?\s*(.*?)\s*```$", raw, re.DOTALL):
        raw = fenced.group(1).strip()
    if (title := _json_title(raw)) is not None:
        return title
    if raw.startswith(('{"', '["', "[{")) or (raw.startswith("```") and raw.count("```") % 2 == 1):
        return ""  # structured output cut off by the token cap: no title, never a fragment
    raw = visible(raw).strip()   # `main`'s strip_think_blocks: every reasoning tag, unclosed blocks, tool-call XML
    return _without_prefix(_first_line(raw)).strip("\"'").strip()


def _without_prefix(text: str) -> str:
    return text[6:].strip() if text.lower().startswith("title:") else text


def _cleaned(text: str, source: str = "") -> str | None:
    typed = _typed(source) if source else None
    text = _repair_mojibake(text, typed)
    if typed is not None:
        repaired = _repair_spelled(text, typed)
        if repaired is None:
            return None
        text = repaired
    title = _without_prefix(" ".join(text.split()).strip("\"'").strip()).rstrip(".!,;:")
    if len(title) > 80:
        title = title[:77].rstrip() + "..."
    return title or None


# Code pages a model's UTF-8 bytes have come back through: `à` (C3 A0) read as cp1250 is `Ă` and a no-break
# space, which the whitespace collapse would make permanent (main d9563b9213).
_MOJIBAKE_CODECS = ("cp1252", "cp1250", "latin-1")


def _repair_mojibake(text: str, typed: set[str] | None) -> str:
    """*text* with UTF-8 restored when it is UTF-8 read through a single-byte code page, else unchanged.
    With *typed* (the user's non-ASCII characters) a repair may only produce characters they typed: clean
    Romanian `Ăştia` is also cp1250-read UTF-8 for `útia` (main b503831e58)."""
    for codec in _MOJIBAKE_CODECS:
        try:
            repaired = text.encode(codec).decode("utf-8")
        except UnicodeError:
            continue
        if repaired != text and (typed is None or all(c in typed for c in repaired if ord(c) > 0x7F)):
            return repaired
    return text


def _typed(source: str) -> set[str]:
    """The non-ASCII characters of the title input, in both cases (a title may capitalize them)."""
    return {c for char in source if ord(char) > 0x7F for c in (char, *char.upper(), *char.lower())}


def _byte_spellings() -> dict[str, tuple[int, ...]]:
    """Each glyph a UTF-8 byte >= 0x80 shows as under the code pages models echo: cp1252, cp1250 and
    latin-1, plus Greek cp1253 and Turkish cp1254 (main #149025 mixed cp1252 and cp1253 glyphs)."""
    table: dict[str, list[int]] = {}
    for codec in (*_MOJIBAKE_CODECS, "cp1253", "cp1254"):
        for byte in range(0x80, 0x100):
            with contextlib.suppress(UnicodeDecodeError):
                spelled = table.setdefault(bytes([byte]).decode(codec), [])
                if byte not in spelled:
                    spelled.append(byte)
    return {glyph: tuple(found) for glyph, found in table.items()}


_BYTE_SPELLINGS = _byte_spellings()


def _decode_spelled(glyphs: str) -> str:
    """The one character whose UTF-8 bytes *glyphs* spell, a glyph per byte; "" otherwise."""
    options = [_BYTE_SPELLINGS.get(glyph) for glyph in glyphs]
    if not all(options):
        return ""
    for combo in itertools.product(*(o for o in options if o)):
        with contextlib.suppress(UnicodeDecodeError):
            decoded = bytes(combo).decode("utf-8")
            if len(decoded) == 1:
                return decoded
    return ""


def _repair_spelled(text: str, typed: set[str]) -> str | None:
    """*text* with each character the user typed restored where the model spelled out its UTF-8 bytes among
    intact words (main 485b8eecd2, #149025). Once a repair proves the reply byte-damaged, a leftover letter
    or symbol the user never typed is undecodable residue: None, so the derived title stays."""
    out: list[str] = []
    i, repaired = 0, False
    while i < len(text):
        char = next((c for n in (2, 3, 4) if (c := _decode_spelled(text[i:i + n])) in typed), "")
        if char:
            i += len(char.encode("utf-8"))
            out.append(char)
            repaired = True
        else:
            out.append(text[i])
            i += 1
    if not repaired:
        return text
    fixed = "".join(out)
    if any(c not in typed and ord(c) > 0x7F and unicodedata.category(c)[0] in "LS" for c in fixed):
        return None
    return fixed


def _bare(title: str) -> str:
    return re.sub(r"^[\W_]+|[\W_]+$", "", title.strip(), flags=re.UNICODE).lower()


def _answer_shaped(title: str) -> bool:
    text = unicodedata.normalize("NFKC", title)
    if len(text.split()) > _MAX_WORDS:
        return True
    cjk = sum(1 for ch in unicodedata.normalize("NFC", title) if any(lo <= ch <= hi for lo, hi in _CJK))
    return cjk > _MAX_UNPUNCTUATED_CJK or (cjk > _MAX_CJK and _SENTENCE.search(text) is not None)
