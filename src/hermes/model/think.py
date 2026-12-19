"""Reasoning a model writes inline in its reply (`<think>...</think>` and its kin), kept from the person and from the
stored reply: `main`'s agent/think_scrubber.py for a stream, and agent_runtime_helpers.py `strip_think_blocks` /
`extract_reasoning` for a finished reply.

Open models served through OpenAI-compatible endpoints (Ollama, DeepSeek, Qwen, MiniMax, GLM) put their reasoning in
the reply's text instead of a reasoning field, and some spell their tool calls as XML there too. `main` hides both
everywhere a reply is shown or stored (#17924, #89647, #101899, #102303); the tag names are `main`'s one list."""

import re
from typing import Final

TAG_NAMES: Final = ("think", "thinking", "reasoning", "thought", "REASONING_SCRATCHPAD", "思考", "反思", "推理", "推敲",
                    "mm:think")
OPEN_TAGS: Final = tuple(f"<{name.lower()}>" for name in TAG_NAMES)
CLOSE_TAGS: Final = tuple(f"</{name.lower()}>" for name in TAG_NAMES)
_ALL_TAGS: Final = OPEN_TAGS + CLOSE_TAGS
_MAX_TAG: Final = max(len(tag) for tag in _ALL_TAGS)

_TOOL_CALL_NAMES: Final = ("tool_call", "tool_calls", "tool_result", "function_call", "function_calls", "toolcall")
_NS: Final = r"(?:[\w.-]+:)?"   # some models write native tool calls as <ns:function_calls>
_BLOCKS: Final = (
    *(re.compile(rf"<{name}>.*?</{name}>", re.DOTALL | re.IGNORECASE) for name in TAG_NAMES),
    *(re.compile(rf"<{_NS}{name}\b[^>]*>.*?</{_NS}{name}>", re.DOTALL | re.IGNORECASE) for name in _TOOL_CALL_NAMES),
    # a named <function name=...> block, only at a block boundary, so prose that mentions one survives
    re.compile(r"(?:(?<=^)|(?<=[\n\r.!?:]))[ \t]*<function\b[^>]*\bname\s*=[^>]*>(?:(?:(?!</function>).)*)</function>",
               re.DOTALL | re.IGNORECASE),
    # an open tag never closed, at a block boundary: the rest is reasoning
    re.compile(rf"(?:^|\n)[ \t]*<(?:{'|'.join(TAG_NAMES)})\b[^>]*>.*$", re.DOTALL | re.IGNORECASE),
    re.compile(rf"</?(?:{'|'.join(TAG_NAMES)})>\s*", re.IGNORECASE),                       # an orphan tag
    re.compile(rf"</(?:{_NS}(?:{'|'.join(_TOOL_CALL_NAMES)}|function))>\s*", re.IGNORECASE),   # a stray closer
    # an unclosed tool call cannot be run (#101899): its block goes; stray argument tags only on their own line
    # (#102303), so prose around them survives
    re.compile(rf"(?:^|\n)[ \t]*<{_NS}(?:{'|'.join(_TOOL_CALL_NAMES)})\b[^>]*>.*$"
               r"|(?:^|\n)[ \t]*[\w.:-]*</?arg_(?:key|value)\b[^\n]*"
               r"|(?:^|\n)[^\n<]*</arg_(?:key|value)>[ \t\r]*(?=\n|$)", re.DOTALL | re.IGNORECASE),
)
_INLINE: Final = tuple(re.compile(rf"<{name}>(.*?)</{name}>", re.DOTALL | re.IGNORECASE) for name in TAG_NAMES)
_ORPHAN_CLOSE: Final = re.compile("(?:" + "|".join(re.escape(t) for t in CLOSE_TAGS) + r")[ \t\n\r]*", re.IGNORECASE)


def visible(text: str) -> str:
    """*text* without its reasoning blocks and tool-call XML (`main`'s `strip_think_blocks`; not stripped of
    surrounding whitespace: a caller that stores it strips it, as `main` does)."""
    for pattern in _BLOCKS if text else ():
        text = pattern.sub("", text)
    return text


def reply_text(text: str) -> str:
    """A finished reply's text as it is stored and shown (`main`'s `_assistant_content_for_storage`): without its
    reasoning blocks and tool-call XML, and without surrounding whitespace. A reply that is only reasoning keeps its
    text (`main` asks again for such a reply, d2b08406a4; not built: shown as it came rather than as nothing)."""
    shown = visible(text).strip()
    return shown if shown or not text.strip() else text


def inline_reasoning(text: str) -> str | None:
    """The reasoning a reply wrote inline, each block once, in order (`main`'s `extract_reasoning` when the reply
    carries no reasoning field); None when there is none."""
    parts: list[str] = []
    for pattern in _INLINE if text else ():
        for block in pattern.findall(text):
            if (block := block.strip()) and block not in parts:
                parts.append(block)
    return "\n\n".join(parts) if parts else None


class Scrubber:
    """One streamed reply's text with its reasoning blocks held back (`main`'s `StreamingThinkScrubber`): a tag split
    across deltas is held until it resolves; an open tag starts a block only at a block boundary (the stream's
    start, after a newline, or after only whitespace on its line), so prose that mentions `<think>` is shown;
    a closed pair is always hidden. `hidden` is what the last `feed` held back as reasoning."""

    def __init__(self) -> None:
        self._in_block = False
        self._held = ""
        self._ended_line = True   # the last text shown ended a line (or nothing was shown yet)
        self.hidden = ""

    def feed(self, text: str) -> str:
        """The part of one delta to show ("" when it is all reasoning or held back)."""
        self.hidden = ""
        if not text:
            return ""
        buf, self._held = self._held + text, ""
        out: list[str] = []
        hidden: list[str] = []
        while buf:
            if self._in_block:
                close_at, close_len = _first(buf, CLOSE_TAGS)
                if close_at == -1:
                    hidden.append(self._hold(buf, CLOSE_TAGS))
                    break
                hidden.append(buf[:close_at])
                buf = buf[close_at + close_len:]
                self._in_block = False
                continue
            pair = _closed_pair(buf)
            open_at, open_len = self._open_at_boundary(buf, out)
            if pair is not None and (open_at == -1 or pair[0] <= open_at):
                self._show(out, buf[:pair[0]])
                hidden.append(buf[buf.index(">", pair[0]) + 1:buf.rindex("<", pair[0], pair[1])])
                buf = buf[pair[1]:]
                continue
            if open_at != -1:
                self._show(out, buf[:open_at])
                self._in_block = True
                buf = buf[open_at + open_len:]
                continue
            self._show(out, self._hold(buf, _ALL_TAGS))
            break
        self.hidden = "".join(hidden)
        return "".join(out)

    def flush(self) -> str:
        """The stream ended: what was held back that turned out not to be a tag (nothing inside an unterminated
        block: a truncated answer is better than leaked reasoning). Ready for the next stream."""
        tail = "" if self._in_block else self._held
        self._held, self._in_block, self._ended_line = "", False, True
        return _ORPHAN_CLOSE.sub("", tail) if "</" in tail else tail

    def _show(self, out: list[str], text: str) -> None:
        text = _ORPHAN_CLOSE.sub("", text) if "</" in text else text
        if text:
            out.append(text)
            self._ended_line = text.endswith("\n")

    def _hold(self, buf: str, tags: tuple[str, ...]) -> str:
        """Keep a tail of *buf* that may start one of *tags*; the rest."""
        lower = buf.lower()
        held = next((i for i in range(min(len(lower), _MAX_TAG - 1), 0, -1)
                     if any(len(tag) > i and tag.startswith(lower[-i:]) for tag in tags)), 0)
        self._held = buf[-held:] if held else ""
        return buf[:-held] if held else buf

    def _open_at_boundary(self, buf: str, shown: list[str]) -> tuple[int, int]:
        lower = buf.lower()
        hits = []
        for tag in OPEN_TAGS:
            at = lower.find(tag)
            while at != -1 and not self._boundary(buf, at, shown):
                at = lower.find(tag, at + 1)
            if at != -1:
                hits.append((at, len(tag)))
        return min(hits) if hits else (-1, 0)

    def _boundary(self, buf: str, index: int, shown: list[str]) -> bool:
        ended_line = shown[-1].endswith("\n") if shown else self._ended_line
        if index == 0:
            return ended_line
        before = buf[:index]
        newline = before.rfind("\n")
        return (ended_line if newline == -1 else True) and before[newline + 1:].strip() == ""


def _first(buf: str, tags: tuple[str, ...]) -> tuple[int, int]:
    lower = buf.lower()
    hits = [(at, len(tag)) for tag in tags if (at := lower.find(tag)) != -1]
    return min(hits) if hits else (-1, 0)


def _closed_pair(buf: str) -> tuple[int, int] | None:
    lower = buf.lower()
    pairs = []
    for open_tag, close_tag in zip(OPEN_TAGS, CLOSE_TAGS, strict=True):
        at = lower.find(open_tag)
        end = lower.find(close_tag, at + len(open_tag)) if at != -1 else -1
        if end != -1:
            pairs.append((at, end + len(close_tag)))
    return min(pairs) if pairs else None
