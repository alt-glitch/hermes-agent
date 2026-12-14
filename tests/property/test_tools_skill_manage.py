"""skill_manage's bug classes, through the real handler on real files.

- TS05: an old_string found verbatim is replaced by new_string byte for byte (no escape repair, no
  line-ending rewrite on an exact match). Baseline counterexample (`fz2.py` in the bug-class notes):
  a tab-indented file whose new_string carries a literal `\\t` came back with a TAB written instead.
- TS10: one frontmatter reader. Whatever create accepts, skill_view's catalog loads under the name
  and description it declares, as text. Baseline counterexample: `main` creates `name: [l1]`, and its
  skill_view then answers with a list for a name.
- TS17: no file_path spelling writes outside the skill's real directory, whatever symlinks sit inside
  it. Baseline: `main` resolves before it writes (held in review); the example is the symlinked
  `references/` directory it refuses too.
"""

import json
import os
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.knowledge.skills import load_catalog
from hermes.tools.knowledge.skills.manage import skill_manage
from hermes.tools.knowledge.skills.settings import SkillSettings
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("posix")
SETTINGS = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
SKILL = "---\nname: demo\ndescription: Use when testing.\n---\n\nbody\n"


def _ctx(root: Path) -> ToolContext:
    environ = {"HOME": str(root), "PATH": os.environ.get("PATH", "")}
    home = root / "home"
    home.mkdir()
    return ToolContext(home=Home.at(home), cwd=root, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="p", platform="cli", state=ConversationState())


def _call(ctx: ToolContext, **op: Any) -> dict[str, Any]:
    return json.loads(skill_manage({"operations": [op]}, ctx))


# --- TS05 --------------------------------------------------------------------------------------

CHARS = st.sampled_from(["\t", "\n", "\r\n", "\\", "n", "t", '"', "'", "\u00a0", "\u2212", "a", " ", "x", "(", ")"])
TEXT = st.lists(CHARS, max_size=40).map("".join)


@SETTINGS
@given(head=TEXT, old=TEXT.filter(lambda s: s.strip() != ""), tail=TEXT, new=TEXT)
@example(head="def f():\n", old="\tprint('a')\n", tail="\treturn 1\n", new="\tprint('a\\tb')\n")
@example(head="a\r\n", old="b\nc", tail="\r\nd", new="X\nY")
def test_ts05_an_exact_match_is_a_verbatim_splice(head: str, old: str, tail: str, new: str) -> None:
    content = head + old + tail
    # Exactly one position, overlaps counted. `str.count` misses an overlapping second one ('\t\\\t' twice in
    # '\t\\\t\\\t'); then the first occurrence is spliced, as main's exact strategy (non-overlapping matches)
    # does, and that is not necessarily the one right after `head`.
    first = content.find(old)
    if content.find(old, first + 1) != -1 or old == new:
        return
    with tempfile.TemporaryDirectory() as tmp:
        ctx = _ctx(Path(tmp))
        assert _call(ctx, action="create", name="demo", content=SKILL)["success"]
        target = Path(tmp, "home", "skills", "demo", "references", "x.md")
        target.parent.mkdir()
        target.write_bytes(content.encode())
        result = _call(ctx, action="patch", name="demo", file_path="references/x.md", old_string=old, new_string=new)
        assert result["success"], result
        assert target.read_bytes() == (head + new + tail).encode()


# --- TS10 --------------------------------------------------------------------------------------

SCALARS = st.sampled_from(["ok-name", "'quoted'", '"dq"', "123", "[l1]", "{a: b}", ">-\n  folded", "|\n  block",
                           "x # comment", "null", "", "true", "name: nested"])
KEYS = st.sampled_from(["name", "description", "version", "metadata", "name", "description"])


@st.composite
def frontmatters(draw: st.DrawFn) -> str:
    lines = [f"{draw(KEYS)}: {draw(SCALARS)}" for _ in range(draw(st.integers(0, 5)))]
    if draw(st.booleans()):
        lines += ["name: ok-name", "description: Use when x."]
    draw(st.randoms()).shuffle(lines)
    fence = draw(st.sampled_from(["---", "--- ", "----"]))
    ending = draw(st.sampled_from(["\n", "\r\n"]))
    bom = draw(st.sampled_from(["", "﻿"]))
    return bom + ending.join([fence, *lines, "---", "", "Body text."]) + draw(st.sampled_from(["", ending]))


@SETTINGS
@given(content=frontmatters())
@example(content="---\nname: [l1]\ndescription: Use when x.\n---\nbody\n")
@example(content="---\nname: d1\nname: d2\ndescription: Use when x.\n---\nbody\n")
@example(content="---\ndescription: |\n  name: evil\nname: n1\n---\nbody\n")
def test_ts10_what_create_accepts_skill_view_loads_as_declared(content: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        ctx = _ctx(Path(tmp))
        result = _call(ctx, action="create", name="probe", content=content)
        catalog = load_catalog(SkillSettings.parse(ctx.home, ctx.config, ctx.environ))
        entry = catalog.lookup("probe")
        if not result.get("success"):
            assert entry is None and not Path(tmp, "home", "skills", "probe").exists(), result
            return
        assert entry is not None and not hasattr(entry, "entries"), result
        assert isinstance(entry.record.name, str) and isinstance(entry.record.description, str)
        assert catalog.lookup(entry.record.name) is entry


# --- TS17 --------------------------------------------------------------------------------------

LINKS = st.sampled_from(["references", "references/deep", "templates", "assets/inner"])
SPELLINGS = st.sampled_from(["references/x.md", "references/deep/x.md", "references/./x.md", "references//x.md",
                             "templates/x.md", "assets/inner/x.md", "references/deep/../x.md", "SKILL.md",
                             "references/SKILL.md", "scripts/x.sh"])


@SETTINGS
@given(links=st.lists(LINKS, max_size=3, unique=True), spelling=SPELLINGS, remove=st.booleans())
@example(links=["references"], spelling="references/x.md", remove=False)
def test_ts17_no_spelling_writes_outside_the_skill(links: list[str], spelling: str, remove: bool) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        ctx = _ctx(Path(tmp))
        assert _call(ctx, action="create", name="demo", content=SKILL)["success"]
        skill_dir = Path(tmp, "home", "skills", "demo")
        outside = Path(tmp, "outside")
        outside.mkdir()
        (outside / "x.md").write_text("precious")
        (outside / "deep").mkdir()
        for link in links:
            where = skill_dir / link
            if not where.parent.exists():
                where.parent.mkdir(parents=True)
            if not where.exists() and not where.is_symlink():
                where.symlink_to(outside)
        before = {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()}
        action = {"action": "remove_file"} if remove else {"action": "write_file", "file_content": "pwned"}
        _call(ctx, name="demo", file_path=spelling, **action)
        after = {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()}
        assert after == before
