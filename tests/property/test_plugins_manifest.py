"""`plugin.toml` parsing (`hermes_plugin.parse_manifest`): the boundary where a third party's file enters.

Invariants:
- A manifest built from valid parts parses, and every part comes back as written (ids, names, refs,
  schemas, settings), in file order.
- Any input whatever ends in a `Manifest` or a `ManifestError`; nothing else escapes, so a broken plugin
  can never crash the listing of every other plugin (TS16, at the manifest stage).
- Each independent mistake planted in a valid manifest is reported, at its own key path: a parser that
  stops at the first problem, or ignores unknown keys, makes authors fix one typo per run and lets a
  misspelt key silently do nothing.
"""

import json
import string
from typing import Any

import pytest
from hermes_plugin import ApiVersion, ManifestError, Ref, parse_manifest
from hermes_plugin._internal.manifest import parse_mapping
from hypothesis import example, given, settings
from hypothesis import strategies as st

IDS = st.from_regex(r"[a-z0-9][a-z0-9_-]{0,20}", fullmatch=True)
NAMES = st.from_regex(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,20}", fullmatch=True)
COMMANDS = st.from_regex(r"[a-z0-9][a-z0-9_-]{0,20}", fullmatch=True)
IDENT = st.from_regex(r"[A-Za-z_][A-Za-z0-9_]{0,10}", fullmatch=True)
TEXT = st.text(string.ascii_letters + string.digits + " .,:;!?'\"-_/()éü中", min_size=1, max_size=40).filter(str.strip)
REFS = st.builds(lambda mods, attr: f"{'.'.join(mods)}:{attr}", st.lists(IDENT, min_size=1, max_size=3), IDENT)


def toml(value: dict[str, Any], path: tuple[str, ...] = ()) -> str:
    """A small TOML writer for the generated manifests: tables as sections, arrays of tables as `[[...]]`,
    everything else (nested tables inside an array element too) inline."""
    scalars = {k: v for k, v in value.items() if not isinstance(v, dict) and not _is_table_array(v)}
    lines = [f"[{'.'.join(path)}]"] if path and scalars else []
    lines += [f"{json.dumps(k)} = {_inline(v)}" for k, v in scalars.items()]
    for key, item in value.items():
        here = (*path, json.dumps(key))
        if isinstance(item, dict):
            lines.append(toml(item, here))
        elif _is_table_array(item):
            for element in item:
                lines.append(f"[[{'.'.join(here)}]]")
                lines += [f"{json.dumps(k)} = {_inline(v)}" for k, v in element.items()]
    return "\n".join(lines)


def _is_table_array(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(v, dict) for v in value)


def _inline(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(_inline(v) for v in value) + "]"
    return "{" + ", ".join(f"{json.dumps(k)} = {_inline(v)}" for k, v in value.items()) + "}"


@st.composite
def manifests(draw: st.DrawFn) -> dict[str, Any]:
    plugin: dict[str, Any] = {"id": draw(IDS), "name": draw(TEXT), "version": draw(st.sampled_from(["0.1.0", "2.0.5"])),
                              "api": draw(st.sampled_from([1, "1", "1.0", "1.3"]))}
    if draw(st.booleans()):
        plugin["description"] = draw(TEXT)
    if draw(st.booleans()):
        plugin["secrets"] = draw(st.lists(st.from_regex(r"[A-Z][A-Z0-9_]{0,8}", fullmatch=True), max_size=3,
                                          unique=True))
    data: dict[str, Any] = {"plugin": plugin}
    tools = draw(st.lists(NAMES, max_size=4, unique=True))
    if tools:
        data["tool"] = [{"name": n, "description": draw(TEXT), "handler": draw(REFS),
                         "parameters": {"type": "object", "properties": {"x": {"type": "string"}}}} for n in tools]
    commands = draw(st.lists(COMMANDS, max_size=3, unique=True))
    if commands:
        data["command"] = [{"name": n, "description": draw(TEXT), "handler": draw(REFS)} for n in commands]
    hooks = draw(st.lists(st.sampled_from(["session.start", "tool.before", "tool.after", "turn.start"]), max_size=3))
    if hooks:
        data["hook"] = [{"event": e, "handler": draw(REFS)} for e in hooks]
    settings_ = draw(st.dictionaries(IDENT, st.sampled_from([("string", "x"), ("integer", 3), ("boolean", True),
                                                             ("list", ["a"])]), max_size=3))
    if settings_:
        data["settings"] = {k: {"type": kind, "default": default} for k, (kind, default) in settings_.items()}
    return data


@given(manifests())
@settings(max_examples=200, deadline=None)
def test_a_valid_manifest_parses_and_keeps_every_part(data: dict[str, Any]) -> None:
    manifest = parse_manifest(toml(data))
    assert manifest.id == data["plugin"]["id"]
    assert manifest.api == ApiVersion.parse(data["plugin"]["api"])
    assert [t.name for t in manifest.tools] == [t["name"] for t in data.get("tool", [])]
    assert [str(t.handler) for t in manifest.tools] == [t["handler"] for t in data.get("tool", [])]
    assert all(t.toolset == manifest.id for t in manifest.tools)
    assert [c.name for c in manifest.commands] == [c["name"] for c in data.get("command", [])]
    assert [h.event for h in manifest.hooks] == [h["event"] for h in data.get("hook", [])]
    assert {s.key: s.default for s in manifest.settings} == {
        k: v["default"] for k, v in data.get("settings", {}).items()}
    assert [s.name for s in manifest.secrets] == data["plugin"].get("secrets", [])
    for _, ref in manifest.refs():
        assert isinstance(ref, Ref) and ref.module and ref.attribute


JSONISH = st.recursive(st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=8),
                       lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=6), inner,
                                                                                   max_size=4), max_leaves=12)


@given(st.text(max_size=300))
@example('[plugin]\nid = "x"\napi = true')
@example('[[tool]]\nname = 3')
@settings(max_examples=300, deadline=None)
def test_any_text_is_a_manifest_or_a_manifest_error(text: str) -> None:
    try:
        parse_manifest(text)
    except ManifestError as error:
        assert error.problems


@given(manifests(), st.dictionaries(st.sampled_from(["plugin", "tool", "hook", "command", "settings", "page",
                                                     "rpc", "env", "mcp", "provider", "events"]), JSONISH,
                                    min_size=1, max_size=3))
@example({"plugin": {"id": "a", "name": "A", "version": "1", "api": 1}}, {"tool": [{"name": 1}]})
@example({"plugin": {"id": "a", "name": "A", "version": "1", "api": 1}}, {"settings": {"k": {"type": "x"}}})
@settings(max_examples=300, deadline=None)
def test_any_shape_under_any_key_is_a_manifest_or_a_manifest_error(data: dict[str, Any],
                                                                    garbage: dict[str, Any]) -> None:
    try:
        parse_mapping({**data, **garbage})
    except ManifestError as error:
        assert error.problems


MISTAKES = {
    "unknown top key": (lambda d: d.update(tool_typo=[{"name": "x"}]), "tool_typo"),
    "unknown plugin key": (lambda d: d["plugin"].update(requires_hermes=">=1"), "plugin.requires_hermes"),
    "bad id": (lambda d: d["plugin"].update(id="Bad Id"), "plugin.id"),
    "missing api": (lambda d: d["plugin"].pop("api"), "plugin.api"),
    "bad pin": (lambda d: d["plugin"].update(python=["httpx>=0.27"]), "plugin.python[0]"),
    "bad ref": (lambda d: d.setdefault("command", []).append(
        {"name": "zz-cmd", "description": "d", "handler": "no_colon"}), ".handler"),
    "unknown event": (lambda d: d.setdefault("hook", []).append({"event": "pre_tool_call", "handler": "a:b"}),
                      ".event"),
    "escaping skills": (lambda d: d["plugin"].update(skills="../elsewhere"), "plugin.skills"),
    "bad setting type": (lambda d: d.setdefault("settings", {}).update(zz={"type": "float"}), "settings.zz.type"),
    "http provider": (lambda d: d.setdefault("provider", []).append(
        {"id": "p", "label": "P", "wire": "chat", "base_url": "http://example.com"}), ".base_url"),
}


@given(manifests(), st.sets(st.sampled_from(sorted(MISTAKES)), min_size=1))
@settings(max_examples=200, deadline=None)
def test_every_planted_mistake_is_reported_at_its_key(data: dict[str, Any], planted: set[str]) -> None:
    for name in sorted(planted):
        MISTAKES[name][0](data)
    try:
        parse_mapping(data)
    except ManifestError as error:
        reported = [str(problem) for problem in error.problems]
    else:
        raise AssertionError(f"{sorted(planted)} parsed without a problem")
    for name in planted:
        where = MISTAKES[name][1]
        assert any(where in line for line in reported), (name, reported)


HTTP_HEAD = '[plugin]\nid = "phone"\nname = "Phone"\nversion = "1.0"\napi = "{api}"\n'
SEGMENTS = st.lists(st.from_regex(r"[a-z][a-z0-9_]{0,6}", fullmatch=True), min_size=1, max_size=4)


def _http(api: str, *rows: tuple[str, str]) -> str:
    return HTTP_HEAD.format(api=api) + "".join(
        f'[[http]]\nmethod = "{method}"\npath = "{path}"\nhandler = "routes:h{i}"\n' for i, (method, path) in
        enumerate(rows))


@given(SEGMENTS, st.lists(st.booleans(), min_size=4, max_size=4), st.sampled_from(["get", "POST", "Delete"]))
@settings(max_examples=100, deadline=None)
def test_http_routes_need_api_1_5_and_differ_by_method_and_shape(parts: list[str], named: list[bool],
                                                                  method: str) -> None:
    path = "/" + "/".join("{" + p + "}" if named[i] else p for i, p in enumerate(parts))
    manifest = parse_manifest(_http("1.5", (method, path)))
    assert [(r.method, r.path, str(r.handler)) for r in manifest.http] == [(method.upper(), path, "routes:h0")]
    with pytest.raises(ManifestError, match=r'requires api = "1\.5"'):
        parse_manifest(_http("1.4", (method, path)))
    renamed = "/" + "/".join("{x" + p + "}" if named[i] else p for i, p in enumerate(parts))
    if renamed != path:   # the same shape under other segment names is the same route
        with pytest.raises(ManifestError, match="http"):
            parse_manifest(_http("1.5", (method, path), (method, renamed)))
    other = "PUT" if method.upper() != "PUT" else "PATCH"
    assert len(parse_manifest(_http("1.5", (method, path), (other, path))).http) == 2
    with pytest.raises(ManifestError, match=r"http\[0\]\.method"):
        parse_manifest(_http("1.5", ("TRACE", path)))
    with pytest.raises(ManifestError, match=r"http\[0\]\.path"):
        parse_manifest(_http("1.5", (method, path.lstrip("/"))))
