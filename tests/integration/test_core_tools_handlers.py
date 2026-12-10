"""The new-tree file and terminal handlers answer what the old ones answered.

Real files in a temp work dir, real `rg` and `bash` subprocesses, a real `ToolContext` (a `Home`, a
`Config` loaded from that home, one `ConversationState` per conversation). The golden turns under
`contracts/turns/` are the oracle: the old code's tool results with the work dir spelled `$WORK`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hermes_core.config.store import ConfigStore
from hermes_core.home import Home

from hermes_agent.tools.exec.terminal import terminal
from hermes_agent.tools.files.patch import patch
from hermes_agent.tools.files.read import read_file
from hermes_agent.tools.files.search import search_files
from hermes_agent.tools.files.write import write_file
from hermes_agent.tools.types import ConversationState, ToolContext

_REPO = Path(__file__).resolve().parents[2]
_HANDLERS = {"read_file": read_file, "write_file": write_file, "patch": patch, "search_files": search_files,
             "terminal": terminal}
_OLD_TOP_LEVEL = ("tools", "agent", "hermes_cli", "hermes_constants", "hermes_platform", "terminal_backends", "utils",
                  "approval", "gateway", "persistence", "providers", "run_agent", "cli", "hermes_logging")

pytestmark = pytest.mark.platforms("posix")


def _ctx(tmp_path: Path) -> ToolContext:
    work = (tmp_path / "work").resolve()
    work.mkdir()
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    environ = {**os.environ, "TMPDIR": str(tmp_path)}
    home = Home.at(home_dir)
    config = ConfigStore(Path(os.fspath(home))).load(lookup=environ.get)
    return ToolContext(home=home, cwd=work, environ=environ, config=config, session_id="s", platform="cli",
                       state=ConversationState())


def _golden(case: str) -> list[tuple[str, dict, str]]:
    """(tool, arguments, result) for each tool call of a golden turn, in order."""
    messages = json.loads((_REPO / "contracts" / "turns" / case / "final-messages.json").read_text(encoding="utf-8"))
    calls = {c["id"]: c["function"] for m in messages for c in m.get("tool_calls") or ()}
    return [(calls[m["tool_call_id"]]["name"], json.loads(calls[m["tool_call_id"]]["arguments"]), m["content"])
            for m in messages if m.get("role") == "tool" and calls[m["tool_call_id"]]["name"] in _HANDLERS]


@pytest.mark.parametrize("case", ["terminal", "parallel", "files", "bad-calls"])
def test_golden_turns_answer_byte_for_byte(tmp_path, case):
    ctx = _ctx(tmp_path)
    expected = _golden(case)
    assert expected
    for tool, args, want in expected:
        if not args:  # refused by the dispatcher before any handler runs
            continue
        got = _HANDLERS[tool](args, ctx).replace(str(ctx.cwd), "$WORK")
        assert got == want, (tool, args)


def test_overwrite_needs_the_current_whole_file(tmp_path):
    ctx = _ctx(tmp_path)
    target = ctx.cwd / "s.txt"
    target.write_text("one\ntwo\nthree\n", encoding="utf-8")
    refused = json.loads(write_file({"path": "s.txt", "content": "new\n"}, ctx))
    assert refused["stale_write_blocked"] is True and "has not seen its full current content" in refused["error"]
    json.loads(read_file({"path": "s.txt", "limit": 1}, ctx))
    partial = json.loads(write_file({"path": "s.txt", "content": "new\n"}, ctx))
    assert "partial view" in partial["error"]
    json.loads(read_file({"path": "s.txt", "offset": 2}, ctx))  # the remaining page completes the view
    assert json.loads(write_file({"path": "s.txt", "content": "new\n"}, ctx))["verified"] is True
    assert target.read_text(encoding="utf-8") == "new\n"
    os.utime(target, ns=(1, 1))  # an outside writer
    stale = json.loads(write_file({"path": "s.txt", "content": "newer\n"}, ctx))
    assert "was modified since you last read it" in stale["error"]
    assert target.read_text(encoding="utf-8") == "new\n"


def test_own_writes_and_vouched_patches_keep_the_baseline(tmp_path):
    ctx = _ctx(tmp_path)
    assert "files_modified" in json.loads(write_file({"path": "a.py", "content": "x = 1\n"}, ctx))
    assert json.loads(patch({"path": "a.py", "old_string": "x = 1", "new_string": "x = 2"}, ctx))["success"]
    assert "error" not in json.loads(write_file({"path": "a.py", "content": "y = 3\n"}, ctx))
    (ctx.cwd / "b.py").write_text("z = 1\n", encoding="utf-8")
    assert json.loads(patch({"path": "b.py", "old_string": "z = 1", "new_string": "z = 9"}, ctx))["success"]
    blind = json.loads(write_file({"path": "b.py", "content": "w\n"}, ctx))
    assert "Your patch changed this file without a full view" in blind["error"]


def test_repeated_identical_read_is_stubbed_then_refused(tmp_path):
    ctx = _ctx(tmp_path)
    (ctx.cwd / "a.txt").write_text("hi\n", encoding="utf-8")
    assert json.loads(read_file({"path": "a.txt"}, ctx))["content"] == "1|hi"
    assert json.loads(read_file({"path": "a.txt"}, ctx))["status"] == "unchanged"
    blocked = json.loads(read_file({"path": "a.txt"}, ctx))
    assert blocked["guardrail_refusal"] is True and blocked["already_read"] == 3


def test_patch_splices_new_string_verbatim_on_an_exact_match(tmp_path):
    """TS05: a literal backslash-t in new_string stays two characters when old_string matched verbatim."""
    ctx = _ctx(tmp_path)
    (ctx.cwd / "e.py").write_text('sep = "x"\n', encoding="utf-8")
    assert json.loads(patch({"path": "e.py", "old_string": '"x"', "new_string": '"\\t"'}, ctx))["success"]
    assert (ctx.cwd / "e.py").read_text(encoding="utf-8") == 'sep = "\\t"\n'


def test_terminal_keeps_cd_and_exports_between_commands(tmp_path):
    ctx = _ctx(tmp_path)
    moved = json.loads(terminal({"command": "mkdir -p sub && cd sub && export FOO=bar"}, ctx))
    assert moved["cwd"] == str(ctx.cwd / "sub")
    here = json.loads(terminal({"command": 'echo "$PWD $FOO"'}, ctx))
    assert here["output"] == f"{ctx.cwd / 'sub'} bar"


def test_terminal_timeout_and_output_window(tmp_path):
    ctx = _ctx(tmp_path)
    late = json.loads(terminal({"command": "sleep 5; echo late", "timeout": 1}, ctx))
    assert (late["output"], late["exit_code"]) == ("[Command timed out after 1s]", 124)
    assert late["hint"].startswith("Exit 124")
    big = json.loads(terminal({"command": "python3 -c \"print('A' * 60000)\""}, ctx))
    assert len(big["output"]) == 49_999 and "10,074 chars omitted out of 60,001 total" in big["output"]
    assert Path(big["full_output_path"]).read_text(encoding="utf-8").strip() == "A" * 60_000


def test_background_and_pty_are_refused_in_this_build(tmp_path):
    ctx = _ctx(tmp_path)
    for args in ({"command": "sleep 1", "background": True}, {"command": "sleep 1", "pty": True},
                 {"command": "sleep 1 &"}):
        answer = json.loads(terminal(args, ctx))
        assert answer["status"] == "error" and "not available in this build" in answer["error"]


def test_handler_modules_load_no_old_top_level_module():
    code = ("import sys\n"
            "import hermes_agent.tools.files.read, hermes_agent.tools.files.write, hermes_agent.tools.files.patch\n"
            "import hermes_agent.tools.files.search, hermes_agent.tools.exec.terminal\n"
            f"print(sorted(n for n in {_OLD_TOP_LEVEL!r} if n in sys.modules))\n")
    out = subprocess.run([sys.executable, "-c", code], cwd=_REPO, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]", out.stdout + out.stderr
