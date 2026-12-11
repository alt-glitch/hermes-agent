"""Properties of the typed config views (`hermes.core.config.views`, runtime `section`).

CV-1: a view keeps the keys the schema does not know exactly as they were (for writing back) and offers none of
them as an attribute; `to_tree()` gives them back untouched beside the known fields.
CV-2: every attribute holds a value of its declared type, whatever the user wrote: a value of the wrong kind
takes the field's default and is named once in `problems`; a value of the right kind is kept.
CV-3: the checked-in `views.py` is what the generator writes from the schema table (derived, never hand-kept).
CV-4: a secret field is a `Secret` and the view's repr never shows it.
"""

import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from hermes.core.config import schema, views
from hermes.core.config.section import Section
from hermes.core.config.store import Config
from hermes.core.secret import Secret

REPO = Path(__file__).resolve().parents[2]

KEYS = st.text(alphabet="abcdefghijklmnopqrstuvwxyz_", min_size=1, max_size=12)
JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False, allow_infinity=False) | st.text(max_size=8),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(KEYS, inner, max_size=3),
    max_leaves=8,
)
SECTIONS = [cls for cls in vars(views).values() if isinstance(cls, type) and issubclass(cls, Section)
            and cls is not Section]
_KINDS = {
    schema.Kind.TEXT: (str,), schema.Kind.STR: (str,), schema.Kind.INT: (int,), schema.Kind.FLOAT: (float,),
    schema.Kind.BOOL: (bool,), schema.Kind.LIST: (tuple,), schema.Kind.MAP: (dict,),
}


def _known(cls: type[Section]) -> set[str]:
    return {key for _attr, key, _child in cls.FIELDS}


@given(st.sampled_from(SECTIONS), st.dictionaries(KEYS, JSON, max_size=5))
def test_cv1_unknown_keys_round_trip_untouched_and_are_not_attributes(cls: type[Section], extra: dict) -> None:
    unknown = {k: v for k, v in extra.items() if k not in _known(cls)}
    view = cls.parse(dict(unknown))
    assert view.unknown == unknown
    tree = view.to_tree()
    assert {k: tree[k] for k in unknown} == unknown
    assert set(tree) == _known(cls) | set(unknown)
    attributes = {attr for attr, _key, _child in cls.FIELDS}
    for key in unknown:
        assert key not in attributes  # an unknown key is never offered as an attribute
    assert view == cls.parse(tree)  # parse(to_tree(v)) is v


def _check_type(field: schema.Field, value: object) -> None:
    if field.secret:
        assert isinstance(value, Secret)
        return
    if value is None:
        assert field.default is None or field.nullable or field.kind is schema.Kind.ANY, field.path
        return
    allowed = _KINDS.get(field.kind)
    if allowed is not None:
        assert isinstance(value, allowed), (field.path, value)
        if field.kind is schema.Kind.INT:
            assert not isinstance(value, bool), field.path


@given(st.sampled_from(SECTIONS), st.data())
def test_cv2_every_attribute_has_its_declared_kind(cls: type[Section], data: st.DataObject) -> None:
    keys = [key for _attr, key, child in cls.FIELDS if child is None]
    tree = {key: data.draw(JSON) for key in keys if data.draw(st.booleans())}
    view = cls.parse(tree)
    named = [p.path for p in view.problems]
    assert len(named) == len(set(named))  # each problem once
    for attr, key, child in cls.FIELDS:
        if child is not None:
            continue
        field = schema.field((*cls.PATH, key))
        assert field is not None
        value = getattr(view, attr)
        _check_type(field, value)
        dotted = ".".join((*cls.PATH, key))
        if dotted in named:
            default = tuple(field.default) if isinstance(field.default, list) else field.default
            assert value == default or isinstance(value, Secret)  # the default stands in
        raw = tree.get(key)
        allowed = _KINDS.get(field.kind)
        if allowed and isinstance(raw, allowed) and not isinstance(raw, bool) | (field.kind is schema.Kind.BOOL):
            assert dotted not in named  # a value of the right kind is never a problem


def test_cv2_the_kinds_main_reads_are_kept() -> None:
    view = views.AgentSection.parse({"gateway_timeout": "90", "max_turns": "unlimited",
                                     "agent_cache": {"max_size": 12.0}})
    assert (view.gateway_timeout, view.max_turns, view.agent_cache.max_size) == (90, "unlimited", 12)
    assert view.problems == ()
    display = views.DisplaySection.parse({"streaming": "yes"})
    assert display.streaming is True
    bad = views.AgentSection.parse({"gateway_timeout": [1, 2]})
    assert bad.gateway_timeout == 1800
    assert [str(p) for p in bad.problems] == [
        "config.yaml: agent.gateway_timeout should be int, found list; using the default"]


def test_cv2_null_means_off_only_where_the_schema_says_so() -> None:
    runtime = views.RuntimeSection.parse({"nofile_soft_limit": None, "malloc_arena_max": False})
    assert (runtime.nofile_soft_limit, runtime.malloc_arena_max) == (None, None)
    agent = views.AgentSection.parse({"gateway_timeout": None})
    assert agent.gateway_timeout == 1800


def test_the_short_model_form_and_the_config_cache() -> None:
    config = Config({"model": "openai/gpt-x", "agent": {"max_turns": 7}})
    assert config.view(views.ModelSection).default == "openai/gpt-x"
    assert config.view(views.AgentSection) is config.view(views.AgentSection)
    assert config.view(views.ConfigRoot).agent.max_turns == 7


def test_cv4_a_secret_field_is_a_secret_and_never_shown() -> None:
    view = views.ModelSection.parse({"api_key": "sk-live-123456"})
    assert isinstance(view.api_key, Secret)
    assert view.api_key.reveal() == "sk-live-123456"
    assert "sk-live" not in repr(view) and "sk-live" not in f"{view}"
    assert view.to_tree()["api_key"] == "sk-live-123456"


def test_a_view_is_read_only() -> None:
    view = views.AgentSection.parse({})
    with pytest.raises(AttributeError):
        setattr(view, "max_turns", 3)  # noqa: B010


def test_cv3_views_py_is_the_generators_output() -> None:
    run = subprocess.run([sys.executable, str(REPO / "scripts" / "core" / "config_views.py"), "--check"],
                         capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr


def test_cv3_every_schema_field_has_an_attribute() -> None:
    covered = set()
    for cls in SECTIONS:
        covered |= {(*cls.PATH, key) for _attr, key, child in cls.FIELDS if child is None}
    assert covered == {f.path for f in schema.fields() if not schema.is_section(f.path)}


WRONG_KIND = st.one_of(st.text(min_size=1, max_size=8), st.integers(), st.floats(allow_nan=False),
                       st.lists(st.text(max_size=4), max_size=3), st.booleans())


@given(st.sampled_from([c for c in SECTIONS if c.PATH]), WRONG_KIND)
def test_a_whole_section_of_the_wrong_kind_reads_as_its_defaults_with_one_problem(cls: type[Section],
                                                                                  wrong: object) -> None:
    """`agent: fast`, `agent: 90`, `agent: [max_turns]` (main b1e452e566: every command crashed):
    the section reads as all its defaults and says so once, at its own path, never raising.
    The short `model: <id>` form is the one scalar a section takes (CV-2)."""
    tree: dict = {}
    node = tree
    for key in cls.PATH[:-1]:
        node = node.setdefault(key, {})
    node[cls.PATH[-1]] = wrong
    view = Config(data=tree).view(cls)
    if cls.PATH == ("model",) and isinstance(wrong, (str, int, float)) and not isinstance(wrong, bool):
        assert all(p.path != "model" for p in view.problems)
        return
    assert [p.path for p in view.problems] == [".".join(cls.PATH)]
    assert view.to_tree() == cls.parse(None).to_tree()
