"""The prompts `/plan` and `/learn` hand the agent, against `main`'s builders (`agent/plan_prompt.py`,
`agent/learn_prompt.py`), for generated tasks and requests and every description limit a profile
can configure (`skills.index_desc_limit`, 60..1024 after clamping). Skipped unless `HERMES_BASELINE`
is set (`tests/differential/baseline.py`).
"""

import os
from pathlib import Path

from baseline import requires_baseline, run_baseline
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.slash.workflows import learn_prompt, plan_prompt

pytestmark = requires_baseline

MAIN = r"""
import json, sys
from agent import learn_prompt as learn
from agent.plan_prompt import build_plan_prompt

out = []
for case in json.load(sys.stdin):
    learn.get_skill_desc_limit = lambda: case["limit"]
    out.append([build_plan_prompt(case["text"]), learn.build_learn_prompt(case["text"])])
print(json.dumps(out))
"""

_text = st.one_of(st.just(""), st.just("   "), st.text(max_size=120),
                  st.sampled_from(["refactor the auth module", "https://example.com/docs focus on auth, skip v1",
                                   "{request} {desc_limit} {hygiene}", "  padded task  \n"]))
_case = st.fixed_dictionaries({"text": _text, "limit": st.integers(min_value=60, max_value=1024)})


def test_the_prompts_are_mains_word_for_word() -> None:
    cases: list[dict[str, object]] = []

    @settings(max_examples=200, deadline=None, database=None, suppress_health_check=list(HealthCheck))
    @given(_case)
    def draw(case: dict[str, object]) -> None:
        cases.append(case)

    draw()
    theirs = run_baseline(MAIN, cases)
    for case, (plan, learn) in zip(cases, theirs, strict=True):
        text, limit = str(case["text"]), int(str(case["limit"]))
        assert plan_prompt(text) == plan, case
        assert learn_prompt(text, limit) == learn, case


INIT = r"""
import json, sys
from hermes_cli.init_command import build_init_prompt_for_cwd

print(json.dumps([build_init_prompt_for_cwd(cwd=case["folder"], extra=case["notes"]) for case in json.load(sys.stdin)]))
"""

_agents = st.one_of(st.none(), st.text(st.characters(exclude_categories=("Cs",)), max_size=80),
                    st.sampled_from(["# Project\n\nRun `make test`.\n", "{cwd} {existing}", "", "\ufeffBOM first\n"]))


def test_the_init_prompt_is_mains_word_for_word(tmp_path: Path) -> None:
    """`/init` on folders with no AGENTS.md, with one (any text, braces and a byte-order mark included), with one
    linked to a file outside the project (not read: the generate form), inside a repository whose root is above,
    and with user notes; both read the same folders."""
    from hermes.slash.workflows import init_text

    cases: list[dict[str, str]] = []
    outside = tmp_path / "outside.md"
    outside.write_text("secret\n")

    @settings(max_examples=60, deadline=None, database=None, suppress_health_check=list(HealthCheck))
    @given(agents=_agents, notes=_text, linked=st.booleans(), nested=st.booleans())
    def draw(agents: str | None, notes: str, linked: bool, nested: bool) -> None:
        root = tmp_path / f"case-{len(cases)}"
        folder = root / "pkg" if nested else root
        folder.mkdir(parents=True)
        if nested:
            (root / ".git").mkdir()
        if linked:
            (folder / "AGENTS.md").symlink_to(outside)
        elif agents is not None:
            (folder / "AGENTS.md").write_text(agents, encoding="utf-8")
        cases.append({"folder": str(folder), "notes": notes})

    draw()
    theirs = run_baseline(INIT, cases)
    for case, prompt in zip(cases, theirs, strict=True):
        assert init_text(Path(case["folder"]), case["notes"], os.environ.get("HOME", "")) == prompt, case
