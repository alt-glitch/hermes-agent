"""patch: find-and-replace in one file, answered with the unified diff.

A verbatim `old_string` is replaced by `new_string` byte for byte (TS05: no escape repair on an
exact match). Without one, looser matchers run in order: whole lines compared stripped, without
leading indentation, or with only the first and last stripped; then by similarity (anchored first
and last lines; every line 0.80 similar). A loose match re-indents the replacement onto the file.
A V4A patch body is planned and validated as a batch by `batch`."""

import difflib
import itertools
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from hermes.tools.files import ledger as ledger
from hermes.tools.files.paths import (
    before_write,
    dumps,
    error,
    nt_namespace_error,
    outside_warning,
    read_block_error,
    resolve,
    write_block_error,
    wrote,
)
from hermes.tools.files.review import Review
from hermes.tools.files.routing import route
from hermes.tools.files.write import Refused, binary_refusal, line_ending, with_ending, write_text
from hermes.tools.files.write_lock import editing
from hermes.tools.registry.types import ToolContext

Span = tuple[int, int]
Finder = Callable[[str, str], list[Span]]
SHAPE_ERROR = ("patch takes one of two shapes: path + old_string + new_string (find-and-replace), or patch alone "
               "(a V4A '*** Begin Patch' ... '*** End Patch' body). Send one and leave the other's fields out.")
IDENTICAL = ("No edit was applied because old_string and new_string are identical. Provide the existing text to "
             "replace in old_string and the changed replacement text in new_string.")


_TYPOGRAPHY = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'", "\u2014": "--", "\u2013": "-",
                            "\u2026": "...", "\u00a0": " ", "\u2212": "-",
                            **{ch: " " for ch in "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009"
                               "\u200a\u202f\u205f\u3000"}})
SIMILARITY = frozenset({"block_anchor", "context_aware"})


@dataclass(frozen=True, slots=True)
class _Lines:
    """Content split on `\n`, with the span any run of whole lines covers."""

    text: str
    lines: tuple[str, ...]
    starts: tuple[int, ...]            # each line's offset, then one past the end

    @classmethod
    def of(cls, text: str) -> _Lines:
        lines = tuple(text.split("\n"))
        return cls(text, lines, tuple(itertools.accumulate((len(line) + 1 for line in lines), initial=0)))

    def spans(self, n: int, keep: Callable[[int], bool]) -> list[Span]:
        """The span of every run of *n* lines whose first line index passes *keep*."""
        return [(self.starts[i], min(len(self.text), self.starts[i + n] - 1))
                for i in range(len(self.lines) - n + 1) if keep(i)]


def _same_after(transform: Callable[[list[str]], list[str]]) -> Finder:
    """Runs of lines equal to the pattern's once both go through *transform*."""
    def find(content: str, pattern: str) -> list[Span]:
        text, want = _Lines.of(content), transform(pattern.split("\n"))
        return text.spans(len(want), lambda i: transform(list(text.lines[i:i + len(want)])) == want)
    return find


def _trim_ends(lines: list[str]) -> list[str]:
    """Only the first and last lines stripped: a selection's ragged edges."""
    return [line.strip() if i in (0, len(lines) - 1) else line for i, line in enumerate(lines)]


def _anchored_block(content: str, pattern: str) -> list[Span]:
    """First and last lines equal (stripped, typography folded) and the middle similar enough;
    a lone anchored candidate needs less similarity than one of several."""
    want = pattern.translate(_TYPOGRAPHY).split("\n")
    n = len(want)
    if n < 2:
        return []
    text, folded = _Lines.of(content), content.translate(_TYPOGRAPHY).split("\n")
    anchored = {i for i in range(len(folded) - n + 1)
                if folded[i].strip() == want[0].strip() and folded[i + n - 1].strip() == want[-1].strip()}
    floor, middle = (0.50 if len(anchored) == 1 else 0.70), "\n".join(want[1:-1])
    return text.spans(n, lambda i: i in anchored and (n <= 2 or SequenceMatcher(
        None, "\n".join(folded[i + 1:i + n - 1]), middle).ratio() >= floor))


def _similar_lines(content: str, pattern: str) -> list[Span]:
    """Every non-blank pattern line at least 0.80 similar to its file line, first and last included."""
    want, text = pattern.split("\n"), _Lines.of(content)

    def close(mine: str, theirs: str) -> bool:
        mine, theirs = mine.strip(), theirs.strip()
        return mine == theirs or SequenceMatcher(None, mine, theirs).ratio() >= 0.80

    def keep(i: int) -> bool:
        block = text.lines[i:i + len(want)]
        return (close(want[0], block[0]) and close(want[-1], block[-1])
                and all(not mine.strip() or close(mine, theirs) for mine, theirs in zip(want, block, strict=True)))
    return text.spans(len(want), keep)


def _occurrences(content: str, pattern: str) -> list[Span]:
    return [m.span() for m in re.finditer(re.escape(pattern), content)]


# Tried in order when old_string is not in the file verbatim; the first that finds anything wins.
_FUZZY: tuple[tuple[str, Finder], ...] = (
    ("line_trimmed", _same_after(lambda ls: [line.strip() for line in ls])),
    ("indentation_flexible", _same_after(lambda ls: [line.lstrip() for line in ls])),
    ("trimmed_boundary", _same_after(_trim_ends)), ("block_anchor", _anchored_block),
    ("context_aware", _similar_lines))
_EXACT: tuple[tuple[str, Finder], ...] = (("exact", _occurrences),)


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip(" \t"))]


def _reindent(content: str, span: Span, old: str, new: str) -> str:
    """Swap the model's base indent for the file's, keeping relative nesting."""
    region = content[span[0]:span[1]]
    old_first = next((line for line in old.split("\n") if line.strip()), None)
    file_first = next((line for line in region.split("\n") if line.strip()), None)
    line_start = content.rfind("\n", 0, span[0]) + 1
    if not new or old_first is None or file_first is None or content[line_start:span[0]].strip(" \t\r"):
        return new
    base, want = _indent(old_first), _indent(file_first)
    if base == want:
        return new
    return "\n".join(line if not line.strip() else want + line[len(base):] if _indent(line).startswith(base)
                     else want + line.lstrip(" \t") for line in new.split("\n"))


def _locations(content: str, spans: list[Span]) -> str:
    rows = []
    for start, _ in spans[:5]:
        line_start = content.rfind("\n", 0, start) + 1
        line_end = content.find("\n", line_start)
        snippet = content[line_start:len(content) if line_end == -1 else line_end].strip()
        shown = snippet[:77] + "..." if len(snippet) > 80 else snippet
        rows.append(f"  L{content.count(chr(10), 0, start) + 1}: {shown}")
    if len(spans) > 5:
        rows.append(f"  ... and {len(spans) - 5} more")
    return "\n".join(rows)


def replace(content: str, old: str, new: str, replace_all: bool) -> tuple[str | None, str | None, str | None]:
    """(new content, None, strategy) or (None, error text, None)."""
    if not old:
        return None, ("old_string is empty — nothing to match. Set old_string to the exact existing text the "
                      "replacement should replace (read the file first if unsure). To create a new file or fully "
                      "rewrite one, use write_file instead. Do not re-send this call unchanged."), None
    if not old.strip():
        return None, ("old_string is only whitespace — provide non-blank text to match. Set it to the exact existing "
                      "text the replacement should replace (read the file first if unsure). Do not re-send this call "
                      "unchanged."), None
    if old == new:
        return None, IDENTICAL, None
    for name, find in _EXACT if old in content else _FUZZY:
        spans = find(content, old)
        if not spans:
            continue
        if len(spans) > 1 and not replace_all:
            return None, (f"Found {len(spans)} matches for old_string. Provide more context to make it unique, or use "
                          f"replace_all=True. Matches:\n{_locations(content, spans)}"), None
        if len(spans) > 1 and name in SIMILARITY:
            return None, (f"Found {len(spans)} approximate matches via the '{name}' strategy; replace_all only applies "
                          "to exact matches. Provide the precise text (whitespace included) so an exact/line-trimmed "
                          "match can be made."), None
        for start, end in sorted(spans, reverse=True):
            piece = new if name == "exact" else _reindent(content, (start, end), old, new)
            content = content[:start] + piece + content[end:]
        return content, None, name
    return None, "Could not find a match for old_string in the file", None


def _closest(old: str, content: str) -> str:
    """"Did you mean" snippets around the lines most like old_string's first line."""
    old_lines, lines = old.splitlines(), content.splitlines()
    anchor = next((line.strip() for line in old_lines if line.strip()), "") if old_lines else ""
    if not anchor or not lines:
        return ""
    scored = sorted(((SequenceMatcher(None, anchor, line.strip()).ratio(), i) for i, line in enumerate(lines)
                     if line.strip()), key=lambda x: -x[0])
    top = [s for s in scored if s[0] > 0.3][:3]
    parts, seen = [], set()
    for _, i in top:
        start, end = max(0, i - 2), min(len(lines), i + len(old_lines) + 2)
        if (start, end) not in seen:
            seen.add((start, end))
            parts.append("\n".join(f"{start + j + 1:4d}| {lines[start + j]}" for j in range(end - start)))
    hint = "\n---\n".join(parts)
    best = lines[top[0][1]] if top else ""
    if top and best.strip() == anchor and best != old_lines[0]:
        def show(line: str) -> str:
            return _indent(line).replace("\t", "→").replace(" ", "·") + line.lstrip(" \t")
        hint += (f"\n\nWhitespace difference detected (→ = tab, · = space):\n  file has: {show(best)}\n"
                 f"  you sent: {show(old_lines[0])}\nUse the exact whitespace shown in 'file has'.")
    return hint


def _miss(path: str, content: str, old: str, new: str, err: str) -> dict[str, Any]:
    if new and len(new.strip()) >= 8 and new in content and old not in content:
        return {"success": True, "no_change": True, "note": (
            f"File already contains the target text — the edit appears to be already applied to {path}. "
            "No write performed; do not re-send this patch.")}
    if err.startswith("Could not find") and (hint := _closest(old, content)):
        err += "\n\nDid you mean one of these sections?\n" + hint
    return {"success": False, "error": err}


def _miss_hint(ctx: ToolContext, raw: str, resolved: str, err: str) -> str | None:
    """The third miss on one file stops the variations; earlier ones point at read_file."""
    failures = ctx.state.extra.setdefault("files.patch_failures", {})
    count = failures[resolved] = failures.get(resolved, 0) + 1
    if count >= 3:
        return (f"This is failure #{count} patching {raw!r}. Stop retrying with variations of the same old_string. "
                "Either: (1) re-read the file fresh to verify current content, (2) use a longer / more unique "
                "old_string with surrounding context lines, or (3) re-read the file in full, then use write_file to "
                "replace it if the targeted region is hard to anchor.")
    if "Did you mean one of these sections?" in err:
        return None
    return "old_string not found. Use read_file to verify the current content, or search_files to locate the text."


def is_v4a(args: Mapping[str, object]) -> bool | None:
    """Which edit a `patch` call carries: True for a V4A body, False for a replace, None when the arguments fit
    neither shape, or both and no `mode` of "replace" or "patch" picks one (`main`'s patch_shape)."""
    body = args.get("patch")
    v4a = isinstance(body, str) and bool(body) and not body.isspace()
    single = bool(args.get("path")) or bool(args.get("old_string"))
    if v4a != single:
        return v4a
    mode = args.get("mode")
    return mode == "patch" if v4a and mode in ("patch", "replace") else None


def patch(args: Mapping[str, Any], ctx: ToolContext) -> str:
    v4a = is_v4a(args)
    if v4a is None:
        return error(SHAPE_ERROR)
    body = args.get("patch")
    if (result := route("batch" if v4a else "replace", args, ctx)) is not None:
        return result
    before_write("patch", args.get("path"), ctx)
    if v4a and isinstance(body, str):
        from hermes.tools.files.batch import apply

        return apply(body, ctx)
    raw, old, new = args.get("path"), args.get("old_string"), args.get("new_string")
    if not raw:
        return error("path required")
    if blocked := nt_namespace_error(raw, "Write"):
        return error(blocked)
    path = resolve(raw, ctx)
    review = Review()
    if blocked := (write_block_error(raw, path, ctx, review) or read_block_error(raw, path, ctx)
                   or binary_refusal(path, existing=path.is_file())):
        return error(blocked)
    resolved = str(path)
    if old is None or new is None:
        return error("old_string and new_string required")
    if denied := review.local_refusal(ctx):
        return error(denied)
    try:
        with editing(resolved):
            return dumps(_apply(raw, resolved, old, new, bool(args.get("replace_all", False)), ctx))
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        return error(str(exc))


def _apply(raw: str, resolved: str, old: str, new: str, replace_all: bool, ctx: ToolContext) -> dict[str, Any]:
    warning = ledger.stale_reason(ctx, resolved) or outside_warning(raw, Path(resolved), ctx)
    known = ledger.baseline_sha(ctx, resolved)
    source = ledger.source(Path(resolved))
    if source is None:
        out: dict[str, Any] = {"success": False, "error": f"Failed to read file: {resolved}"}
        if warning:
            out["_warning"] = warning
        return out
    content = source.data.decode("utf-8", "surrogateescape").removeprefix("\ufeff")
    if (changed := replace(content, old, new, replace_all))[1] is not None:
        out = _miss(resolved, content, old, new, changed[1] or "")
    else:
        updated = changed[0] or ""
        if ending := line_ending(content):
            updated = with_ending(updated, ending)
        written = write_text(Path(resolved), updated, ctx, source=source)
        if isinstance(written, Refused):
            out = {"success": False, "error": f"Failed to write changes: {written.error}"}
        else:
            diff = "".join(difflib.unified_diff(content.splitlines(keepends=True), updated.splitlines(keepends=True),
                                                fromfile=f"a/{resolved}", tofile=f"b/{resolved}"))
            note = (f"Non-exact match (strategy: {changed[2]}). The edit span was located approximately, not matched "
                    "to old_string's literal boundaries — review the diff below to confirm the change landed exactly "
                    "where intended (a shifted boundary can duplicate or drop a line just outside the edited region)."
                    ) if changed[2] in SIMILARITY else None
            out = {"success": True, "note": note, "diff": diff, "files_modified": [resolved], "lint": written.lint}
            read_sha = source.version[-1].hex()
            ledger.note_write(ctx, resolved, written.sha256, vouched=known == read_sha)
            out = {k: v for k, v in out.items() if v}
    if warning:
        out["_warning"] = warning
    if out.get("no_change"):
        ledger.note_write(ctx, resolved, None)
    if out.get("success"):
        out["files_modified"] = [resolved]
        out["resolved_path"] = resolved
        ctx.state.extra.get("files.patch_failures", {}).pop(resolved, None)
        wrote(resolved, ctx)
    elif "Could not find" in (err := str(out["error"])) and (hint := _miss_hint(ctx, raw, resolved, err)):
        out["_hint"] = hint
    return out
