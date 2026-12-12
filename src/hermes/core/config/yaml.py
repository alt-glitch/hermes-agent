"""Read and edit ``config.yaml`` as text.

Reading composes the YAML node graph (ruamel's C parser; the pure parser when C refuses, as on
a raw U+0085) and builds plain values here, so the schema can type them: a mapping key is always
its text, and a number-looking plain scalar in a ``TEXT`` field keeps its spelling (``0012345``).
Everything else has its YAML 1.1 meaning, which hand-written configs rely on (``on``, ``yes``).

Writing never re-emits the file. ``Document.set`` and ``Document.delete`` replace only the span
of the node they change, so comments, quoting, ordering and unknown keys elsewhere keep their
bytes, and a no-op edit leaves the text identical. Every edit is checked by re-reading the result;
when a precise splice cannot express it (aliases, merge keys), the enclosing top-level entry is
rendered again, and as a last resort the whole document.
"""

import math
import re
from collections.abc import Callable
from functools import cache
from typing import Any

from hermes.core.config.schema import Kind, kind

MISSING: Any = object()
_BUILDING = object()
Path = tuple[str, ...]

_MAP = "tag:yaml.org,2002:map"
_INT = "tag:yaml.org,2002:int"
_FLOAT = "tag:yaml.org,2002:float"
_MERGE = "tag:yaml.org,2002:merge"


class YamlError(ValueError):
    """The text is not a YAML mapping this reader accepts (the parser's error is the cause)."""


class NotAMapping(YamlError):
    """The text is YAML, but its top level is not a mapping; ``value`` is what it holds."""

    def __init__(self, tag: str, value: Any) -> None:
        super().__init__(f"top-level YAML must be a mapping, got {tag}")
        self.value = value


def _loader(text: str, pure: bool) -> Any:
    if pure:
        from ruamel.yaml.loader import SafeLoader

        return SafeLoader(text, version=(1, 1))
    c_loader = _c_loader_class()
    return _loader(text, pure=True) if c_loader is None else c_loader(text)


@cache
def _c_loader_class() -> type | None:
    """libyaml's parser, or None where ruamel.yaml.clib is not installed (no wheel for the platform,
    or an install that skipped it): the pure-Python parser reads the same documents, slower."""
    # ruamel's CSafeLoader resolves with YAML 1.2; existing configs mean YAML 1.1 (on, y, 0755).
    from ruamel.yaml.constructor import SafeConstructor
    from ruamel.yaml.resolver import VersionedResolver

    try:
        from ruamel.yaml.cyaml import CParser
    except ImportError:
        return None

    class Loader(CParser, SafeConstructor, VersionedResolver):
        def __init__(self, stream: str) -> None:
            CParser.__init__(self, stream)
            self._parser = self._composer = self
            SafeConstructor.__init__(self, loader=self)
            VersionedResolver.__init__(self, version=(1, 1), loader=self)

    return Loader


def _compose(text: str) -> tuple[Any, Any]:
    from ruamel.yaml import YAMLError as RuamelError

    for pure in (False, True):
        loader = _loader(text, pure)
        try:
            return loader.get_single_node(), loader
        except RuamelError as exc:
            vars(loader).clear()
            if pure:
                raise YamlError(str(exc)) from exc
    raise AssertionError("unreachable")


def _text_kind(path: Path) -> bool:
    return kind(path) is Kind.TEXT


def _construct(node: Any, path: Path, loader: Any, memo: dict[int, object]) -> object:
    from ruamel.yaml.nodes import MappingNode, ScalarNode

    if isinstance(node, ScalarNode):
        # A numeric anchor can be a number here and a model ID at another use.
        if not node.style and node.tag in (_INT, _FLOAT) and _text_kind(path):
            return node.value
        try:
            return loader.construct_object(node, deep=True)
        except (ValueError, OverflowError):
            return node.value  # resolved as a number or date it is not (`._`, `2024-13-45`)

    if id(node) in memo:
        found = memo[id(node)]
        if found is _BUILDING:
            raise YamlError(f"recursive alias at line {node.start_mark.line + 1}")
        return found
    # Reuse completed anchors, but a reference to an ancestor is not a config tree.
    memo[id(node)] = _BUILDING
    if isinstance(node, MappingNode):
        loader.flatten_mapping(node)
        out: dict[str, object] = {}
        for key_node, value_node in node.value:
            key = _key_text(key_node)
            if key in out:
                raise YamlError(f"duplicate key {key!r} at line {key_node.start_mark.line + 1}")
            out[key] = _construct(value_node, (*path, key), loader, memo)
        memo[id(node)] = out
        return out
    items = [_construct(v, (*path, str(i)), loader, memo) for i, v in enumerate(node.value)]
    memo[id(node)] = items
    return items


def _key_text(node: Any) -> str:
    from ruamel.yaml.nodes import ScalarNode

    if isinstance(node, ScalarNode):
        return node.value
    raise YamlError(f"non-scalar mapping key at line {node.start_mark.line + 1}")


def parse(text: str) -> dict[str, Any]:
    """The mapping a config text holds (``{}`` for an empty or comment-only text)."""
    # Wait for the package initializer, including libyaml, before importing any of its submodules.
    from ruamel.yaml import YAMLError as RuamelError

    text = text.removeprefix("\ufeff")
    node, loader = _compose(text)
    try:
        if node is None:
            return {}
        value = _construct(node, (), loader, {})
        if node.tag != _MAP or not isinstance(value, dict):
            raise NotAMapping(node.tag.rsplit(":", 1)[-1], value)
        return value
    except RuamelError as exc:
        raise YamlError(str(exc)) from exc
    finally:
        vars(loader).clear()


def typed(path: Path, value: Any) -> Any:
    """``value`` as reading it back at ``path`` yields it (a number in a TEXT field is text)."""
    if isinstance(value, dict):
        return {str(k): typed((*path, str(k)), v) for k, v in value.items()}
    if isinstance(value, list):
        return [typed((*path, str(i)), v) for i, v in enumerate(value)]
    if isinstance(value, (int, float)) and not isinstance(value, bool) and _text_kind(path):
        return render_scalar(value)
    return value


# --- rendering ---------------------------------------------------------------------------------

_PLAIN_FIRST_BAD = set("-?:,[]{}#&*!|>'\"%@`")
# Characters a plain or single-quoted scalar cannot hold: controls, NEL, the Unicode line and
# paragraph separators (YAML folds them), the BOM, non-characters and surrogates.
_NEEDS_DOUBLE = re.compile(
    "[^\\x20-\\x7e\\xa0-\\u2027\\u202a-\\ud7ff\\ue000-\\ufefe\\uff00-\\ufffd\\U00010000-\\U0010ffff]")


def _resolves_as_plain_str(text: str, flow: bool) -> bool:
    """Whether ``text`` written bare (inside a flow sequence when ``flow``) reads back as that
    same string under YAML 1.1."""
    try:
        node, loader = _compose(f"k: [{text}]\n" if flow else f"k: {text}\n")
    except YamlError:
        return False
    vars(loader).clear()
    if node is None or len(node.value) != 1:
        return False
    value = node.value[0][1]
    if flow:
        if len(value.value) != 1:
            return False
        value = value.value[0]
    return value.tag == "tag:yaml.org,2002:str" and value.value == text


def _double_quoted(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif _NEEDS_DOUBLE.match(ch):
            out.append(f"\\x{code:02x}" if code < 0x100 else
                       f"\\u{code:04x}" if code < 0x10000 else f"\\U{code:08x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _render_str(text: str, flow: bool = False) -> str:
    if (text and text == text.strip() and text[0] not in _PLAIN_FIRST_BAD
            and ": " not in text and " #" not in text and not text.endswith(":")
            and not _NEEDS_DOUBLE.search(text) and _resolves_as_plain_str(text, flow)):
        return text
    if not _NEEDS_DOUBLE.search(text):
        return "'" + text.replace("'", "''") + "'"
    return _double_quoted(text)


def render_scalar(value: Any) -> str:
    """One-line YAML for a scalar such that reading it back yields ``value``."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return ".nan"
        if math.isinf(value):
            return ".inf" if value > 0 else "-.inf"
        text = repr(value)
        if "e" in text:
            mantissa, exp = text.split("e")
            text = f"{mantissa if '.' in mantissa else mantissa + '.0'}e{'' if exp[0] in '+-' else '+'}{exp}"
        return text
    if isinstance(value, str):
        return _render_str(value)
    raise TypeError(f"cannot write {type(value).__name__} to config.yaml")


def _render_flow(value: Any, inside: bool = False) -> str:
    """One-line YAML for any value; ``inside`` a flow collection, `,[]{}` need quotes."""
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_render_str(str(k), True)}: {_render_flow(v, True)}"
                               for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_render_flow(v, True) for v in value) + "]"
    if isinstance(value, str):
        return _render_str(value, inside)
    return render_scalar(value)


def _render_entry(key: str, value: Any, indent: int) -> list[str]:
    """Block lines for ``key: value`` at ``indent`` columns."""
    pad = " " * indent
    head = f"{pad}{_render_str(key)}:"
    if isinstance(value, dict) and value:
        lines = [head]
        for k, v in value.items():
            lines.extend(_render_entry(str(k), v, indent + 2))
        return lines
    if isinstance(value, list) and value:
        return [head, *_render_items(value, indent + 2)]
    return [f"{head} {_render_flow(value)}"]


def _render_items(items: list[Any], indent: int) -> list[str]:
    pad = " " * indent
    lines: list[str] = []
    for item in items:
        if isinstance(item, dict) and item:
            body = []
            for k, v in item.items():
                body.extend(_render_entry(str(k), v, indent + 2))
            lines.append(f"{pad}- {body[0].lstrip()}")
            lines.extend(body[1:])
        elif isinstance(item, list) and item:
            nested = _render_items(item, indent + 2)
            lines.append(f"{pad}- {nested[0].lstrip()}")
            lines.extend(nested[1:])
        else:
            lines.append(f"{pad}- {_render_flow(item)}")
    return lines


def render(data: dict[str, Any]) -> str:
    """A whole document for ``data`` (used when a file is created or cannot be spliced)."""
    lines: list[str] = []
    for k, v in data.items():
        lines.extend(_render_entry(str(k), v, 0))
    return "\n".join(lines) + "\n" if lines else ""


# --- editing -----------------------------------------------------------------------------------


_LONE_LF = re.compile(r"(?<!\r)\n")


def _line_end(text: str, index: int) -> int:
    """Index just past the line break at or after ``index`` (or the end of the text)."""
    nl = text.find("\n", index)
    return len(text) if nl < 0 else nl + 1


def _line_start(text: str, index: int) -> int:
    return text.rfind("\n", 0, index) + 1


class Document:
    """A config file's text plus the plain data it holds. Edits splice the text."""

    def __init__(self, text: str = "") -> None:
        self._bom = "﻿" if text.startswith("﻿") else ""
        self._text = text.removeprefix("﻿")
        lf = self._text.count("\n")
        self._crlf = lf > 0 and self._text.count("\r\n") == lf
        self.data = parse(self._text)

    @property
    def text(self) -> str:
        return self._bom + self._text

    def get(self, path: Path) -> Any:
        return _get(self.data, path)

    def set(self, path: Path, value: Any) -> None:
        """Make ``path`` hold ``value``. Missing parents and scalars on the way become mappings;
        a list on the way is indexed, never replaced or grown (ValueError)."""
        if not path:
            raise ValueError("empty config path")
        current, want = self.get(path), typed(path, value)
        if current is not MISSING and same(current, want):
            return
        if isinstance(current, dict) and isinstance(value, dict) and current:
            # Edit a mapping key by key, so the comments inside it survive.
            for key in [k for k in current if k not in value]:
                self.delete((*path, key))
            for key, child in value.items():
                self.set((*path, str(key)), child)
            return
        if (isinstance(current, list) and isinstance(value, list) and value
                and self._block_items(path) is not None):
            # Item by item, so the comments on the items that stay survive.
            for i in range(len(current) - 1, len(value) - 1, -1):
                self._edit_items(path, current[:i], lambda i=i: self._splice_drop_item(path, i))
                current = current[:i]
            for i, item in enumerate(value[:len(current)]):
                self.set((*path, str(i)), item)
            for item in value[len(current):]:
                items = self.get(path)
                grown = [*items, typed((*path, str(len(items))), item)]
                self._edit_items(path, grown, lambda item=item: self._splice_add_item(path, item))
            return
        expected = _with(self.data, path, want)
        self._apply(lambda: self._splice_set(path, value, expected), expected, path)

    def delete(self, path: Path) -> bool:
        """Remove ``path``; False when it was not there. An emptied mapping stays, as ``{}``."""
        if not path or self.get(path) is MISSING:
            return False
        expected = _without(self.data, path)
        self._apply(lambda: self._splice_delete(path), expected, path)
        return True

    def replace(self, data: dict[str, Any]) -> None:
        """Make the document hold exactly ``data``, editing only what differs."""
        for key in [k for k in self.data if k not in data]:
            self.delete((key,))
        for key, value in data.items():
            self.set((str(key),), value)

    def append_comments(self, block: str) -> None:
        """Append comment-only text (the example sections a new file starts with)."""
        if parse(block):
            raise ValueError("only comments can be appended")
        self._text += ("" if not self._text or self._text.endswith("\n") else "\n") + block

    def _edit_items(self, path: Path, items: list[Any], splice: Callable[[], str | None]) -> None:
        """Make the list at ``path`` hold ``items`` by ``splice``, else by re-rendering."""
        self._apply(splice, _with(self.data, path, items), path)

    def _block_items(self, path: Path) -> tuple[Any, int] | None:
        """The block sequence at ``path`` and the column of its dashes, when it has items."""
        from ruamel.yaml.nodes import SequenceNode

        chain, found = self._find(self._nodes(), path)
        seq = chain[-1][1]
        if found != len(path) or not isinstance(seq, SequenceNode) or seq.flow_style or not seq.value:
            return None
        first = seq.value[0].start_mark.index
        line = _line_start(self._text, first)
        dash = self._text.find("-", line, first)
        if dash < 0 or self._text[line:dash].strip():
            return None
        return seq, dash - line

    def _splice_add_item(self, path: Path, item: Any) -> str | None:
        found = self._block_items(path)
        if found is None:
            return None
        seq, col = found
        text, at = self._text, self._content_end(seq)
        prefix = "" if at == 0 or text[at - 1] == "\n" else "\n"
        return text[:at] + prefix + "".join(f"{line}\n" for line in _render_items([item], col)) + text[at:]

    def _splice_drop_item(self, path: Path, index: int) -> str | None:
        found = self._block_items(path)
        if found is None or len(found[0].value) < 2:
            return None  # the last item: the entry is rendered afresh as ``[]``
        seq, col = found
        node, text = seq.value[index], self._text
        start = _line_start(text, node.start_mark.index)
        if text[start:node.start_mark.index].strip() != "-":
            return None  # the item shares its line with an enclosing dash
        return text[:start] + text[self._region_end(node, col):]

    def _apply(self, splice: Callable[[], str | None], expected: dict[str, Any], path: Path) -> None:
        """Take the first candidate text that reads back as ``expected``: the splice, then the
        top-level entry rendered afresh, then the whole document."""
        for attempt in (splice, lambda: self._rerender_entry(path[0], expected),
                        lambda: render(expected)):
            text = attempt()
            if text is None:
                continue
            if self._crlf:
                text = _LONE_LF.sub("\r\n", text)
            try:
                data = parse(text)
            except YamlError:
                continue
            if same(data, expected):
                self._text, self.data = text, data
                return
        raise AssertionError(f"config edit at {'.'.join(path)} could not be written")

    def _nodes(self) -> Any:
        node, loader = _compose(self._text)
        vars(loader).clear()
        return node

    def _find(self, root: Any, path: Path) -> tuple[list[tuple[Any, Any]], int]:
        """The (key node, value node) chain along ``path``; the int is how many steps exist."""
        from ruamel.yaml.nodes import MappingNode, SequenceNode

        chain: list[tuple[Any, Any]] = [(None, root)]
        node = root
        for depth, key in enumerate(path):
            nxt = None
            if isinstance(node, MappingNode):
                nxt = next(((k, v) for k, v in node.value
                            if getattr(k, "value", None) == key and k.tag != _MERGE), None)
            elif isinstance(node, SequenceNode) and key.isdigit() and int(key) < len(node.value):
                nxt = (None, node.value[int(key)])
            if nxt is None:
                return chain, depth
            chain.append(nxt)
            node = nxt[1]
        return chain, len(path)

    def _content_end(self, node: Any) -> int:
        """Index just past the last line that holds ``node``'s own content."""
        from ruamel.yaml.nodes import MappingNode, SequenceNode

        if isinstance(node, (MappingNode, SequenceNode)) and not node.flow_style and node.value:
            last = node.value[-1]
            return self._content_end(last[1] if isinstance(last, tuple) else last)
        end = node.end_mark.index
        if end > 0 and self._text[end - 1] == "\n":
            return end
        return _line_end(self._text, end)

    def _region_end(self, node: Any, column: int) -> int:
        """End of ``node``'s content plus the comment lines after it indented deeper than its key
        (they are inside its block); blank lines after the last of them stay."""
        text = self._text
        end = pos = self._content_end(node)
        while pos < len(text):
            nxt = _line_end(text, pos)
            line = text[pos:nxt]
            stripped = line.strip()
            if stripped.startswith("#") and len(line) - len(line.lstrip(" \t")) > column:
                end = pos = nxt
            elif not stripped:
                pos = nxt
            else:
                break
        return end

    def _splice_set(self, path: Path, value: Any, expected: dict[str, Any]) -> str | None:
        from ruamel.yaml.nodes import MappingNode

        text = self._text
        root = self._nodes()
        if isinstance(root, MappingNode) and root.flow_style and not root.value:
            # An empty document written ``{}``: the first entry takes its place.
            start, end = root.start_mark.index, root.end_mark.index
            line, stop = _line_start(text, start), _line_end(text, end)
            whole_line = not (text[line:start] + text[end:stop]).strip()
            text = text[:line] + text[stop:] if whole_line else text[:start] + text[end:]
            root = None
        if root is None:
            sep = "" if not text or text.endswith("\n") else "\n"
            return text + sep + "".join(f"{line}\n" for line in _nest_entry(path, value, 0))
        chain, found = self._find(root, path)
        if found == len(path):
            return self._replace_value(chain[-1], value)
        parent_key, parent = chain[-1]
        if isinstance(parent, MappingNode) and not parent.flow_style and parent.value:
            col = parent.value[0][0].start_mark.column
            at = self._content_end(parent)
            lines = _nest_entry(path[found:], value, col)
            prefix = "" if at == 0 or text[at - 1] == "\n" else "\n"
            return text[:at] + prefix + "".join(f"{line}\n" for line in lines) + text[at:]
        if parent_key is None:
            return None
        # A scalar, null, `{}` or flow mapping gains a child: write its new value whole.
        return self._replace_value(chain[-1], _get(expected, path[:found]))

    def _replace_value(self, entry: tuple[Any, Any], value: Any) -> str | None:
        from ruamel.yaml.nodes import ScalarNode

        text = self._text
        key_node, node = entry
        start, end = node.start_mark.index, node.end_mark.index
        if isinstance(node, ScalarNode) and not isinstance(value, (dict, list)) and not node.anchor:
            tail = "\n" if node.style in ("|", ">") else ""
            return text[:start] + render_scalar(value) + tail + text[end:]
        if key_node is None:
            return None  # a list item changing shape: its entry is rendered afresh
        col = key_node.start_mark.column
        if getattr(node, "flow_style", False) and isinstance(value, (dict, list)):
            block = [f"{' ' * col}{_render_str(key_node.value)}: {_render_flow(value)}"]
        else:
            block = _render_entry(key_node.value, value, col)
        key_line_end = _line_end(text, key_node.start_mark.index)
        if node.start_mark.line == key_node.start_mark.line and "\n" not in text[start:end]:
            kept, stop = text[end:key_line_end], key_line_end  # a comment after the value
        elif node.start_mark.line > key_node.start_mark.line:
            colon = text.find(":", key_node.end_mark.index, key_line_end)
            kept, stop = text[colon + 1:key_line_end], self._region_end(node, col)  # its comment
        else:
            kept, stop = "", self._region_end(node, col)
        kept = kept.rstrip("\r\n") if kept.strip() else ""
        head = block[0].lstrip() + kept + "\n"
        return text[:key_node.start_mark.index] + head + "".join(f"{x}\n" for x in block[1:]) + text[stop:]

    def _splice_delete(self, path: Path) -> str | None:
        from ruamel.yaml.nodes import MappingNode

        text = self._text
        chain, found = self._find(self._nodes(), path)
        if found != len(path):
            return None
        owner, parent = chain[-2]
        key_node, node = chain[-1]
        if key_node is None or not isinstance(parent, MappingNode):
            return None
        if parent.flow_style:
            return self._splice_delete_flow(parent, key_node)
        start = _line_start(text, key_node.start_mark.index)
        if text[start:key_node.start_mark.index].strip():
            return None  # the key shares its line with a list dash
        end = self._region_end(node, key_node.start_mark.column)
        if len(parent.value) > 1:
            return text[:start] + text[end:]
        if owner is None:  # the last key: the file stays a mapping, written ``{}``
            rest = text[:start] + text[end:]
            return rest + ("" if not rest or rest.endswith("\n") else "\n") + "{}\n"
        # The section is now empty: it stays a mapping, written ``section: {}``.
        colon = text.find(":", owner.end_mark.index, start)
        if colon < 0:
            return None
        return text[:colon + 1] + " {}" + text[colon + 1:start] + text[end:]

    def _splice_delete_flow(self, parent: Any, key_node: Any) -> str | None:
        """Drop one pair from a flow mapping (``{a: 1, b: 2}``) with its comma; the mapping stays a
        flow mapping, and an emptied one is written ``{}``."""
        text, pairs = self._text, parent.value
        index = next((i for i, (k, _) in enumerate(pairs) if k is key_node), None)
        if index is None:
            return None
        if len(pairs) == 1:
            return text[:parent.start_mark.index] + "{}" + text[parent.end_mark.index:]
        if index + 1 < len(pairs):
            return text[:key_node.start_mark.index] + text[pairs[index + 1][0].start_mark.index:]
        return text[:pairs[index - 1][1].end_mark.index] + text[pairs[index][1].end_mark.index:]

    def _rerender_entry(self, top: str, expected: dict[str, Any]) -> str | None:
        """Write one top-level entry afresh; the text around it keeps its bytes."""
        root = self._nodes()
        text = self._text
        if root is None or getattr(root, "flow_style", False):
            return None
        starts = [_line_start(text, k.start_mark.index) for k, _ in root.value]
        idx = next((i for i, (k, _) in enumerate(root.value) if k.value == top), None)
        body = _render_entry(top, expected[top], 0) if top in expected else []
        block = "".join(f"{line}\n" for line in body)
        if idx is None:
            return text + ("" if not text or text.endswith("\n") else "\n") + block
        end = starts[idx + 1] if idx + 1 < len(starts) else len(text)
        # Comment and blank lines just above the next key belong to that key.
        while end > starts[idx]:
            prev = _line_start(text, end - 1)
            line = text[prev:end].strip()
            if line and not line.startswith("#"):
                break
            end = prev
        end = _line_end(text, end - 1) if end > starts[idx] else end
        return text[:starts[idx]] + block + text[end:]


def _get(data: Any, path: Path) -> Any:
    node = data
    for key in path:
        if isinstance(node, dict) and key in node:
            node = node[key]
        elif isinstance(node, list) and key.isdigit() and int(key) < len(node):
            node = node[int(key)]
        else:
            return MISSING
    return node


def _with_path(path: Path, value: Any) -> Any:
    for key in reversed(path):
        value = {key: value}
    return value


def _nest_entry(path: Path, value: Any, indent: int) -> list[str]:
    return _render_entry(path[0], _with_path(path[1:], value), indent)


def _with(data: dict[str, Any], path: Path, value: Any) -> dict[str, Any]:
    """A copy of ``data`` with ``path`` set; missing parents and scalars on the way become
    mappings. A list on the way is indexed and never replaced or grown (#17876)."""
    def go(node: Any, i: int) -> Any:
        if i == len(path):
            return value
        key = path[i]
        if isinstance(node, list):
            if not (key.isdigit() and int(key) < len(node)):
                raise ValueError(f"{'.'.join(path[:i]) or 'config'} is a list of {len(node)}; "
                                 f"{key!r} is not one of its positions")
            items = list(node)
            items[int(key)] = go(items[int(key)], i + 1)
            return items
        out = dict(node) if isinstance(node, dict) else {}
        out[key] = go(out.get(key, MISSING), i + 1)
        return out

    return go(data, 0)


def same(a: Any, b: Any) -> bool:
    """Equal as config values: ``1``, ``1.0`` and ``True`` differ, and NaN equals NaN."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    if type(a) is not type(b):
        return False
    return a == b or (isinstance(a, float) and math.isnan(a) and math.isnan(b))


def _without(data: dict[str, Any], path: Path) -> dict[str, Any]:
    def go(node: Any, i: int) -> Any:
        key = path[i]
        if isinstance(node, list):
            items = list(node)
            if i == len(path) - 1:
                del items[int(key)]
            else:
                items[int(key)] = go(items[int(key)], i + 1)
            return items
        out = dict(node)
        if i == len(path) - 1:
            del out[key]
        else:
            out[key] = go(out[key], i + 1)
        return out

    return go(data, 0)
