"""`hermes.config.off_default`, the shipped settings a profile changed, against `main`'s on generated configs.

With the daily snapshot a consented install reports which shipped setting paths its config.yaml changes from
the default, one row per path and never a value (`main` 30490e578e). A value equal to the default as the runtime
reads it is no change (`"yes"` or `1` for `true`, a blank key for an unset or empty default), nor is a
`${VAR}` template, nor Hermes' own bookkeeping (`telemetry`, `onboarding`, `monitoring.install_id`, 061c589a01);
a value Hermes itself once wrote there reports `former_default`, anything else `custom`; a section replaced by
a scalar reports the section. Both sides read the same generated config: `main` through
`off_default_settings`, this build through `hermes.core.metrics.off_default` with its own shipped defaults,
so a default that drifted from `main`'s shows up here too.
"""

import copy
import json

from baseline import requires_baseline, run_baseline
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.core import metrics as m
from hermes.core.config.schema import defaults

pytestmark = requires_baseline

_MAIN = """
import json, sys
from hermes_cli.observability.shared_metrics_config_off_default import off_default_settings
print(json.dumps([off_default_settings(config) for config in json.load(sys.stdin)]))
"""

_LEAVES = m.setting_leaves(defaults())
_PATHS = sorted(_LEAVES)
_BOOKKEEPING = (("telemetry", "enabled"), ("onboarding", "seen"), ("monitoring", "install_id"))


def _changed(default: object) -> st.SearchStrategy[object]:
    """A value of the default's kind that differs from it, or one the runtime reads the same."""
    if isinstance(default, bool):
        words = ("yes", "on", "1", "true", " True ") if default else ("no", "off", "0", "false", " False ")
        return st.sampled_from((not default, int(not default), int(default), *words, "maybe", None))
    if isinstance(default, int | float):
        return st.sampled_from((default + 1, -1, 0, str(default), None))
    if isinstance(default, str):
        return st.sampled_from((f" {default} ", default + "x", "", None, "${SOME_VAR}", "${A}/b"))
    if isinstance(default, list):
        return st.sampled_from(([], ["x"], [*default, "extra"], None, ""))
    if isinstance(default, dict) and default:
        return st.sampled_from(("off", ["x"], None, {}))   # a section replaced by a scalar, a list, a blank
    if isinstance(default, dict):
        return st.sampled_from(({}, {"mine": {"base_url": "http://x"}}, None, ""))
    return st.sampled_from((None, "", [], {}, "set", 0))   # an unset default (None)


@st.composite
def _config(draw: st.DrawFn) -> dict[str, object]:
    config: dict[str, object] = {}
    for path in draw(st.lists(st.sampled_from(_PATHS), max_size=25, unique=True)):
        parts, default = _LEAVES[path]
        former = m.FORMER_DEFAULTS.get(path, ())
        # a copy: the shipped defaults are shared, and a child path drawn later writes into its section
        value = copy.deepcopy(draw(st.one_of(_changed(default), st.just(default),
                                             *([st.sampled_from(former)] if former else []))))
        node = config
        for part in parts[:-1]:
            child = node.setdefault(part, {})
            if not isinstance(child, dict):
                break
            node = child
        else:
            node.setdefault(parts[-1], value)
    for parts in draw(st.lists(st.sampled_from(_BOOKKEEPING), max_size=2, unique=True)):
        node = config.setdefault(parts[0], {})
        if isinstance(node, dict):
            node[parts[1]] = "written-by-hermes"
    return config


def _rows(rows: list[dict[str, str]]) -> list[tuple[str, str]]:
    return sorted((row["setting"], row["origin"]) for row in rows)


@given(configs=st.lists(_config(), min_size=25, max_size=25))
@settings(max_examples=4, deadline=None, derandomize=True,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
def test_the_changed_settings_are_mains(configs):
    theirs = run_baseline(_MAIN, json.loads(json.dumps(configs)))
    for config, main in zip(configs, theirs, strict=True):
        ours = [{"setting": row.setting, "origin": row.origin} for row in m.off_default(config, defaults())]
        assert _rows(ours) == _rows(main), config


def test_the_shipped_settings_and_former_defaults_are_mains():
    """The closed vocabulary itself: every setting path `main` can report, its default and the values
    Hermes once wrote there."""
    code = """
import json
from hermes_cli.observability.shared_metrics_config_off_default import _default_leaves, _former_defaults
print(json.dumps({"leaves": {p: v for p, (_, v) in _default_leaves().items()}, "former": _former_defaults()},
                 default=str))
"""
    main = run_baseline(code, None)
    ours = {path: default for path, (_, default) in _LEAVES.items()}
    assert json.dumps(ours, sort_keys=True, default=str) == json.dumps(main["leaves"], sort_keys=True, default=str)
    former = {path: [json.dumps(v, sort_keys=True, default=str) for v in values]
              for path, values in m.FORMER_DEFAULTS.items()}
    assert {p: sorted(v) for p, v in former.items()} == {p: sorted(v) for p, v in main["former"].items()}
