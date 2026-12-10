"""The schema table against the baseline's ``DEFAULT_CONFIG``: same keys, same order, same values.

Intended differences: none.
"""

import json

from hermes_core.config import schema
from tests.differential.baseline import requires_baseline, run_baseline

BASELINE_DEFAULTS = """
import json, sys
json.load(sys.stdin)
from hermes_cli.config import DEFAULT_CONFIG
print(json.dumps(DEFAULT_CONFIG))
"""


def order(tree):
    if isinstance(tree, dict):
        return [(k, order(v)) for k, v in tree.items()]
    if isinstance(tree, list):
        return [order(v) for v in tree]
    return tree


@requires_baseline
def test_defaults_match_the_baseline_key_for_key():
    theirs = run_baseline(BASELINE_DEFAULTS, None)
    ours = json.loads(json.dumps(schema.defaults()))
    assert order(ours) == order(theirs)
