"""The baseline patch tool and the rewrite edit matching private directories."""

import json
from pathlib import Path

from baseline import requires_baseline, run_baseline

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.tools import ConversationState, ToolContext
from hermes.tools.files.patch import patch

_BASELINE = """
import json, sys
from tools.file_tools import patch_tool
print(json.dumps([json.loads(patch_tool(patch=body)) for body in json.load(sys.stdin)]))
"""

_CASES = [
    "*** Add File: ROOT/a.txt\n+one\n+two\n+*** End Patch",
    "*** Update File: ROOT/a.txt\n@@ one @@\n+between\n@@\n-two\n+end",
    "*** Move File: ROOT/a.txt -> ROOT/b.txt\n*** Update File: ROOT/b.txt\n@@\n-one\n+start",
    "*** Add File: ROOT/b.txt\n+collision",
    "*** Update File: ROOT/b.txt\n@@\n context",
    "*** Add File: ROOT/file.txt\n+empty\n*** Delete File: ROOT/missing.txt",
    "*** Delete File: ROOT/b.txt\n*** Add File: ROOT/b.txt\n+final",
    "*** Add File: ROOT/c.txt\n+temporary\n*** Move File: ROOT/c.txt -> ROOT/d.txt\n*** Delete File: ROOT/d.txt",
]


@requires_baseline
def test_batch_results_and_files_vs_main(tmp_path: Path) -> None:
    main, work = tmp_path / "main", tmp_path / "work"
    main.mkdir()
    work.mkdir()
    expected = run_baseline(_BASELINE, [case.replace("ROOT", str(main)) for case in _CASES],
                            home=str(tmp_path / "baseline-home"))
    ctx = ToolContext(Home.at(tmp_path / "home"), work, {}, Config({}), "s", "cli", ConversationState())
    for case, result in zip(_CASES, expected, strict=True):
        actual = patch({"patch": case.replace("ROOT", str(work))}, ctx)
        assert json.loads(actual.replace(str(work), str(main))) == result, case
    assert {p.name: p.read_bytes() for p in work.iterdir()} == {p.name: p.read_bytes() for p in main.iterdir()}
