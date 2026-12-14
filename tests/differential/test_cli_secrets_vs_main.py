"""`hermes secrets ...`, differential: the same steps in a home of each side's own, `main` under b.sh and this build.

Compared after every step: exit status, stdout and stderr exactly (Rich at 100 columns, no colour) and the
`secrets:` block of config.yaml as YAML values (`main` rewrites the whole file, this build edits it in place).
`main`'s hermes_cli/secrets_cli.py, onepassword_secrets_cli.py and _secrets_common.py.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import environment, hermes, launcher, requires_main
from pty_pair import stop_daemons

from hermes.core.config.yaml import parse

pytestmark = [requires_main, pytest.mark.platforms("posix")]
NEW = Path(sys.executable).parent / "hermes"
TERMINAL = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb"}


def _run(main: bool, tmp: Path, args: list[str]) -> tuple[int, str, str, object]:
    side = tmp / ("main" if main else "new")
    home = side / "home"
    if main:
        argv = [str(launcher()), "/usr/bin/env", f"PATH={environment()['PATH']}", f"HOME={side}",
                *(f"{k}={v}" for k, v in TERMINAL.items()), str(hermes()), *args]
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"BENCH_HOME": str(home)}
    else:
        argv = [str(NEW), *args]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "OP_", "BWS_"))} | TERMINAL | {
            "HERMES_HOME": str(home), "HOME": str(side)}
    done = subprocess.run(argv, env=env, cwd=side, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=180, check=False)
    if main:
        stop_daemons(side)  # main may start its default-plugin installer in the background
    config = parse((home / "config.yaml").read_text()) if (home / "config.yaml").is_file() else None
    return done.returncode, done.stdout, done.stderr, (config or {}).get("secrets")


STEPS = [
    ["secrets", "onepassword", "set", "OPENAI_API_KEY", "  op://Private/OpenAI/api key  "],
    ["secrets", "op", "set", "ANTHROPIC_API_KEY", "op://Work/Claude/credential"],
    ["secrets", "onepassword", "set", "1BAD", "op://x/y/z"],
    ["secrets", "onepassword", "set", "GOOD", "vault/item/field"],
    ["secrets", "onepassword", "set", "MARKUP", "op://v/[bold]x[/bold]/f"],
    ["secrets", "onepassword", "remove", "NOT_MAPPED"],
    ["secrets", "1password", "remove", "OPENAI_API_KEY"],
    ["secrets", "onepassword", "disable"],
    ["secrets", "onepassword", "set", "LATER", "op://v/i/f"],
    ["secrets", "bitwarden", "disable"],
    ["secrets", "bw", "disable"],
]
def test_mapping_and_disabling_the_sources_reads_and_writes_as_main(tmp_path: Path) -> None:
    """From a file with no source switched on (an enabled one adds the start-up report on stderr:
    test_cli_secrets_report_vs_main.py)."""
    for side in ("main", "new"):
        (tmp_path / side / "home").mkdir(parents=True)
        (tmp_path / side / "home" / "config.yaml").write_text("model:\n  default: some-model\n")
    for step in STEPS:
        theirs, ours = _run(True, tmp_path, step), _run(False, tmp_path, step)
        assert ours == theirs, (step, theirs, ours)
    assert ours[3]["onepassword"]["env"] == {"ANTHROPIC_API_KEY": "op://Work/Claude/credential",
                                             "MARKUP": "op://v/[bold]x[/bold]/f", "LATER": "op://v/i/f"}


@pytest.mark.parametrize("section", ["bitwarden", "onepassword"])
def test_disabling_a_source_that_is_on_writes_enabled_false_as_main(tmp_path: Path, section: str) -> None:
    """Where the file turned the source on, disable writes `enabled: false` and keeps the rest of the block; stderr
    starts with the start-up report of the source that was still on (no token, no project), as `main`'s."""
    start = f"model:\n  default: some-model\nsecrets:\n  {section}:\n    enabled: true\n    cache_ttl_seconds: 0\n"
    for side in ("main", "new"):
        (tmp_path / side / "home").mkdir(parents=True)
        (tmp_path / side / "home" / "config.yaml").write_text(start)
    theirs, ours = (_run(main, tmp_path, ["secrets", section, "disable"]) for main in (True, False))
    assert ours == theirs, (theirs, ours)
    assert ours[2].startswith(("  1Password: ", "  Bitwarden Secrets Manager: "))
    assert ours[3] == {section: {"enabled": False, "cache_ttl_seconds": 0}}
