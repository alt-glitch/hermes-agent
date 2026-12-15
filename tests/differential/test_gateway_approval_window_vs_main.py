"""An approval card's time limit in `main`'s words (`approval/context.py` `format_approval_window`), for the
`approvals.timeout` values a user sets: the rewrite's `hermes.gateway.texts.approval_window` against main's."""

import pytest
from baseline import requires_baseline, run_baseline

from hermes.core.i18n import Strings
from hermes.gateway import texts

pytestmark = requires_baseline

SECONDS = [1, 2, 30, 59, 60, 61, 90, 119, 120, 300, 600, 3599, 3600, 3660, 5400, 7200, 86400, 90000]

MAIN = """
import json, sys
from approval.context import format_approval_window
print(json.dumps([format_approval_window(s) for s in json.load(sys.stdin)]))
"""


@pytest.mark.parametrize("language", ["en", "de"])
def test_every_window_reads_as_mains(language: str) -> None:
    theirs = run_baseline(f"import os; os.environ['HERMES_LANGUAGE'] = {language!r}\n" + MAIN, SECONDS)
    assert [texts.approval_window(s, Strings(language)) for s in SECONDS] == theirs
