"""The secret sources' start-up report, differential: with a source switched on, `main` prints what each source
applied, each failure with its next step, warnings and conflicts on stderr before the command's own output, once
per process (hermes_cli/env_loader.py `_apply_secret_sources`). The same home under `main` (b.sh) and this build,
`hermes config path` (a command that reads nothing else), with a stand-in `bws` and `op` on PATH that answer from a
JSON file and log every run.

Compared: exit status, stdout, stderr exactly, and how many times each side ran each helper (`cache_ttl_seconds: 0`,
so no cache hides a second pull). `--version` prints no report on either side.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import environment, hermes, launcher, requires_main
from pty_pair import stop_daemons

pytestmark = [requires_main, pytest.mark.platforms("posix")]
NEW = Path(sys.executable).parent / "hermes"
PROJECT = "0d5b2bd6-1c2f-4d73-9b1e-3a4c5d6e7f80"
# GIT_ALLOW_PROTOCOL=file: `main`'s `--version` checks for updates with `git fetch` over https, whose remote helper
# could outlive the run (a process left on the test's home); refused at once, it prints nothing either way.
TERMINAL = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "GIT_ALLOW_PROTOCOL": "file"}
BWS = """#!/usr/bin/env python3
import json, os, sys
root = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(root, "runs.log"), "a") as log:
    log.write("bws\\n")
answer = json.load(open(os.path.join(root, "vault.json")))
if answer.get("bws_error"):
    sys.stderr.write(answer["bws_error"])
    sys.exit(1)
print(json.dumps([{"key": k, "value": v} for k, v in answer["bws"].items()]))
"""
OP = """#!/usr/bin/env python3
import json, os, sys
root = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(root, "runs.log"), "a") as log:
    log.write("op\\n")
answer = json.load(open(os.path.join(root, "vault.json")))
print(answer["op"][sys.argv[-1]])
"""
BITWARDEN = f"  bitwarden:\n    enabled: true\n    project_id: {PROJECT}\n    cache_ttl_seconds: 0\n"
ONEPASSWORD = "  onepassword:\n    enabled: true\n    cache_ttl_seconds: 0\n    env:\n"
TOKEN = "BWS_ACCESS_TOKEN=0.machine-token\n"
# main's `command` source: the user's own helper (tools/helper under HOME, which is the side's folder on both sides).
COMMAND = "  command:\n    enabled: true\n    command: $HOME/tools/helper\n"
HELPER = "#!/bin/sh\n{}\n"


def _run(main: bool, tmp: Path, vault: dict[str, object], config: str, dotenv: str,
         args: tuple[str, ...] = ("config", "path")) -> tuple[int, str, str, list[str]]:
    side = tmp / ("main" if main else "new")
    home, tools = side / "home", side / "tools"
    if not home.is_dir():
        home.mkdir(parents=True)
        tools.mkdir()
        for name, text in (("bws", BWS), ("op", OP), ("helper", str(vault.get("helper", "")))):
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
        (home / "config.yaml").write_text("model:\n  default: some-model\nsecrets:\n" + config)
        (home / ".env").write_text(dotenv)
    (tools / "vault.json").write_text(json.dumps(vault))
    (tools / "runs.log").write_text("")
    if main:
        argv = [str(launcher()), "/usr/bin/env", f"PATH={tools}:{environment()['PATH']}", f"HOME={side}",
                *(f"{k}={v}" for k, v in TERMINAL.items()), str(hermes()), *args]
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"BENCH_HOME": str(home)}
    else:
        argv = [str(NEW), *args]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "OP_", "BWS_"))} | TERMINAL | {
            "HERMES_HOME": str(home), "HOME": str(side), "PATH": f"{tools}:{os.environ['PATH']}"}
    done = subprocess.run(argv, env=env, cwd=side, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=180, check=False)
    if main:
        stop_daemons(side)  # main may start its default-plugin installer in the background
    stdout = done.stdout.replace(str(side), "<side>")
    return done.returncode, stdout, done.stderr, (tools / "runs.log").read_text().splitlines()


CASES = {
    "applied": ({"bws": {"OPENAI_API_KEY": "sk-bulk", "OTHER_KEY": "x"}, "op": {"op://ai/one/key": "sk-one"}},
                BITWARDEN + ONEPASSWORD + "      ANTHROPIC_API_KEY: op://ai/one/key\n", TOKEN),
    "one-secret-and-a-conflict": ({"bws": {"OPENAI_API_KEY": "sk-bulk"}, "op": {"op://ai/one/key": "sk-mapped"}},
                                  BITWARDEN + ONEPASSWORD + "      OPENAI_API_KEY: op://ai/one/key\n", TOKEN),
    "token-rejected": ({"bws": {}, "bws_error": "Error:\n   0: Unauthorized\n"}, BITWARDEN, TOKEN),
    "token-rejected-by-status": ({"bws": {}, "bws_error": 'Error:\n   0: [400 Bad Request] {"error":"invalid_client"}\n'
                                                           "\nLocation:\n    crates/bws/src/main.rs:12\n"},
                                 BITWARDEN, TOKEN),
    "unavailable-with-a-401-in-its-request-id": ({"bws": {}, "bws_error": 'Error:\n   0: [503 Service Unavailable] '
                                                  '{"request_id":"abc-401-def"}\n'}, BITWARDEN, TOKEN),
    "not-configured": ({"bws": {}}, BITWARDEN, ""),
    "command-applied": ({"helper": HELPER.format("printf 'A_KEY=one\\n# a note\\nB_KEY=\\'two words\\'\\n"
                                                 "C_REF=${A_KEY}\\nnot an assignment\\n1BAD=x\\n'")}, COMMAND, ""),
    "command-keeps-dotenv": ({"helper": HELPER.format("echo A_KEY=from-helper; echo B_KEY=new")}, COMMAND,
                             "A_KEY=from-dotenv\n"),   # override_existing defaults false here: only B_KEY applies
    "command-fails": ({"helper": HELPER.format("echo oops >&2; exit 3")}, COMMAND, ""),
    "command-empty": ({}, "  command:\n    enabled: true\n", ""),
    "command-not-a-map": ({"helper": HELPER.format("echo hello")}, COMMAND, ""),
    "command-too-slow": ({"helper": HELPER.format("sleep 5")}, COMMAND + "    helper_timeout_seconds: 0.3\n", ""),
    "plaintext-endpoint": ({"bws": {"A_KEY": "x"}}, BITWARDEN + "    server_url: http://vault.example.com\n", TOKEN),
    "endpoint-with-credentials": ({"bws": {"A_KEY": "x"}},
                                  BITWARDEN + "    server_url: https://me:pw@vault.example.com\n", TOKEN),
    "inherited-endpoint-dropped": ({"bws": {"A_KEY": "x"}}, BITWARDEN,
                                   TOKEN + "BWS_SERVER_URL=ftp://vault.example.com\n"),
    "project-missing": ({"bws": {}}, "  bitwarden:\n    enabled: true\n    cache_ttl_seconds: 0\n", TOKEN),
    "op-map-empty": ({"op": {}}, "  onepassword:\n    enabled: true\n", ""),
    "op-bad-names": ({"op": {"op://ai/one/key": "sk-one"}},
                     ONEPASSWORD + "      1BAD: op://ai/one/key\n      GOOD: not-a-reference\n", ""),
}


@pytest.mark.parametrize("case", CASES)
def test_the_start_up_report_reads_as_mains(tmp_path: Path, case: str) -> None:
    vault, config, dotenv = CASES[case]
    theirs, ours = (_run(main, tmp_path, vault, config, dotenv) for main in (True, False))
    assert ours == theirs, (theirs, ours)
    assert ours[2], "the case printed no report"


def test_version_prints_no_report(tmp_path: Path) -> None:
    vault, config, dotenv = CASES["applied"]
    theirs, ours = (_run(main, tmp_path, vault, config, dotenv, ("--version",)) for main in (True, False))
    assert theirs[2] == ours[2] == "" and theirs[3] == ours[3] == []


def test_the_report_comes_first_whatever_the_arguments(tmp_path: Path) -> None:
    """`main` applies the sources while it imports, before it reads the arguments: its help, a usage error and a run
    whose config.yaml `--ignore-user-config` leaves unread all start with the same report."""
    vault, config, dotenv = CASES["not-configured"]
    report = _run(False, tmp_path / "report", vault, config, dotenv)[2]
    assert report.startswith("  Bitwarden Secrets Manager: secrets.bitwarden.enabled is true but BWS_ACCESS_TOKEN")
    for args in (("--help",), ("secrets", "nosuch"), ("--ignore-user-config", "config", "path")):
        theirs, ours = (_run(main, tmp_path / "-".join(args), vault, config, dotenv, args) for main in (True, False))
        assert theirs[2].startswith(report) and ours[2].startswith(report), (args, theirs[2], ours[2])
        if args[0] == "--ignore-user-config":
            assert ours == theirs, (theirs, ours)


def test_a_source_name_this_build_does_not_have_is_named(tmp_path: Path) -> None:
    """`secrets.sources` naming a source that is not here (a previous-API plugin's `register_secret_source`, which
    never loads in this build, or a typo) gets `main`'s warning before the report, then the other sources apply.
    `main` prints that warning twice (its two passes over the order); this build once: main's lines are compared
    with the repeat removed, everything else exactly. Non-text entries are skipped silently on both sides."""
    config = "  sources: [myvault, 7, command, other]\n" + COMMAND
    vault = {"helper": HELPER.format("echo A_KEY=one")}
    theirs, ours = (_run(main, tmp_path, vault, config, "") for main in (True, False))
    warning = "secrets.sources names unknown source(s): myvault, other (known: bitwarden, onepassword, command)\n"
    assert theirs[2] == warning * 2 + "  Command helper: applied 1 secret\n", theirs
    assert ours == (theirs[0], theirs[1], theirs[2].replace(warning * 2, warning), theirs[3]), (theirs, ours)
    nothing_on = _run(False, tmp_path / "off", vault, "  sources: [myvault]\n", "")
    assert nothing_on[2] == "" == _run(True, tmp_path / "off", vault, "  sources: [myvault]\n", "")[2]
