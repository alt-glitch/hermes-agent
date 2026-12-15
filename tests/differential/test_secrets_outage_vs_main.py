"""Bitwarden when it cannot be reached, differential: `main` (b.sh) and this build on homes of their own, `hermes config
path` with a stand-in `bws` that plays a script of answers (one per `secret list`) and logs every run.

`main`'s rules (agent/secret_sources/bitwarden.py fetch_bitwarden_secrets): a rate-limited pull is tried again, up to
twice, after the wait the server names; when a pull fails on the network, a timeout or a rate limit, the last good
pull stands in (the plain cache at any age when `cache_ttl_seconds` > 0, or the sealed one up to
`encrypted_cache.max_stale_seconds` old) and the report says so; an auth failure never falls back. With the encrypted
cache on no value rests in the clear, and a sealed file `main` wrote serves this build after an upgrade.

Compared per run: exit status, stdout, stderr (the start-up report; a stale pull's age only as present), and the
helper runs; then which cache files each home holds. Between runs the plain cache is aged an hour, as time would.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import environment, hermes, launcher, requires_main
from pty_pair import stop_daemons

pytestmark = [requires_main, pytest.mark.platforms("posix")]
NEW = Path(sys.executable).parent / "hermes"
PROJECT = "0d5b2bd6-1c2f-4d73-9b1e-3a4c5d6e7f80"
TERMINAL = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb"}
BWS = """#!/usr/bin/env python3
import json, os, sys
root = os.path.dirname(os.path.abspath(__file__))
script = json.load(open(os.path.join(root, "script.json")))
runs = os.path.join(root, "runs.log")
n = len(open(runs).read().splitlines()) if os.path.exists(runs) else 0
with open(runs, "a") as log:
    log.write("bws " + " ".join(sys.argv[1:3]) + "\\n")
answer = script[min(n, len(script) - 1)]
if "error" in answer:
    sys.stderr.write(answer["error"])
    sys.exit(1)
print(json.dumps([{"key": k, "value": v} for k, v in answer["ok"].items()]))
"""
GOOD = {"ok": {"OPENAI_API_KEY": "sk-good"}}
DOWN = {"error": "Error:\n   0: error sending request for url (https://api.bitwarden.com/): dns error\n"}
BUSY = {"error": 'Error:\n   0: [429 Too Many Requests] {"message":"Slow down. Try again in 0s"}\n'}
REVOKED = {"error": 'Error:\n   0: [401 Unauthorized] {"error":"invalid_client"}\n'}
BITWARDEN = f"secrets:\n  bitwarden:\n    enabled: true\n    project_id: {PROJECT}\n"
SEALED = "    cache_ttl_seconds: 0\n    encrypted_cache:\n      enabled: true\n      max_stale_seconds: {}\n"


def _side(tmp: Path, name: str, config: str) -> Path:
    side = tmp / name
    (side / "home").mkdir(parents=True)
    (side / "tools").mkdir()
    (side / "tools" / "bws").write_text(BWS)
    (side / "tools" / "bws").chmod(0o755)
    (side / "home" / "config.yaml").write_text("model:\n  default: some-model\n" + config)
    (side / "home" / ".env").write_text("BWS_ACCESS_TOKEN=0.machine-token\n")
    return side


def _run(main: bool, side: Path, script: list[dict]) -> tuple[int, str, str, list[str]]:
    home, tools = side / "home", side / "tools"
    (tools / "script.json").write_text(json.dumps(script))
    (tools / "runs.log").write_text("")
    if main:
        argv = [str(launcher()), "/usr/bin/env", f"PATH={tools}:{environment()['PATH']}", f"HOME={side}",
                *(f"{k}={v}" for k, v in TERMINAL.items()), str(hermes()), "config", "path"]
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"BENCH_HOME": str(home)}
    else:
        argv = [str(NEW), "config", "path"]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "BWS_"))} | TERMINAL | {
            "HERMES_HOME": str(home), "HOME": str(side), "PATH": f"{tools}:{os.environ['PATH']}"}
    done = subprocess.run(argv, env=env, cwd=side, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=180, check=False)
    if main:
        stop_daemons(side)  # main may start its default-plugin installer in the background
    stderr = re.sub(r"\((\d+)s old\)", "(<age>s old)", done.stderr)
    runs = (tools / "runs.log").read_text().splitlines()
    return done.returncode, done.stdout.replace(str(side), "<side>"), stderr, runs


def _age(side: Path) -> None:
    cache = side / "home" / "bws_cache.json"
    if cache.is_file():
        entry = json.loads(cache.read_text())
        cache.write_text(json.dumps({**entry, "fetched_at": entry["fetched_at"] - 3600}))


def _caches(side: Path) -> list[str]:
    return sorted(p.name for p in (side / "home").glob("bws_cache*.json"))


CASES = {
    # the config under secrets.bitwarden, and one script of secret-list answers per run
    "plain-cache-stands-in": ("    cache_ttl_seconds: 300\n", [[GOOD], [DOWN]]),
    "no-cache-no-fallback": ("    cache_ttl_seconds: 0\n", [[GOOD], [DOWN]]),
    "auth-never-falls-back": ("    cache_ttl_seconds: 300\n", [[GOOD], [REVOKED]]),
    "rate-limit-retried": ("    cache_ttl_seconds: 0\n", [[BUSY, GOOD]]),
    "rate-limit-exhausted-falls-back": ("    cache_ttl_seconds: 300\n", [[GOOD], [BUSY]]),
    "sealed-stands-in": (SEALED.format(3600), [[GOOD], [DOWN]]),
    "sealed-too-old": (SEALED.format(0), [[GOOD], [DOWN]]),
}


@pytest.mark.parametrize("case", CASES)
def test_an_outage_reads_as_mains(tmp_path: Path, case: str) -> None:
    config, runs = CASES[case]
    sides = {main: _side(tmp_path, "main" if main else "ours", BITWARDEN + config) for main in (True, False)}
    for script in runs:
        for side in sides.values():
            _age(side)
        theirs, ours = (_run(main, sides[main], script) for main in (True, False))
        assert ours == theirs, (script, theirs, ours)
    assert _caches(sides[False]) == _caches(sides[True])


def test_a_sealed_cache_main_wrote_serves_this_build(tmp_path: Path) -> None:
    theirs = _side(tmp_path, "main", BITWARDEN + SEALED.format(3600))
    ours = _side(tmp_path, "ours", BITWARDEN + SEALED.format(3600))
    _run(True, theirs, [GOOD])
    assert _caches(theirs) == ["bws_cache.enc.json"]
    shutil.copy2(theirs / "home" / "bws_cache.enc.json", ours / "home" / "bws_cache.enc.json")
    code, _out, err, _runs = _run(False, ours, [DOWN])
    assert code == 0 and "falling back to stale ENCRYPTED disk cache" in err and "applied 1 secret" in err, err
