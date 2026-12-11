"""A shell command as a person reads it on a tool line: the commands that do the work, without the
plumbing around them (`cd`, `export`, redirections, `| head`, status echoes).

This is a display reading only, never a parse for safety: a quote closes at the next same quote not
preceded by a backslash, and that is all the quoting it knows.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterator

Strings = Callable[..., str]

_SILENT = frozenset({"cd", "pushd", "popd", "export", "set", "unset", "source", ".", "true", "false", ":"})
_PIPE_TAILS = frozenset({"head", "tail", "wc", "sort", "uniq"})
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
_REDIRECT_TO = re.compile(r"\d*(?:>>?|<)")         # `>`, `2>>`, `<`: the next word is the target
_REDIRECT_FD = re.compile(r"\d*(?:>&|<&)\d+")      # `2>&1`: one word
_STATUS_ECHO = re.compile(r"-{2,}|_exit=|(?:^|\s|=)\$[?{]|PIPESTATUS")


def _marked(text: str) -> Iterator[tuple[int, str, bool]]:
    """Each character with whether it is inside (or is) a quote."""
    quote = ""
    for i, char in enumerate(text):
        if quote:
            yield i, char, True
            if char == quote and (i == 0 or text[i - 1] != "\\"):
                quote = ""
        else:
            if char in "'\"":
                quote = char
            yield i, char, bool(quote)


def _words(segment: str) -> list[str]:
    words, current = [], []
    for _, char, quoted in _marked(segment):
        if char.isspace() and not quoted:
            if current:
                words.append("".join(current))
            current = []
        else:
            current.append(char)
    if current:
        words.append("".join(current))
    return words


def _base(word: str) -> str:
    return word.rsplit("/", 1)[-1]


def _drop_pipe_tail(segment: str) -> str:
    words = _words(segment)
    for i, word in enumerate(words):
        if word == "|" and _base(words[i + 1] if i + 1 < len(words) else "") in _PIPE_TAILS:
            words = words[:i]
            break
    return " ".join(words).strip()


def _segments(command: str) -> list[str]:
    """Split at unquoted `&&`, `||`, `;` and newlines."""
    pieces: list[list[str]] = [[]]
    skip = False
    for i, char, quoted in _marked(command):
        if skip:
            skip = False
        elif not quoted and command.startswith(("&&", "||"), i):
            pieces.append([])
            skip = True
        elif not quoted and char in ";\n":
            pieces.append([])
        else:
            pieces[-1].append(char)
    return [s for s in (_drop_pipe_tail("".join(p).strip()) for p in pieces) if s]


def _without_redirects(segment: str) -> str:
    words, kept, i = _words(segment), [], 0
    while i < len(words):
        if _REDIRECT_TO.fullmatch(words[i]):
            i += 2
            continue
        if not _REDIRECT_FD.fullmatch(words[i]):
            kept.append(words[i])
        i += 1
    return " ".join(kept).strip()


def _head(segment: str) -> str:
    words = _words(segment)
    while words and _ASSIGNMENT.match(words[0]):
        words.pop(0)
    return _base(words[0]) if words else ""


def _status_echo(segment: str) -> bool:
    words = _words(segment)
    return bool(words) and _base(words[0]) == "echo" and bool(_STATUS_ECHO.search(" ".join(words[1:])))


def summarize_shell(command: str, t: Strings) -> str:
    """The working commands of *command* on one line: the first, then `+ N command(s)`."""
    flat = " ".join(command.split())
    if not flat:
        return ""
    segments = _segments(flat)
    if len(segments) <= 1:
        return _without_redirects(segments[0] if segments else flat) or flat
    core = [cleaned for cleaned in map(_without_redirects, segments)
            if cleaned and _head(cleaned) not in _SILENT and not _status_echo(cleaned)]
    if not core:
        return flat
    more = len(core) - 1
    if not more:
        return core[0]
    key = "display.preview.shell_plus_one" if more == 1 else "display.preview.shell_plus_many"
    return t(key, first=core[0], count=more)
