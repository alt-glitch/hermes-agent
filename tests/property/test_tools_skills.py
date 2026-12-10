"""TS10: every reader of a SKILL.md sees the same frontmatter, or every reader rejects the file.

The old tree had seven fence-and-parse functions with different fence rules, YAML loaders and
malformed-YAML fallbacks (one split lines on ``name:``), so the gateway slash slug, the cron
blueprint reader, the hub/guard scanner and the loader disagreed about one file's name. Now
``agent.skill_utils.SkillManifest.parse`` is the only parser; this test drives every consumer with
generated documents and checks each one reports what the manifest reports.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from agent.skill_commands import slugify_skill_name
from agent.skill_utils import ManifestError, SkillManifest, parse_frontmatter, skill_name_of
from cron.skill_blueprints import _split_frontmatter
from gateway.run import _skill_slug_from_frontmatter
from hermes_cli.agent_plugins import _parse_skill_frontmatter
from hermes_cli.skills_hub import _read_frontmatter as publish_frontmatter
from tools.skill_linter import lint_content
from tools.skill_manager_tool import _validate_frontmatter
from tools.skills_hub_models import _parse_frontmatter as hub_frontmatter

_DIR = Path(tempfile.mkdtemp(prefix="ts10-"))


def _write(doc: bytes) -> Path:
    skill_dir = _DIR / "dir-name"
    skill_dir.mkdir(exist_ok=True)
    path = skill_dir / "SKILL.md"
    path.write_bytes(doc)
    return path


def _plugin_view(path: Path):
    try:
        return _parse_skill_frontmatter(path)
    except ValueError:
        return "rejected"


def check_consumers_agree(doc: bytes) -> None:
    manifest = SkillManifest.parse(doc)
    text = doc.decode("utf-8", errors="replace")
    path = _write(doc)
    rejected = isinstance(manifest, ManifestError)
    fm = {} if rejected else manifest.frontmatter
    name = None if rejected else manifest.name

    # Readers that return the mapping: the loader facade, hub/guard, cron blueprints, publish.
    assert parse_frontmatter(text)[0] == fm
    assert hub_frontmatter(text) == fm
    assert publish_frontmatter(text) == fm
    assert _split_frontmatter(text) == (fm or None)
    assert _plugin_view(path) == ("rejected" if rejected or not fm else fm)
    # Readers that return the name: the sync/curator name reader and the gateway's slash slug.
    assert skill_name_of(path, "dir-name") == (name or "dir-name")
    assert _skill_slug_from_frontmatter(path) == ((slugify_skill_name(name) or None, name) if name else (None, None))
    # Writers and the linter reject exactly the files the loader rejects.
    if rejected:
        assert "invalid" in (_validate_frontmatter(text) or "")
        assert [f.rule for f in lint_content(text)] == ["invalid-frontmatter"]
    else:
        assert "invalid" not in (_validate_frontmatter(text) or "")
        assert "invalid-frontmatter" not in {f.rule for f in lint_content(text)}
        assert manifest.description == ("" if fm.get("description") is None else str(fm["description"]))
        assert manifest.metadata == (fm["metadata"] if isinstance(fm.get("metadata"), dict) else {})


# --- generated documents --------------------------------------------------------------------------

_idents = st.text(st.sampled_from("abcxyz-_0189 "), min_size=1, max_size=8).map(str.strip).filter(bool)

_name_lines = st.one_of(
    _idents.map(lambda v: [f"name: {v}"]),
    _idents.map(lambda v: [f"name: {v} # the skill"]),
    _idents.map(lambda v: [f"name: '{v}: x'"]),
    _idents.map(lambda v: ["name: >-", f"  {v}"]),
    _idents.map(lambda v: ["name: |", f"  {v}"]),
    st.sampled_from([["name: 2048"], ["name: yes"], ["name: [a, b]"], ["name:"], ["name: ''"], []]),
)
_description_lines = st.one_of(
    _idents.map(lambda v: [f"description: {v}"]),
    _idents.map(lambda v: ["description: |", f"  name: {v}", "  more"]),
    _idents.map(lambda v: ["description: >", f"  {v}", "  name: evil"]),
    st.sampled_from([["description: a: b: ["], ["description: {k: v}"], ["description: 12"], []]),
)
_extra_lines = st.lists(st.one_of(
    _idents.map(lambda v: ["metadata:", "  name: inner", "  hermes:", f"    tags: [{v}]"]),
    st.sampled_from([
        ["metadata: null"], ["metadata: [x]"], ["platforms: [linux, macos]"], ["platforms: linux"],
        ["# a comment"], ["", ""], ["\tbad: tab"], ["name: duplicate"], ["----"], ["key: [unclosed"],
        ["date: 2024-13-01"], ["- a list item"],
    ]),
), max_size=3)


@st.composite
def documents(draw) -> bytes:
    blocks =[draw(_name_lines), draw(_description_lines), *draw(_extra_lines)]
    order = draw(st.permutations(range(len(blocks))))
    lines = [line for i in order for line in blocks[i]]
    opening = draw(st.sampled_from(["---", "---", "--- ", "----", ""]))
    closing = draw(st.sampled_from(["---", "---", "---\t", "", "...", "----"]))
    body = draw(st.sampled_from(["", "# Title", "Body line.", "# T\n\nFirst line.\n---\nname: late"]))
    doc = "\n".join([opening, *lines, closing, body]) if closing or draw(st.booleans()) else "\n".join([opening, *lines])
    if draw(st.booleans()):
        doc = doc.rstrip("\n")  # missing final newline, sometimes right after the closing fence
    if draw(st.booleans()):
        doc = "\n" + doc  # leading blank line
    if draw(st.booleans()):
        doc = doc.replace("\n", "\r\n")
    encoded = doc.encode()
    return b"\xef\xbb\xbf" + encoded if draw(st.booleans()) else encoded


# The inputs fm.py showed diverging across the old parsers (9 of 11).
_FM_PY = {
    "comment": b"---\nname: foo # the skill\ndescription: d\n---\nbody\n",
    "nested-first": b"---\ndescription: |\n  name: evil\nname: real\n---\nbody\n",
    "metadata-name": b"---\nmetadata:\n  name: inner\nname: outer\n---\nbody\n",
    "folded": b"---\nname: >-\n  foo\ndescription: d\n---\nb\n",
    "no-trailing-nl": b"---\nname: foo\ndescription: d\n---",
    "malformed-yaml": b"---\nname: foo\ndescription: a: b: [\n---\nbody\n",
    "crlf": b"---\r\nname: foo\r\ndescription: d\r\n---\r\nbody\r\n",
    "leading-blank": b"\n---\nname: foo\n---\nbody\n",
    "fence-dashes4": b"---\nname: foo\n----\nname: bar\n---\nbody\n",
    "dup-key": b"---\nname: a\nname: b\n---\nx\n",
    "quoted-colon": b"---\nname: 'foo: bar'\n---\nx\n",
}


def _with_examples(fn):
    for doc in _FM_PY.values():
        fn = example(doc)(fn)
    return fn


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@_with_examples
@given(documents())
def test_every_consumer_reads_the_same_frontmatter(doc: bytes) -> None:
    check_consumers_agree(doc)


@pytest.mark.parametrize(("case", "expected"), [
    ("comment", "foo"), ("nested-first", "real"), ("metadata-name", "outer"), ("folded", "foo"),
    ("no-trailing-nl", "foo"), ("crlf", "foo"), ("quoted-colon", "foo: bar"),
    ("malformed-yaml", ManifestError), ("fence-dashes4", ManifestError), ("dup-key", ManifestError),
    ("leading-blank", None),
])
def test_fm_py_counterexamples_have_one_answer(case: str, expected) -> None:
    manifest = SkillManifest.parse(_FM_PY[case])
    if expected is ManifestError:
        assert isinstance(manifest, ManifestError)
    else:
        assert isinstance(manifest, SkillManifest) and manifest.name == expected
