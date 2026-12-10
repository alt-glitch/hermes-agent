"""The schema table: `config set` typing (CFG-SCALAR-COERCION), secret names, the example file.

`hermes config set` never loses what the user typed: a number or boolean is stored as one only
when the text is its canonical spelling or the field is declared numeric/boolean, and opaque
text fields store the text exactly.
"""

import math
import re
from pathlib import Path

from hypothesis import assume, example, given, settings
from hypothesis import strategies as st

from hermes_core.config import schema
from hermes_core.config.schema import Kind
from hermes_core.config.yaml import parse

FIELDS = schema.fields()
by_kind = {k: [f.path for f in FIELDS if f.kind is k] for k in Kind}
words = {"true": True, "yes": True, "on": True, "false": False, "no": False, "off": False,
         "null": None, "none": None, "~": None}
texts = st.one_of(
    st.sampled_from(["0012345", "1e3", "0x1F", "1_000", "3.10", "-0", "+1", ".5", "1.0", "0",
                     "-12", "On", "TRUE", "~", "nan", "inf", "1e400", " 7 ", "1.5", "007"]),
    st.from_regex(r"[-+]?[0-9_]{1,6}(\.[0-9]{0,3})?([eE][-+]?[0-9]{1,3})?", fullmatch=True),
    st.text(max_size=10))


@given(st.sampled_from([("x_custom", "pin"), ("agent", "max_turns_x"), ("display", "x")]), texts)
@example(("x_custom", "pin"), "0012345")
@example(("x_custom", "pin"), "1e3")
@settings(max_examples=500)
def test_untyped_key_keeps_what_was_typed(path, text):
    value = schema.parse_value(path, text)
    stripped = text.strip()
    if isinstance(value, bool) or value is None:
        assert words[stripped.lower()] is value
    elif isinstance(value, int):
        assert str(value) == stripped
    elif isinstance(value, float):
        assert repr(value) == stripped and math.isfinite(value)
    else:
        assert value == text


@given(st.sampled_from(by_kind[Kind.TEXT]), texts)
@example(("model", "api_key"), "0012345")
@example(("model", "base_url"), "0755")
@example(("model", "default"), "1234")  # a canonical number is still the text typed
def test_text_field_stores_the_text(path, text):
    assert schema.parse_value(path, text) == text


@given(st.sampled_from(by_kind[Kind.INT]), st.integers(-10**15, 10**15))
def test_int_field_parses_ints(path, n):
    assert schema.parse_value(path, str(n)) == n
    assert schema.parse_value(path, f" {n} ") == n


@given(st.sampled_from(by_kind[Kind.FLOAT]), st.floats(allow_nan=False, allow_infinity=False))
def test_float_field_parses_floats(path, x):
    got = schema.parse_value(path, repr(x))
    assert got == x and type(got) in (int, float)


@given(st.sampled_from(by_kind[Kind.BOOL]), st.sampled_from(list(words)), st.sampled_from(["", "'", '"']))
@example(("display", "compact"), "true", '"')  # `config set display.compact '"true"'`
def test_bool_field_reads_words(path, word, quote):
    assume(not quote or isinstance(words[word], bool))  # a quoted null is text
    value = schema.parse_value(path, f"{quote}{word.upper() if len(word) > 3 else word}{quote}")
    assert value is words[word]


paths = st.lists(st.text(st.characters(exclude_categories=("Cs",)), min_size=1, max_size=6),
                 min_size=1, max_size=4).map(tuple)


@given(paths, paths)
@example(("a", "b-c"), ("a", "b_c"))  # slugs coincide; names must not
def test_secret_env_names_are_valid_and_distinct(a, b):
    name = schema.secret_env_name(a)
    assert re.fullmatch(r"[A-Z_][A-Z0-9_]*", name)
    assert name == schema.secret_env_name(a)
    if ".".join(a) != ".".join(b):
        assert name != schema.secret_env_name(b)


def leaves(tree, base=()):
    for key, value in tree.items():
        if isinstance(value, dict) and value:
            yield from leaves(value, (*base, key))
        else:
            yield (*base, key), value


def test_example_file_agrees_with_the_defaults():
    example_file = Path(__file__).parents[2] / "cli-config.yaml.example"
    shown = dict(leaves(parse(example_file.read_text(encoding="utf-8"))))
    defaults = dict(leaves(schema.defaults()))
    known = [p for p in shown if p in defaults]
    assert len(known) > 50
    assert {p: shown[p] for p in known if shown[p] != defaults[p]} == {}
