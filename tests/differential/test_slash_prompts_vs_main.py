"""The prompts `/plan` and `/learn` hand the agent, against `main`'s builders (`agent/plan_prompt.py`,
`agent/learn_prompt.py`), for generated tasks and requests and every description limit a profile
can configure (`skills.index_desc_limit`, 60..1024 after clamping). Skipped unless `HERMES_BASELINE`
is set (`tests/differential/baseline.py`).
"""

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
