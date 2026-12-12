"""config.yaml text edits: CFG-NOOP-SAVE and CFG-SCALAR-COERCION.

A write changes only what it was asked to change: a no-op edit leaves the bytes identical, every
edit reads back as intended, and top-level entries it did not touch keep their exact text and
comments, whatever style the file was written in. Every scalar reads back as written, and opaque
text (keys, URLs, model ids) stays text even when it looks like a number.
"""

import copy
import math
import re
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.config.layers import rebase
from hermes.core.config.schema import Kind, kind, parse_value
from hermes.core.config.yaml import Document, parse, render, render_scalar, typed

EXAMPLE = (Path(__file__).parents[2] / "cli-config.yaml.example").read_text(encoding="utf-8")

SPECIAL_TEXT = [
    "", " ", "  x", "x ", "0012345", "1e3", "0x1F", "0o17", "1_000", "3.10", "-0", "+1", ".5",
    "on", "off", "yes", "no", "y", "n", "true", "False", "null", "~", "Null", "NULL", "-", "?",
    ":", "a: b", "a:b", "#x", "x #y", "x#y", "[x", "{x", "*x", "&x", "!x", "|", ">", "%x", "@x",
    "`x", "'q'", '"q"', "\\", "C:\\path\\", "\x85", "\u2028", "\u2029", "\ufeff", "\t", "a\nb",
    "é", "日本", "😀", "2024-01-01", "2024-13-45", "1:30", ".inf", ".nan", "._", "<<", "=",
    "---", "...", "${OPENAI_API_KEY}", "sk-0012345",
]
scalar_text = st.one_of(st.sampled_from(SPECIAL_TEXT),
                        st.text(st.characters(exclude_categories=("Cs",)), max_size=12))
scalars = st.one_of(st.none(), st.booleans(), st.integers(-10**12, 10**12),
                    st.floats(allow_nan=False), scalar_text)
keys = st.one_of(
    st.sampled_from(["model", "agent", "display", "x", "on", "y", "1", "a.b", "k k", "<<", "api_key"]),
    st.text(st.characters(exclude_categories=("Cs", "Cc")), min_size=1, max_size=8))
values = st.recursive(scalars, lambda inner: st.one_of(
    st.lists(inner, max_size=3), st.dictionaries(keys, inner, max_size=3)), max_leaves=12)
docs = st.dictionaries(keys, values, max_size=5)


def same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, dict) and isinstance(b, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    return a == b and type(a) is type(b)


# --- hand-written files ----------------------------------------------------------------------


def quoted(text: str) -> str:
    """Double-quoted, escaping only what must be escaped, as JSON-minded writers do."""
    return '"' + "".join(f"\\{c}" if c in '"\\' else c if c.isprintable() else f"\\U{ord(c):08x}"
                         for c in text) + '"'



def flow(value) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(f"{quoted(k)}: {flow(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(flow(v) for v in value) + "]"
    if isinstance(value, str):
        return quoted(value)
    return render_scalar(value)


def scalar(value, draw) -> str:
    if isinstance(value, str) and draw(st.booleans()):
        return quoted(value)
    return render_scalar(value)


def body(value, draw, indent: int) -> list[str] | str:
    """The block lines of a value under a key at ``indent``, or its one-line inline text."""
    if isinstance(value, dict) and value and draw(st.integers(0, 4)):
        step = draw(st.sampled_from([2, 4]))
        return [line for k, v in value.items() for line in entry(k, v, draw, indent + step)]
    if isinstance(value, list) and value and draw(st.integers(0, 4)):
        dash = " " * (indent + draw(st.sampled_from([0, 2])))  # `key:\n- a` and `key:\n  - a`
        return [f"{dash}- {flow(v) if isinstance(v, (dict, list)) else scalar(v, draw)}" for v in value]
    return flow(value) if isinstance(value, (dict, list)) else scalar(value, draw)


def entry(key: str, value, draw, indent: int) -> list[str]:
    name = quoted(key) if draw(st.booleans()) else render_scalar(key)
    head = f"{' ' * indent}{name}:"
    lines = body(value, draw, indent)
    if isinstance(lines, str):
        return [f"{head}{' ' * draw(st.integers(1, 3))}{lines}"]
    return [head, *lines]


def hand_written(data: dict, draw) -> str:
    """``data`` as a person might have written it, with comments, blank lines and CRLF."""
    out = []
    for key, value in data.items():
        lines = entry(key, value, draw, 0)
        if draw(st.booleans()):
            out.append(f"# about {key!r}")
        if draw(st.booleans()):
            lines[0] += f"  # note {len(out)}"
        out.extend(lines)
        if draw(st.booleans()):
            out.append("")
    if draw(st.booleans()):
        out.append("# trailing comment")
    newline = draw(st.sampled_from(["\n", "\n", "\r\n"]))
    return "".join(line + newline for line in out)


def lines_of(text: str) -> list[str]:
    return re.findall(r"[^\n]*\n|[^\n]+$", text)


def entry_texts(text: str) -> dict:
    """Top-level key -> its key line and the indented lines under it (blank lines and
    unindented comments, which separate entries, aside)."""
    out, current = {}, None
    for line in lines_of(text):
        if not line.strip() or line.startswith("#") or line.strip() == "{}":  # an emptied file
            continue
        if line[:1] not in (" ", "\t", "-"):
            current = next(iter(parse(line)))
            out[current] = line
        elif current is not None:
            out[current] += line
    return out


# --- properties ------------------------------------------------------------------------------


@given(st.data())
@settings(max_examples=300, deadline=None)
def test_no_op_edit_keeps_every_byte(data):
    value = data.draw(docs)
    text = hand_written(value, data.draw)
    doc = Document(text)
    assert same(doc.data, typed((), value))
    for key, current in list(doc.data.items()):
        doc.set((key,), current)
    assert doc.text == text


@given(scalars)
@example("\x85")  # the old writer turned NEL into a space on a no-op save
@example("D:\\Central\\" + "x" * 90)  # the old emitter folded long lines after a backslash
@example("2024-13-45")  # resolves as a date that does not exist
@example("0}")  # plain in block context, but `}` closes a flow mapping
@example("0?")  # and `?` ends a plain scalar inside one
@settings(max_examples=500, deadline=None)
def test_every_scalar_reads_back_as_written(value):
    assert same(parse(f"k: {render_scalar(value)}\n")["k"], value)
    nested = {"k": [value, {"v": value}, [value], {}]}
    assert same(parse(render(nested)), nested)
    doc = Document("k: [x, {v: y}]\n")
    doc.set(("k",), [value, {"v": value}])
    assert same(doc.data, {"k": [value, {"v": value}]})
    assert doc.text.startswith("k: [")  # a flow collection stays one


def merged(old, new):
    """Setting a mapping over a non-empty mapping edits it in place: kept keys keep their place."""
    if not (isinstance(old, dict) and old and isinstance(new, dict)):
        return new
    out = {k: merged(old[k], new[k]) for k in old if k in new}
    out.update((k, v) for k, v in new.items() if k not in out)
    return out


def model_set(data: dict, path: list, value) -> None:
    """Reference semantics: parents become mappings; lists are indexed, never replaced."""
    node = data
    for i, key in enumerate(path):
        last = i == len(path) - 1
        if isinstance(node, list):
            if not (key.isdigit() and int(key) < len(node)):
                raise ValueError(key)
            if last:
                node[int(key)] = merged(node[int(key)], value)
                return
            if not isinstance(node[int(key)], (dict, list)):
                node[int(key)] = {}
            node = node[int(key)]
        elif last:
            node[key] = merged(node.get(key), value)
        else:
            if not isinstance(node.get(key), (dict, list)):
                node[key] = {}
            node = node[key]


def model_delete(data: dict, path: list) -> bool:
    node = data
    for key in path[:-1]:
        if isinstance(node, list) and key.isdigit() and int(key) < len(node):
            node = node[int(key)]
        elif isinstance(node, dict) and key in node:
            node = node[key]
        else:
            return False
    if isinstance(node, list) and path[-1].isdigit() and int(path[-1]) < len(node):
        del node[int(path[-1])]
        return True
    if isinstance(node, dict) and path[-1] in node:
        del node[path[-1]]
        return True
    return False


def a_path(data, draw) -> list:
    """A path into ``data`` that exists for a while, then may leave it."""
    path, node = [], data
    while draw(st.booleans()) or not path:
        if isinstance(node, dict) and node and draw(st.integers(0, 3)):
            key = draw(st.sampled_from(list(node)))
        elif isinstance(node, list) and node and draw(st.integers(0, 3)):
            key = str(draw(st.integers(0, len(node) - 1)))
        else:
            key = draw(keys)
        path.append(key)
        node = node.get(key) if isinstance(node, dict) else (
            node[int(key)] if isinstance(node, list) and key.isdigit() and int(key) < len(node) else None)
    return path


@given(st.data())
@settings(max_examples=300, deadline=None)
def test_edits_read_back_and_leave_other_entries_alone(data):
    source = data.draw(st.one_of(docs, st.none()))
    text = EXAMPLE if source is None else hand_written(source, data.draw)
    doc = Document(text)
    model = parse(text)
    touched = set()
    for _ in range(data.draw(st.integers(1, 4))):
        path = a_path(model, data.draw)
        if data.draw(st.booleans()):
            value = data.draw(values)
            try:
                model_set(model, path, typed(tuple(path), value))
            except ValueError:
                with pytest.raises(ValueError):
                    doc.set(tuple(path), value)
                continue
            doc.set(tuple(path), value)
            touched.add(path[0])
        elif model_delete(model, path):
            assert doc.delete(tuple(path))
            touched.add(path[0])
        else:
            assert not doc.delete(tuple(path))
    assert same(doc.data, model)
    assert same(parse(doc.text), model)
    before, after = entry_texts(text), entry_texts(doc.text)
    for key, lines in before.items():
        if key not in touched:
            assert after.get(key) == lines
    kept = lines_of(doc.text)
    for comment in (line for line in lines_of(text) if line.startswith("# about")):
        if not any(comment.startswith(f"# about {k!r}") for k in touched):
            assert comment in kept


TEXT_PATHS = [("model", "api_key"), ("model", "base_url"), ("model", "default"),
              ("auxiliary", "vision", "api_key"), ("providers", "my.prov", "base_url"),
              ("x_custom", "token")]
number_like = st.one_of(
    st.sampled_from(["0012345", "0755", "3.10", "1e3", "0x1F", "1_000", "-0", ".5", "1:30"]),
    st.from_regex(r"-?[0-9]{1,8}(\.[0-9]{0,4})?", fullmatch=True))


@given(st.sampled_from(TEXT_PATHS), scalar_text)
@example(("model", "api_key"), "0012345")
@example(("model", "base_url"), "0755")
@example(("model", "default"), "3.10")
@example(("model", "api_key"), "._")  # YAML 1.1 resolves it as a float it cannot construct
@settings(max_examples=300, deadline=None)
def test_opaque_text_is_stored_as_typed(path, text):
    assert kind(path) is Kind.TEXT
    assert parse_value(path, text) == text
    doc = Document("")
    doc.set(path, text)
    assert Document(doc.text).get(path) == text


@given(st.sampled_from(TEXT_PATHS), number_like)
@example(("model", "api_key"), "0012345")
@example(("model", "default"), "3.10")
@settings(max_examples=200, deadline=None)
def test_hand_written_number_in_text_field_keeps_its_spelling(path, text):
    nested = "".join(f"{'  ' * i}{render_scalar(k)}:\n" for i, k in enumerate(path[:-1]))
    doc = Document(f"{nested}{'  ' * (len(path) - 1)}{path[-1]}: {text}\n")
    assert doc.get(path) == text


def leaf_paths(tree, base=()):
    for key, value in tree.items():
        if isinstance(value, dict) and value:
            yield from leaf_paths(value, (*base, key))
        else:
            yield (*base, key)


@st.composite
def edits_of(draw, tree):
    """Leaf-level edits a writer makes to what it read: new scalar values, new keys, deletions."""
    paths = list(leaf_paths(tree))
    sets = draw(st.lists(st.tuples(st.one_of(st.sampled_from(paths), st.tuples(keys)) if paths
                                   else st.tuples(keys), scalars), max_size=3))
    deletes = draw(st.lists(st.sampled_from(paths), max_size=2)) if paths else []
    return sets, deletes


def applied(tree, sets, deletes):
    out = copy.deepcopy(tree)
    for path in deletes:
        model_delete(out, list(path))
    for path, value in sets:
        model_set(out, list(path), typed(tuple(path), value))
    return out


def removed(base, mine, path=()):
    """The topmost paths of ``base`` that ``mine`` no longer has: a section the writer dropped is
    one removal, not one per leaf inside it."""
    for key, value in base.items():
        here = at(mine, (*path, key))
        if here is MISSING_:
            yield (*path, key)
        elif isinstance(value, dict) and isinstance(here, dict):
            yield from removed(value, mine, (*path, key))


def check_save(base, theirs_edit, mine_edit, text_of) -> None:
    theirs, mine = applied(base, *theirs_edit), applied(base, *mine_edit)
    doc = Document(text_of(theirs))
    doc.replace(rebase(base, mine, doc.data))
    # What A changed is what differs between what it read and what it saves.
    paths = dict.fromkeys([*leaf_paths(base), *leaf_paths(mine)])
    changed = [p for p in paths if not same(at(base, p), at(mine, p))]
    # A section A only emptied by deleting inside it is no value A set: where B replaced the section,
    # B's value stands (`rebase`: only the leaves this writer changed inside it come back).
    emptied = [p for p in changed if at(mine, p) == {} and isinstance(at(base, p), dict)]
    expected = applied(theirs, [(p, at(mine, p)) for p in leaf_paths(mine) if p in changed and p not in emptied],
                       list(removed(base, mine)))
    assert same(doc.data, expected)


@given(st.data())
@settings(max_examples=300, deadline=None)
def test_a_save_applies_only_its_own_changes(data):
    """CFG-LOST-UPDATE at the save_config level: writer A read `base`, writer B has since saved
    its own edits; A's save lands on B's file and both writers' edits survive (A's win where
    both touched the same key)."""
    base = typed((), data.draw(docs))
    theirs_edit, mine_edit = data.draw(edits_of(base)), data.draw(edits_of(base))
    check_save(base, theirs_edit, mine_edit, lambda tree: hand_written(tree, data.draw))


def test_a_section_the_writer_dropped_stays_dropped():
    """The audit's counterexample (2026-12-11): B saved nothing, A turned `model` into a scalar and
    back into a mapping holding only `model`, so `model.0` is gone from what A saves. The save is
    exactly A's tree; the oracle used to count the dropped section as one deleted leaf and expected
    an empty `0: {}` to survive."""
    base = {"model": {"model": None, "0": {"model": None}}}
    check_save(base, ([], []), ([(("model",), None), (("model", "model"), None)], []), render)
    check_save(base, ([(("model", "0", "x"), 1)], []), ([(("model",), None), (("model", "model"), None)], []), render)


MISSING_ = object()


def at(tree, path):
    node = tree
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return MISSING_
        node = node[key]
    return node


@given(st.lists(scalars, min_size=1, max_size=4), st.lists(scalars, max_size=3), st.integers(1, 4))
@settings(max_examples=300, deadline=None)
def test_list_edits_keep_the_comments_on_items_that_stay(items, extra, keep):
    """Growing or shortening a block list rewrites only the items that change: an item that
    stays keeps its line and its comment (``plugins enable`` appending to ``plugins.enabled``)."""
    lines = [f"  - {render_scalar(v)}  # item {i}\n" for i, v in enumerate(items)]
    doc = Document("k:\n" + "".join(lines) + "other: 1\n")
    keep = min(keep, len(items))
    new = [*doc.data["k"][:keep], *extra]
    doc.set(("k",), new)
    assert same(doc.data, {"k": typed(("k",), new), "other": 1})
    assert all(line in doc.text for line in lines[:keep])


flow_maps = st.dictionaries(st.sampled_from(["a", "b", "c", "on", "k k", "1"]),
                            st.one_of(scalars, st.lists(scalars, max_size=2)), min_size=1, max_size=4)


@given(flow_maps, st.data())
@example({"x": 1, "y": 2}, None)
@settings(max_examples=300, deadline=None)
def test_deleting_from_a_flow_mapping_keeps_it_one(mapping, data):
    """CFG-NOOP-SAVE: removing one key from a flow mapping (`agent: {x: 1, y: 2}`) removes that pair
    only. It was rewritten in block style, so the user's one-line mapping turned into several lines
    (found on a real home's config by `config set`/migration deletes)."""
    key = data.draw(st.sampled_from(list(mapping))) if data is not None else "y"
    text = f"top: {flow(mapping)}  # mine\nnext: 1\n"
    doc = Document(text)
    doc.delete(("top", key))
    rest = {k: v for k, v in mapping.items() if k != key}
    assert same(doc.data, {"top": rest, "next": 1})
    first = doc.text.splitlines()[0]
    assert first.startswith("top: {") and first.endswith("}  # mine")
    assert doc.text.splitlines()[1:] == ["next: 1"]


def test_numeric_anchor_is_typed_at_each_use() -> None:
    for text in ("version: &n 3.10\nmodel: {default: *n}\n", "model: {default: &n 3.10}\nversion: *n\n"):
        assert parse(text) == {"version": 3.1, "model": {"default": "3.10"}}
