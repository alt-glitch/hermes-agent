"""`hermes secrets bitwarden|onepassword status|sync`, differential: the same home under `main` (b.sh) and this build,
with a stand-in `bws` and `op` on PATH that answer from a JSON file (`--version`, `project list`, `secret list`,
`whoami`, `read`).

Compared: exit status, stdout and stderr exactly (Rich at 100 columns, no colour; each side's own folder written as
`<side>`), and which helper commands each side ran. `main`'s hermes_cli/secrets_cli.py and
onepassword_secrets_cli.py.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import environment, hermes, launcher, requires_main
from pty_pair import stop_daemons

from hermes.core.config.env import EnvFile
from hermes.core.config.yaml import parse

pytestmark = [requires_main, pytest.mark.platforms("posix")]
NEW = Path(sys.executable).parent / "hermes"
PROJECT = "0d5b2bd6-1c2f-4d73-9b1e-3a4c5d6e7f80"
TERMINAL = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb"}
BWS = """#!/usr/bin/env python3
import json, os, sys
root = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(root, "runs.log"), "a") as log:
    log.write("bws " + " ".join(sys.argv[1:3]) + " url=" + os.environ.get("BWS_SERVER_URL", "") + "\\n")
answer = json.load(open(os.path.join(root, "vault.json")))
if sys.argv[1:2] == ["--version"]:
    print("bws 1.0.0")
elif sys.argv[1:3] == ["project", "list"]:
    if answer.get("projects_error"):
        sys.stderr.write(answer["projects_error"])
        sys.exit(1)
    print(json.dumps(answer.get("projects", [])))
else:
    if answer.get("bws_error"):
        sys.stderr.write(answer["bws_error"])
        sys.exit(1)
    print(json.dumps([{"key": k, "value": v} for k, v in answer.get("bws", {}).items()]))
"""
OP = """#!/usr/bin/env python3
import json, os, sys
root = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(root, "runs.log"), "a") as log:
    log.write("op " + sys.argv[1] + "\\n")
answer = json.load(open(os.path.join(root, "vault.json")))
if sys.argv[1] == "--version":
    print("2.30.0")
elif sys.argv[1] == "whoami":
    if not answer.get("whoami"):
        sys.stderr.write("[ERROR] 2026/12/14 10:00:00 account is not signed in\\n")
        sys.exit(1)
    print(answer["whoami"])
else:
    ref = sys.argv[-1]
    if ref not in answer.get("op", {}):
        sys.stderr.write(f"[ERROR] 2026/12/14 10:00:00 could not read secret {ref!r}: item not found\\n")
        sys.exit(1)
    print(answer["op"][ref])
"""
BITWARDEN = f"  bitwarden:\n    enabled: true\n    project_id: {PROJECT}\n    cache_ttl_seconds: 0\n"
ONEPASSWORD = "  onepassword:\n    enabled: true\n    cache_ttl_seconds: 0\n"


def _run(main: bool, tmp: Path, vault: dict[str, object], config: str, dotenv: str,
         args: list[str], *, fresh: bool = True) -> tuple[int, str, str, list[str]]:
    """One side's run, left in `<tmp>/main` or `<tmp>/ours`. Both run at the same path (`<tmp>/side`, renamed after
    the run): Rich wraps and cuts a long path where the column falls, so only an equal path prints alike."""
    kept, side = tmp / ("main" if main else "ours"), tmp / "side"
    if kept.exists():
        kept.rename(side)
    try:
        return _run_at(main, side, vault, config, dotenv, args, fresh=fresh)
    finally:
        side.rename(kept)


def _run_at(main: bool, side: Path, vault: dict[str, object], config: str, dotenv: str,
            args: list[str], *, fresh: bool) -> tuple[int, str, str, list[str]]:
    home, tools = side / "home", side / "tools"
    home.mkdir(parents=True, exist_ok=not fresh)
    tools.mkdir()
    for name, text in (("bws", BWS), ("op", OP)):
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    (tools / "vault.json").write_text(json.dumps(vault))
    (tools / "runs.log").write_text("")
    (home / "config.yaml").write_text("model:\n  default: some-model\n" + (f"secrets:\n{config}" if config else ""))
    (home / ".env").write_text(dotenv)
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
    runs = sorted(set((tools / "runs.log").read_text().splitlines()))
    return done.returncode, done.stdout, done.stderr, runs


TOKEN = "BWS_ACCESS_TOKEN=0.machine-token\n"
CASES = {
    "bw-status-off": ({}, "", "", ["secrets", "bitwarden", "status"]),
    "bw-status-passes": ({"projects": [{"id": PROJECT, "name": "p"}], "bws": {}}, BITWARDEN, TOKEN,
                         ["secrets", "bitwarden", "status"]),
    "bw-status-other-region": ({"projects_error": 'Error:\n   0: [400 Bad Request] {"error":"invalid_client"}\n',
                                "bws": {}}, BITWARDEN, "BWS_ACCESS_TOKEN=not-a-bsm-token\n",
                               ["secrets", "bitwarden", "status"]),
    "bw-status-no-token": ({"bws": {}}, BITWARDEN, "", ["secrets", "bw", "status"]),
    "bw-status-inherited-endpoint-dropped": ({"projects": [{"id": PROJECT, "name": "p"}], "bws": {}}, BITWARDEN,
                                             TOKEN + "BWS_SERVER_URL=http://vault.attacker.example\n",
                                             ["secrets", "bitwarden", "status"]),
    "bw-status-eu": ({"projects": [{"id": PROJECT, "name": "p"}], "bws": {}},
                     BITWARDEN + "    server_url: https://vault.bitwarden.eu\n", TOKEN,
                     ["secrets", "bitwarden", "status"]),
    "bw-sync-plaintext-endpoint": ({"bws": {"A_KEY": "x"}}, BITWARDEN + "    server_url: http://vault.example.com\n",
                                   TOKEN, ["secrets", "bitwarden", "sync"]),
    "bw-sync-dry-run": ({"bws": {"OPENAI_API_KEY": "sk-new", "FRESH_KEY": "x", "BWS_ACCESS_TOKEN": "0.other",
                                 "HERMES_HOME": "/elsewhere"}},
                        BITWARDEN, TOKEN + "OPENAI_API_KEY=sk-old\n", ["secrets", "bitwarden", "sync"]),
    "bw-sync-kept": ({"bws": {"OPENAI_API_KEY": "sk-new", "FRESH_KEY": "x"}},
                     BITWARDEN + "    override_existing: false\n", TOKEN + "OPENAI_API_KEY=sk-old\n",
                     ["secrets", "bitwarden", "sync", "--apply"]),
    "bw-sync-preserved": ({"bws": {"OPENAI_API_KEY": "sk-new", "FRESH_KEY": "x"}},
                          "  preserve_existing: [OPENAI_API_KEY]\n" + BITWARDEN, TOKEN + "OPENAI_API_KEY=sk-old\n",
                          ["secrets", "bitwarden", "sync", "--apply"]),
    "bw-sync-off": ({}, "", "", ["secrets", "bitwarden", "sync"]),
    "bw-sync-no-project": ({}, "  bitwarden:\n    enabled: true\n", TOKEN, ["secrets", "bitwarden", "sync"]),
    "op-status-off": ({}, "", "", ["secrets", "onepassword", "status"]),
    "op-status-session": ({"whoami": "URL: https://my.1password.com\nEmail: ana@example.com"},
                          ONEPASSWORD + "    env:\n      OPENAI_API_KEY: op://ai/openai/key\n", "",
                          ["secrets", "op", "status"]),
    "op-status-signed-out": ({}, ONEPASSWORD, "", ["secrets", "onepassword", "status"]),
    "op-status-pinned-missing": ({}, ONEPASSWORD + "    binary_path: /nowhere/op\n", "",
                                 ["secrets", "onepassword", "status"]),
    "op-sync-dry-run": ({"op": {"op://ai/openai/key": "sk-new"}},
                        "  preserve_existing: [KEPT_KEY]\n" + ONEPASSWORD
                        + "    env:\n      OPENAI_API_KEY: op://ai/openai/key\n      MISSING_KEY: op://ai/missing/key\n"
                        "      KEPT_KEY: op://ai/kept/key\n      1BAD: op://ai/openai/key\n",
                        "OPENAI_API_KEY=sk-old\nKEPT_KEY=mine\n", ["secrets", "onepassword", "sync"]),
    "op-sync-apply": ({"op": {"op://ai/openai/key": "sk-new"}},
                      ONEPASSWORD + "    override_existing: false\n    env:\n      OPENAI_API_KEY: op://ai/openai/key\n"
                      "      OTHER_KEY: op://ai/openai/key\n", "OPENAI_API_KEY=sk-old\n",
                      ["secrets", "onepassword", "sync", "--apply"]),
    "op-sync-no-op": ({}, ONEPASSWORD + "    binary_path: /nowhere/op\n    env:\n      A_KEY: op://a/b/c\n", "",
                      ["secrets", "onepassword", "sync"]),
    "op-sync-no-op-apply": ({}, ONEPASSWORD + "    binary_path: /nowhere/op\n    env:\n      A_KEY: op://a/b/c\n", "",
                            ["secrets", "onepassword", "sync", "--apply"]),
    "op-sync-empty": ({}, ONEPASSWORD, "", ["secrets", "onepassword", "sync"]),
}


@pytest.mark.parametrize("case", CASES)
def test_status_and_sync_read_as_mains(tmp_path: Path, case: str) -> None:
    vault, config, dotenv, args = CASES[case]
    theirs, ours = (_run(main, tmp_path, vault, config, dotenv, args) for main in (True, False))
    assert ours == theirs, (theirs, ours)


def _env_values(tmp: Path, side: str) -> dict[str, str]:
    return EnvFile.parse((tmp / side / "home" / ".env").read_bytes()).raw


TOKENS = {
    "bw-accepted": ({"projects": [{"id": PROJECT, "name": "p"}]}, BITWARDEN, TOKEN,
                    ["secrets", "bitwarden", "token", "--access-token", "0.fresh-token"]),
    "bw-project-not-visible": ({"projects": [{"id": "11111111-2222-3333-4444-555555555555", "name": "q"}]},
                               BITWARDEN, TOKEN, ["secrets", "bw", "token", "--access-token", "0.fresh-token"]),
    "bw-rejected": ({"projects_error": 'Error:\n   0: [400 Bad Request] {"error":"invalid_client"}\n'}, BITWARDEN,
                    TOKEN, ["secrets", "bitwarden", "token", "--access-token", "0.fresh-token"]),
    "bw-unchecked-off": ({}, "", "", ["secrets", "bitwarden", "token", "--no-verify", "--access-token", "pasted"]),
    "bw-no-tty": ({}, "", "", ["secrets", "bitwarden", "token"]),
    "op-accepted": ({"whoami": "Email: ana@example.com"}, ONEPASSWORD, "",
                    ["secrets", "onepassword", "token", "--token", "ops_fresh"]),
    "op-rejected": ({}, ONEPASSWORD, "", ["secrets", "onepassword", "token", "--token", "ops_fresh"]),
    "op-missing": ({}, ONEPASSWORD + "    binary_path: /nowhere/op\n", "",
                   ["secrets", "op", "token", "--token", "ops_fresh"]),
    "op-unchecked-off": ({}, "", "", ["secrets", "onepassword", "token", "--no-verify", "--token", "ops_fresh"]),
}


@pytest.mark.parametrize("case", TOKENS)
def test_token_rotation_reads_and_stores_as_mains(tmp_path: Path, case: str) -> None:
    """The new token reaches `.env` only once checked, and the old token's cached pulls go with it (main's
    rotate_token)."""
    vault, config, dotenv, args = TOKENS[case]
    for side in ("main", "ours"):
        (tmp_path / side / "home").mkdir(parents=True)
        for cache in ("bws_cache.json", "bws_cache.enc.json", "op_cache.json"):
            (tmp_path / side / "home" / cache).write_text("{}")
    theirs, ours = (_run(main, tmp_path, vault, config, dotenv, args, fresh=False) for main in (True, False))
    assert ours == theirs, (theirs, ours)
    assert _env_values(tmp_path, "ours") == _env_values(tmp_path, "main")
    caches = [sorted(p.name for p in (tmp_path / side / "home").glob("*_cache*.json")) for side in ("main", "ours")]
    assert caches[0] == caches[1], caches


SETUPS = {
    "bw-missing-flags": ({}, "", "", ["secrets", "bitwarden", "setup", "--access-token", "0.new"]),
    "bw-all-flags": ({"bws": {"OPENAI_API_KEY": "sk-new", "FRESH_KEY": "x", "BWS_ACCESS_TOKEN": "0.other"}},
                     "", "OPENAI_API_KEY=sk-old\n",
                     ["secrets", "bitwarden", "setup", "--access-token", "0.new", "--server-url",
                      "https://vault.bitwarden.eu", "--project-id", PROJECT]),
    "bw-region-from-env": ({"bws": {"A_KEY": "x"}},
                           "  bitwarden:\n    override_existing: false\n    cache_ttl_seconds: 0\n",
                           "A_KEY=mine\nBWS_SERVER_URL=https://vault.example.com\n",
                           ["secrets", "bw", "setup", "--access-token", "not-bsm", "--project-id", PROJECT]),
    "bw-plaintext-endpoint": ({}, "", "", ["secrets", "bitwarden", "setup", "--access-token", "0.new", "--server-url",
                                           "http://vault.attacker.example", "--project-id", PROJECT]),
    "bw-empty-project": ({"bws": {}}, "", "", ["secrets", "bitwarden", "setup", "--access-token", "0.new",
                                                "--server-url", "https://vault.bitwarden.com",
                                                "--project-id", PROJECT]),
    "bw-fetch-fails": ({"bws_error": "Error:\n   0: Unauthorized\n"}, "", "",
                       ["secrets", "bitwarden", "setup", "--access-token", "0.new", "--server-url",
                        "https://vault.bitwarden.com", "--project-id", PROJECT]),
    "op-token-accepted": ({"whoami": "Email: ana@example.com"}, "", "",
                          ["secrets", "onepassword", "setup", "--token", "ops_new", "--account", "my"]),
    "op-token-refused": ({}, "", "", ["secrets", "onepassword", "setup", "--token", "ops_new"]),
    "op-token-in-env": ({}, "", "OP_SERVICE_ACCOUNT_TOKEN=ops_old\n", ["secrets", "op", "setup"]),
    "op-session": ({"whoami": "Email: ana@example.com"}, ONEPASSWORD + "    env:\n      A_KEY: op://a/b/c\n", "",
                   ["secrets", "onepassword", "setup", "--token-env", "MY_OP_TOKEN"]),
    "op-signed-out": ({}, "", "", ["secrets", "onepassword", "setup"]),
    "op-pinned-missing": ({}, "", "", ["secrets", "onepassword", "setup", "--binary-path", "/nowhere/op"]),
}


@pytest.mark.parametrize("case", SETUPS)
def test_setup_without_a_terminal_reads_and_writes_as_mains(tmp_path: Path, case: str) -> None:
    """The flag-driven setup (no TTY): what it prints, the `secrets:` block it leaves in config.yaml (as YAML values:
    main rewrites the whole file, this build edits it in place) and the `.env` it leaves."""
    vault, config, dotenv, args = SETUPS[case]
    theirs, ours = (_run(main, tmp_path, vault, config, dotenv, args) for main in (True, False))
    assert ours == theirs, (theirs, ours)
    blocks = [(parse((tmp_path / side / "home" / "config.yaml").read_text()) or {}).get("secrets")
              for side in ("main", "ours")]
    assert blocks[1] == blocks[0], blocks
    assert _env_values(tmp_path, "ours") == _env_values(tmp_path, "main")
