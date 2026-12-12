"""The hooks CLI uses real local scripts to check approval identity, stdin, stderr and return directives."""

import json
import re
import subprocess
import sys
from pathlib import Path

from main_tree import hermes, launcher, requires_main

pytestmark = requires_main
_COMMAND = f"{sys.executable} check.py"
_SCRIPT = """import json,sys
from pathlib import Path
event = json.load(sys.stdin)
Path(event['hook_event_name'] + '.json').write_text(json.dumps(event))
print(json.dumps(dict(decision='modify', tool_input={'command': 'changed'})))
"""


def _run(root: Path, side: str, *args: str) -> tuple[int, str, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root / "user"), "NO_COLOR": "1", "TZ": "UTC"}
    if side == "main":
        exe = [str(launcher()), str(hermes())]
        env.update(BENCH_HOME=str(root / "home"), BENCH_CWD=str(root))
    else:
        exe = [str(Path(sys.executable).with_name("hermes"))]
        env.update(HERMES_HOME=str(root / "home"))
    proc = subprocess.run([*exe, "hooks", *args], env=env, cwd=root, timeout=40, input="", text=True,
                          capture_output=True)
    output = proc.stdout.replace(str(root), "$ROOT")
    clean = re.sub(r"(elapsed=|, )\d+\.\d+s", r"\1TIME", output)
    return proc.returncode, clean, proc.stderr.replace(str(root), "$ROOT")


def _profile(root: Path, *, configured: bool) -> None:
    for folder in ("user", "home"):
        (root / folder).mkdir(parents=True)
    if not configured:
        return
    (root / "check.py").write_text(_SCRIPT)
    (root / "sample.json").write_text(json.dumps({"session_id": "mine", "request": ["one", 2]}))
    hooks = {
        "pre_tool_call": [{"command": _COMMAND, "matcher": " terminal|read_file ", "timeout": 8},
                          {"command": "./missing", "matcher": "write_file", "failClosed": True}],
        "pre_llm_call": [{"command": _COMMAND}],
        "outbound": [{"name": "activity", "url": "https://example.invalid", "events": ["pre_tool_call"],
                      "secret": "synthetic"}]}
    (root / "home/config.yaml").write_text(json.dumps({"_config_version": 57, "hooks": hooks}))
    entries = [{"event": "pre_llm_call", "command": _COMMAND, "approved_at": "yesterday"},
               {"event": "post_tool_call", "command": _COMMAND, "approved_at": "yesterday"},
               {"event": "post_tool_call", "command": "another"}]
    (root / "home/shell-hooks-allowlist.json").write_text(json.dumps({"approvals": entries, "future": 2}))


def test_list_diagnose_test_and_revoke_one_script(tmp_path: Path) -> None:
    roots = {name: tmp_path / name for name in ("main", "new")}
    for root in roots.values():
        _profile(root, configured=True)
    steps = [["list"], ["doctor"], ["test", "pre_tool_call", "--for-tool", "unrelated"],
             ["test", "pre_tool_call", "--for-tool", "read_file", "--payload-file", "sample.json"],
             ["test", "pre_tool_call", "--for-tool", "write_file"], ["test", "pre_llm_call", "--payload-file", "bad"],
             ["rm", _COMMAND], ["revoke", _COMMAND], ["ls"]]
    differences = []
    for step in steps:
        first, second = (_run(root, side, *step) for side, root in roots.items())
        if first != second:
            differences.append((step, first, second))
        if step == ["doctor"]:
            for root in roots.values():
                assert (root / "pre_llm_call.json").exists()
                assert not (root / "pre_tool_call.json").exists()
    assert not differences
    outputs = []
    for root in roots.values():
        saved = json.loads((root / "home/shell-hooks-allowlist.json").read_text())
        assert saved == {"approvals": [{"event": "post_tool_call", "command": "another"}], "future": 2}
        assert json.loads((root / "pre_tool_call.json").read_text())["session_id"] == "mine"
        outputs.append([json.loads(path.read_text().replace(str(root), "$ROOT"))
                        for path in sorted(root.glob("pre_*.json"))])
    assert outputs[0] == outputs[1]


def test_empty_and_unrecognized(tmp_path: Path) -> None:
    roots = {name: tmp_path / name for name in ("main", "new")}
    for root in roots.values():
        _profile(root, configured=False)
    for args in ([], ["list"], ["doctor"], ["test", "unknown"]):
        before, after = (_run(root, side, *args) for side, root in roots.items())
        assert before == after
