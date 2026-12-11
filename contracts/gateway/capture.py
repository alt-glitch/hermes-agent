"""Capture main's chat `/help` (and `/help <page>`) as a gateway sends it, before platform decoration.

Run with main's interpreter in a fresh home (COMMON.md, `b.sh`):

    BENCH_HOME=<fresh dir> b.sh <main venv>/bin/python contracts/gateway/capture.py contracts/gateway

It syncs the bundled skills first, as main's gateway does when it starts, then writes `help.txt`,
`help-2.txt` and `help-9.txt` (page size 20, page 9 out of range).
"""
import sys
from pathlib import Path

from hermes_cli.slash_exec import CommandContext, execute_command
from tools.skills_sync import sync_skills

sync_skills(quiet=True)
out = Path(sys.argv[1])
for name, args in (("help", ""), ("help-2", "2"), ("help-9", "9")):
    reply = execute_command("help", CommandContext(surface="gateway", args=args, options={"page_size": 20}))
    (out / f"{name}.txt").write_text(reply.text + "\n", encoding="utf-8")
