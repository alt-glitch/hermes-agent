"""`hermes skills list` properties.

TS10 (a name resolves to at most one skill on every surface): for any set of skill directories
across the profile's own root, `skills.create_dir` and `skills.external_dirs` (same names in one
tier and across tiers, identical and differing copies, frontmatter names that differ from their
directory), every name `skills list` prints is printed once and is exactly the name `skill_view`
resolves to that same SKILL.md; a shadowed or ambiguous copy is never listed under a name that
loads something else.
"""

import contextlib
import io
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.cli.commands import skills as cmd
from hermes.cli.context import Context
from hermes.cli.table import Root
from hermes.cli.table.skills import SkillsList
from hermes.core import home as homes
from hermes.core.config.store import ConfigStore
from hermes.tools.knowledge.skills.catalog import SkillEntry, load_catalog
from hermes.tools.knowledge.skills.settings import SkillSettings

ROOTS = ["skills", "skills", "ext", "made"]
skill = st.tuples(st.sampled_from(ROOTS), st.sampled_from(["", "dev/", "dev/deep/", "ops/"]),
                  st.sampled_from(["alpha", "beta", "plan", "gamma_x"]), st.sampled_from([None, "alpha", "beta"]),
                  st.sampled_from(["one", "two"]))


def _write(home: Path, skills: list[tuple[str, str, str, str | None, str]]) -> None:
    for root, category, dirname, declared, body in skills:
        path = home / root / category / dirname / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        name = f"name: {declared}\n" if declared else ""
        path.write_text(f"---\n{name}description: d\n---\n{body}\n", encoding="utf-8")
    (home / "config.yaml").write_text("skills:\n  external_dirs: [ext]\n  create_dir: made\n", encoding="utf-8")


def _listed_names(home: Path) -> list[str]:
    environ = {"HERMES_HOME": str(home), "COLUMNS": "2000", "NO_COLOR": "1", "TERM": "dumb"}
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cmd.list_skills(Context(None, homes.resolve(environ, None), environ,  # ty: ignore[invalid-argument-type]
                                       SkillsList.of(source="all", enabled_only=False), Root.of()))
    assert code == 0
    cells = [line.split("│")[1].strip() for line in out.getvalue().splitlines() if line.startswith("│")]
    return [c for c in cells if c]


@example([("skills", "", "alpha", None, "one"), ("skills", "dev/", "alpha", None, "two")])
@example([("skills", "", "alpha", None, "one"), ("ext", "", "alpha", None, "two")])
@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(skill, max_size=8))
def test_every_listed_name_loads_that_skill(skills: list[tuple[str, str, str, str | None, str]]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        _write(home, skills)
        names = _listed_names(home)
        assert len(names) == len(set(names)), f"a name is listed twice: {names}"
        environ = {"HERMES_HOME": str(home)}
        settings_ = SkillSettings.parse(homes.resolve(environ, None), ConfigStore(home).load(lookup=environ.get),
                                        environ)
        catalog = load_catalog(settings_)
        for name in names:
            found = catalog.lookup(name)
            assert isinstance(found, SkillEntry) and found.load_name == name, (name, found)
