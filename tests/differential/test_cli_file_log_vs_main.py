"""A `hermes` command's log files, run by both executables on generated homes.

Every subcommand logs to `<home>/logs` (`main`'s `hermes_logging.setup_logging` at hermes_cli/main.py import):
agent.log and errors.log for a terminal command, gui.log too for the commands that serve the desktop. A config
warning raised while the command reads config.yaml reaches errors.log (and, read before any handler exists, the
terminal). Compared: the files `logs/` holds (none here when nothing was logged), errors.log's records as level
and message (logger names are module paths and differ), stdout and stderr.
"""

import re
from pathlib import Path

import pytest
from cli_pair import run
from main_tree import requires_main

pytestmark = requires_main

VERSION = "_config_version: 57\n"   # current on both sides: no migration step logs on start
RECORD = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} (\w+) [\w.]+: (.*)$")

CASES = {
    "clean": (VERSION, ["config", "path"]),
    "unset-env-ref": (VERSION + 'model:\n  default: "${env:HERMES_TEST_UNSET_REF}"\n', ["config", "path"]),
    "secret-source-ref": (VERSION + 'model:\n  default: "${vault:model_name}"\n', ["config", "path"]),
    # A command that reads config.yaml itself as well: the warning is written once, as main's.
    "unset-env-ref-curator": (VERSION + 'model:\n  default: "${env:HERMES_TEST_UNSET_REF}"\n', ["curator", "status"]),
}


def _side(tmp_path: Path, side: str, config: str, argv: list[str]) -> tuple[object, list[str], list[tuple]]:
    root = tmp_path / side
    (root / "h").mkdir(parents=True)
    (root / "h" / "config.yaml").write_text(config)
    ran = run(side, argv, root)
    logs = root / "h" / "logs"
    files = sorted(path.name for path in logs.iterdir() if path.is_file()) if logs.is_dir() else []
    errors = logs / "errors.log"
    records = [(match[1], match[2]) for line in (errors.read_text().splitlines() if errors.exists() else [])
               if (match := RECORD.match(line))]
    return ran, files, records


def _intended(text: str) -> str:
    """main's unset-ref warning names `~/.hermes/.env` for every profile; this tree says `.env` (the profile's
    own, the rule tests/differential/test_cli_config_vs_main.py `intended` holds)."""
    return text.replace("(check ~/.hermes/.env)", "(check .env)")


@pytest.mark.parametrize("case", list(CASES))
def test_log_files_match_main(tmp_path: Path, case: str) -> None:
    config, argv = CASES[case]
    main_ran, main_files, main_records = _side(tmp_path, "main", config, argv)
    new_ran, new_files, new_records = _side(tmp_path, "new", config, argv)
    # A file is made by its first record here; main leaves both, empty, in every home (REASONS.md).
    assert main_files == ["agent.log", "errors.log"] and new_files == (main_files if main_records else [])
    assert new_records == [(level, _intended(message)) for level, message in main_records]
    assert new_ran.code == main_ran.code and new_ran.out == main_ran.out
    # main reads config.yaml twice before its handler exists and says each warning twice; this tree once.
    assert sorted(set(new_ran.err.splitlines())) == sorted(set(_intended(main_ran.err).splitlines()))
