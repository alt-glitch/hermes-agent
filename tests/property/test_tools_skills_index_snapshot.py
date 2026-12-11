"""The skills index's record cache never serves a stale record.

For any sequence of edits to a skills tree (write, same-size rewrite, a same-size rewrite with the
old mtime put back as `cp -p` / `rsync -t` do, rename, remove, a rejected manifest, touch, a pause
long enough for files to settle), the catalog built through `<home>/.skills_prompt_snapshot.json`
equals the one built by parsing every file. The prompt index is a function of that catalog and
the settings, so equal catalogs render equal bytes.

The class is `main`'s stale stat signature: a same-size rewrite inside one timestamp tick keeps
size and mtime (5f02a8c19e config.yaml served stale, 88472b8e6e remote sync, 7911915176 MCP
bridge; f09d03dfe2 makes stored signatures always hash). The cache here stores no record younger
than its settle window and keys on ctime as well.

The cache is driven directly with a 20 ms settle window (this kernel's timestamp tick is 4 ms) so
that both paths, records reused and records re-parsed, run inside one example; `render_index`
uses the 2 s default, which a test cannot wait out per step.
"""
from __future__ import annotations

import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.knowledge.skills.catalog import load_catalog
from hermes.tools.knowledge.skills.settings import SkillSettings
from hermes.tools.knowledge.skills.snapshot import SNAPSHOT_NAME, RecordCache

SETTLE_NS = 20_000_000
SLOTS = 3


@dataclass
class Slot:
    dirname: str
    named: bool = True
    pad: int = 0
    n: int = 0
    broken: bool = False

    def text(self) -> str:
        if self.broken:
            return f"---\nname: x{self.n % 10}\n"  # no closing fence: rejected
        name = f"name: s-{self.dirname}\n" if self.named else ""
        return f"---\n{name}description: d{'x' * self.pad}{self.n % 10}\n---\n# H\nbody{self.n % 10}\n"


op = st.one_of(
    st.tuples(st.just("write"), st.integers(0, SLOTS - 1), st.booleans(), st.integers(0, 3)),
    st.tuples(st.sampled_from(["same_size", "keep_mtime", "rename", "remove", "break", "touch"]),
              st.integers(0, SLOTS - 1)),
    st.tuples(st.just("pause")),
)


def _apply(root: Path, slots: dict[int, Slot], step: tuple) -> None:
    kind = step[0]
    if kind == "pause":
        time.sleep(SETTLE_NS * 1.5 / 1e9)
        return
    i = step[1]
    slot = slots.get(i)
    if kind == "write":
        slot = slots.setdefault(i, Slot(f"k{i}a"))
        slot.named, slot.pad, slot.broken, slot.n = step[2], step[3], False, slot.n + 1
    elif slot is None:
        return
    md = root / "cat" / slot.dirname / "SKILL.md"
    if kind == "remove":
        md.unlink()
        md.parent.rmdir()
        del slots[i]
        return
    if kind == "rename":
        slot.dirname = f"k{i}{'b' if slot.dirname.endswith('a') else 'a'}"
        md.parent.rename(root / "cat" / slot.dirname)
        return
    if kind == "touch":
        os.utime(md)
        return
    before = md.stat() if md.exists() else None
    if kind in ("same_size", "keep_mtime"):
        slot.n += 1
    elif kind == "break":
        slot.broken = True
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text(slot.text())
    if kind == "keep_mtime" and before is not None:
        os.utime(md, ns=(before.st_atime_ns, before.st_mtime_ns))


@example([("write", 0, True, 0), ("same_size", 0)])
@example([("write", 0, True, 0), ("pause",), ("keep_mtime", 0)])
@example([("write", 0, False, 0), ("pause",), ("rename", 0)])
@settings(max_examples=120, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(op, max_size=14))
def test_cached_catalog_equals_a_full_parse(steps: list[tuple]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        (home / "skills").mkdir()
        environ = {"HOME": tmp}
        skill_settings = SkillSettings.parse(Home.at(home), ConfigStore(home).load(lookup=environ.get), environ)
        slots: dict[int, Slot] = {}
        previous = None
        for step in [*steps, None]:
            cache = RecordCache.open(home / SNAPSHOT_NAME, settle_ns=SETTLE_NS)
            cached = load_catalog(skill_settings, cache.read)
            assert cached == load_catalog(skill_settings), f"stale after {previous}"
            # The edit lands between this scan's stats and its save, as another process's would.
            if step is not None:
                _apply(home / "skills", slots, step)
            cache.save()
            previous = step
