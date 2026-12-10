"""The effective config against the baseline's ``load_config()``: defaults, the user's file,
legacy layouts, ``${VAR}`` expansion and the managed overlay.

Intended differences: none for files the new writer produces. (A hand-written unquoted number in
a text field, ``model.default: 0012345``, reads as its text here and as a number there: D3, and
`tests/property/test_core_config_yaml.py` covers it.)
"""

import json

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes_core.config.layers import effective
from hermes_core.config.yaml import parse, render
from tests.differential.baseline import requires_baseline, run_baseline

BASELINE = """
import json, os, sys, tempfile
from pathlib import Path
cases = json.load(sys.stdin)
import hermes_cli.config as c
home = Path(os.environ["HERMES_HOME"]); home.mkdir(parents=True, exist_ok=True)
out = []
for text, env, managed_text in cases:
    for k in list(os.environ):
        if k.startswith("HX_"):
            del os.environ[k]
    os.environ.update(env)
    (home / "config.yaml").write_text(text, encoding="utf-8")
    with tempfile.TemporaryDirectory() as mdir:
        if managed_text is None:
            os.environ.pop("HERMES_MANAGED_DIR", None)
        else:
            (Path(mdir) / "config.yaml").write_text(managed_text, encoding="utf-8")
            os.environ["HERMES_MANAGED_DIR"] = mdir
        import hermes_cli.managed_scope as ms
        ms.invalidate_managed_cache()
        c._LOAD_CONFIG_CACHE.clear(); c._RAW_CONFIG_CACHE.clear()
        cfg = c.load_config()
    out.append(json.loads(json.dumps(dict(cfg), default=str)))
print(json.dumps(out))
"""

env_names = st.sampled_from(["HX_A", "HX_B", "HX_KEY"])
words = st.sampled_from(["gpt-5", "anthropic/claude", "auto", "openrouter", "custom", "", "x y",
                         "${HX_A}", "${env:HX_B}", "${vault:secret}", "${env:}", "pre-${HX_KEY}-post",
                         "${HX_MISSING}", "0012345", "on", "3.10"])
scalars = st.one_of(words, st.integers(-5, 100), st.booleans(), st.none())
model_id = st.one_of(words, st.fixed_dictionaries(
    {"model": words}, optional={"provider": words, "extra": words}))
model_section = st.one_of(words, st.fixed_dictionaries({}, optional={
    "default": model_id, "model": model_id, "name": model_id, "provider": st.one_of(words, st.integers(0, 9)),
    "base_url": words, "api_base": words, "context_length": st.integers(0, 10**6)}))
user_trees = st.fixed_dictionaries({}, optional={
    "model": model_section, "provider": words, "base_url": words, "api_base": words,
    "context_length": st.integers(0, 10**6), "max_turns": scalars,
    "agent": st.one_of(st.none(), words, st.fixed_dictionaries({}, optional={
        "max_turns": scalars, "verbose": st.booleans()})),
    "moa": st.fixed_dictionaries({}, optional={"presets": st.dictionaries(
        st.sampled_from(["fast", "deep", "mine"]), st.fixed_dictionaries({"enabled": st.booleans()}),
        max_size=2)}),
    "terminal": st.one_of(st.none(), st.fixed_dictionaries({}, optional={"backend": words, "timeout": scalars})),
    "display": st.fixed_dictionaries({}, optional={"compact": scalars, "skin": words}),
    "x_custom": st.dictionaries(st.sampled_from(["a", "b", "token"]), scalars, max_size=3),
    "toolsets": st.lists(words, max_size=3),
})
managed_trees = st.one_of(st.none(), st.fixed_dictionaries({}, optional={
    "model": model_section, "display": st.fixed_dictionaries({}, optional={"compact": scalars}),
    "terminal": st.fixed_dictionaries({}, optional={"backend": words}),
}))


@requires_baseline
@settings(max_examples=1, deadline=None, suppress_health_check=list(HealthCheck))
@given(st.lists(st.tuples(user_trees, st.dictionaries(env_names, words.filter(lambda w: "$" not in w),
                                                    max_size=3), managed_trees),
                min_size=150, max_size=150))
def test_effective_config_matches_the_baseline(batch):
    cases = [(render(user), env, None if managed is None else render(managed)) for user, env, managed in batch]
    theirs = run_baseline(BASELINE, cases)
    for (text, env, managed_text), expected in zip(cases, theirs, strict=True):
        managed = None if managed_text is None else parse(managed_text)
        ours = effective(parse(text), lookup=env.get, managed=managed)
        assert json.loads(json.dumps(ours, default=str)) == expected, (text, env, managed_text)
