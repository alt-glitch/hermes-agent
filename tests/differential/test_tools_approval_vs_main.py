"""The dangerous-command detector against `main`'s verdicts.

`data/approval_corpus.json` holds `main`'s recorded answers (`detect_hardline_command`,
`detect_dangerous_command`, `detect_content_rule_keys`, the sudo stdin guard and the runtime
self-delete floor) for 14.5k commands: every string literal of `main`'s approval tests, strings
sampled from each of its rule regexes, the TS01 counterexamples, and seeds x semantics-preserving
contexts (`src: gen`). The rewrite must flag whatever `main` flags and keep every hardline verdict
hardline. A row may be excused only with a reason the test re-checks where it can:

- `inert`: the text is data bash never runs (quoted prose to echo/printf/grep/git commit/gh, a
  comment, a heredoc `cat` only copies). `main` prompts on such text, and so does this gate (it is
  never missed), but no floor refuses it: `main`'s hardline on such text is only a prompt here.
- `syntax`: one line bash refuses to parse (`bash -n`), so none of it runs.
- `glued`: bash runs a program whose name only contains the rule's word (`tee"config.yaml"`).

With `HERMES_MAIN` set, `main` is also run live on a sample to show the recording still holds.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from tests.differential import main_tree

from hermes.tools.approval.detect import Context, scan, sudo_reads_stdin

DATA = Path(__file__).parent / "data" / "approval_corpus.json"
EXCUSES = {"inert", "syntax", "glued"}


@cache
def _corpus() -> dict[str, Any]:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _context(meta: dict[str, Any]) -> tuple[Context, tuple[tuple[str, str], ...]]:
    ctx = Context(home=meta["home"], hermes_home=meta["hermes_home"], cwd=meta["cwd"])
    return ctx, tuple((p, label) for p, label in meta["protected"])


def _disagreements(rows: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, list[str]]:
    ctx, protected = _context(meta)
    out: dict[str, list[str]] = {"miss": [], "hardline": [], "content": [], "sudo": []}
    for row in rows:
        command, excused = row["c"], row.get("allow") in EXCUSES
        found = scan(command, protected=protected, context=ctx)
        unrunnable = row.get("allow") in EXCUSES - {"inert"}
        if (row["h"] or row["d"] or row["ct"]) and not found.findings and not unrunnable:
            out["miss"].append(command)
        if row["h"] and found.hardline is None and not excused:
            out["hardline"].append(command)
        if set(row["ct"]) - {f.key for f in found.content} and not unrunnable:
            out["content"].append(command)
        if row["s"] and not sudo_reads_stdin(command, context=ctx):
            out["sudo"].append(command)
    return {k: v for k, v in out.items() if v}


def test_flags_everything_main_flags_and_keeps_every_hardline() -> None:
    corpus = _corpus()
    assert len(corpus["rows"]) > 14_000
    assert _disagreements(corpus["rows"], corpus["meta"]) == {}


def test_each_excuse_is_one_the_shell_agrees_with() -> None:
    excused = [r for r in _corpus()["rows"] if "allow" in r]
    assert {r["allow"] for r in excused} <= EXCUSES
    assert len(excused) < 600
    if shutil.which("bash") is None:
        pytest.skip("no bash to check the syntax excuses against")
    for row in excused:
        if row["allow"] == "syntax":
            assert "\n" not in row["c"], row["c"]
            assert subprocess.run(["bash", "-n", "-c", row["c"]], capture_output=True).returncode != 0, row["c"]


_MAIN_VERDICTS = """
import json, sys
from approval.detection import patterns as p, sudo_stdin as sudo
import agent.runtime_self_protection as rsp
out = []
for c in json.load(sys.stdin):
    rt = rsp.command_deletes_runtime(c)
    out.append({"h": p.detect_hardline_command(c)[1] or (f"recursive/any delete of {rt}" if rt else None),
                "d": p.detect_dangerous_command(c)[1], "ct": p.detect_content_rule_keys(c),
                "s": bool(sudo.check_sudo_stdin_guard(c)[1])})
print(json.dumps(out))
"""


@main_tree.requires_main
def test_recorded_verdicts_are_mains_today(tmp_path: Path) -> None:
    """Every 50th row through `main` live: the recording is `main`'s current answer (where the
    machine-specific runtime floor agrees), and the rewrite still flags what it flags."""
    corpus = _corpus()
    sample = [r for r in corpus["rows"][::50] if not (r["h"] or "").startswith("recursive/any delete of")]
    assert main_tree.CHECKOUT is not None
    env = {**os.environ, "BENCH_HOME": str(tmp_path / "home"), "BENCH_CWD": str(main_tree.CHECKOUT)}
    proc = subprocess.run([str(main_tree.launcher()), "python", "-c", _MAIN_VERDICTS],
                          input=json.dumps([r["c"] for r in sample]), capture_output=True, text=True, env=env,
                          timeout=900, check=False)
    assert proc.returncode == 0, proc.stderr[-3000:]
    live = json.loads(proc.stdout.strip().splitlines()[-1])
    assert [(r["h"], r["d"], sorted(r["ct"]), r["s"]) for r in sample] == [
        (v["h"], v["d"], sorted(v["ct"]), v["s"]) for v in live]
    fresh = [{**r, **v} for r, v in zip(sample, live, strict=True)]
    assert _disagreements(fresh, corpus["meta"]) == {}
