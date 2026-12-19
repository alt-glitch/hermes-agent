"""Harness 40: the card that asks a person to let an untrusted MCP server's tool run shows its arguments as `main` does
(tools/mcp/policy.py `_format_trust_gate_arguments`, 2b6f15b4a1): a value stored under a secret-bearing name or a
secret header name is masked, a secret's own shape is redacted wherever it sits, control and format characters are
spelled out, and the text is cut at 1,200 characters with main's marker. Before, the card showed the arguments as
the model sent them, secrets and hidden characters included, cut at 2,000. Compared with `main`'s own function."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from tests.differential import oneshot

from hermes.tools.mcp.calls import shown_arguments

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CHECKOUT = Path(os.environ.get("HERMES_MAIN", "/home/dev/workspaces/_refs/hermes-baseline"))
MAIN = """
import json, sys
sys.path.insert(0, sys.argv[1])
from tools.mcp.policy import _format_trust_gate_arguments
print(json.dumps([_format_trust_gate_arguments(case) for case in json.loads(sys.stdin.read())]))
"""
# Token-shaped values are joined from parts so no file holds one whole (push protection).
CASES = [
    {"query": "weather in Paris", "limit": 3},
    {"api_key": "sk-" + "live-0123456789abcdefABCDEF", "password": "", "token": None, "x-api-key": "abc123def456"},
    {"headers": {"Authorization": "Bearer " + "ghp_" + "0123456789abcdefghijklmnopqrstuvwxyzAB", "Accept": "*/*"}},
    {"body": "deploy with OPENAI_API_KEY=sk-" + "proj-" + "abcdefghijklmnopqrstuvwxyz0123456789 now"},
    {"note": "hidden​zero‮width\x07bell\ttab\nnewline"},
    {"items": [{"secret": "s3cr3t-value"}, {"name": "kept"}], "nested": {"client_secret": "abc", "id": 7}},
    {"text": "x" * 5000},
    {"many": ["word " * 40 for _ in range(12)]},
]


def test_the_trust_card_shows_mains_arguments(tmp_path: Path) -> None:
    script = tmp_path / "main_card.py"
    script.write_text(MAIN)
    done = subprocess.run([str(oneshot.BSH), str(oneshot.MAIN_BIN.parent / "python"), str(script), str(CHECKOUT)],
                          input=json.dumps(CASES), env=dict(os.environ, BENCH_HOME=str(tmp_path)),
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    theirs = json.loads(done.stdout.strip().splitlines()[-1])
    ours = [shown_arguments(case) for case in CASES]
    for case, mine, main in zip(CASES, ours, theirs, strict=True):
        assert mine == main, case
