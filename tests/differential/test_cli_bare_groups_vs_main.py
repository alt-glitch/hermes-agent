"""Command groups typed without a subcommand, run by both executables on a fresh home: `hermes kanban` (its help
page), `hermes kanban boards` (the board list), `hermes skills snapshot` and `hermes skills tap` (main's usage line),
`hermes browser` (its help page, exit 2), `hermes codex-runtime` (its help page) and `hermes security` (the audit
with its defaults; OSV.dev unreachable here, so both report the failed query). stdout, stderr and the exit code
must be equal."""

import re

import pytest
from cli_pair import Ran, run
from main_tree import requires_main

pytestmark = requires_main

GROUPS = (["kanban"], ["kanban", "boards"], ["skills", "snapshot"], ["skills", "tap"], ["browser"],
          ["codex-runtime"])


@pytest.mark.parametrize("argv", GROUPS, ids=[" ".join(g) for g in GROUPS])
def test_bare_group_matches_main(tmp_path, argv: list[str]) -> None:
    assert run("new", argv, tmp_path / "new") == run("main", argv, tmp_path / "main")


def _query_detail(ran: Ran) -> Ran:
    """The transport's own words after `OSV batch query failed` (urllib's on main, httpx's here)."""
    return ran._replace(out=re.sub(r"OSV batch query failed.*", "OSV batch query failed", ran.out),
                        err=re.sub(r"OSV batch query failed.*", "OSV batch query failed", ran.err))


def test_bare_security_runs_the_default_audit(tmp_path) -> None:
    unreachable = {"HTTPS_PROXY": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9"}
    ours = _query_detail(run("new", ["security"], tmp_path / "new", unreachable))
    assert ours == _query_detail(run("main", ["security"], tmp_path / "main", unreachable))
    assert ours.code == 2
