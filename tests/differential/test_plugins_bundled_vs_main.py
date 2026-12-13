"""The two bundled plugins of `main` that are not platforms or providers, against `main` through `hermes -z`
and the scripted provider, enabled the way a user enables them (`plugins.enabled`).

security-guidance: a write whose content matches a rule comes back to the model with `main`'s warning block
after the tool's own result; with `SECURITY_GUIDANCE_BLOCK=1` the write is refused with `main`'s words and no
file appears; `SECURITY_GUIDANCE_DISABLE=1` silences it; clean content and other tools pass untouched.

disk-cleanup: a `test_*` file a terminal call creates in the profile is tracked and deleted when the turn ends,
with the same audit lines as `main` in `<profile>/disk-cleanup/cleanup.log`; a file that existed before the
call, and ones under the user's `workspace/`, kanban's folder or a git checkout, are left alone, as is an empty
folder in `workspace/`. Not enabled, it does nothing.
"""

import json
import re
from pathlib import Path

import pytest
from tests.differential import oneshot

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

GUIDANCE = "plugins:\n  enabled:\n  - security-guidance\n"
CLEANUP = "plugins:\n  enabled:\n  - disk-cleanup\n"
MARK = "\n\n---\n⚠️ Security guidance"


def _write(path: str, content: str) -> dict:
    return {"tool_calls": [{"name": "write_file", "arguments": {"path": path, "content": content}}]}


def _tool_text(requests: list[dict]) -> str:
    """The first tool result the model was sent."""
    return next(m["content"] for r in requests for m in r["messages"] if m["role"] == "tool")


def _both(tmp_path: Path, steps: list[dict], config: str) -> dict[str, tuple[str, Path]]:
    out = {}
    for side in ("main", "ours"):
        code, _stdout, requests = oneshot.invoke(side, tmp_path, "Go.", steps, config)
        assert code == 0, side
        out[side] = (_tool_text(requests), tmp_path / side / "work")
    return out


@pytest.mark.parametrize(("path", "content"), [
    ("loader.py", "import pickle\nx = pickle.loads(b)\n"),
    ("app.js", "el.innerHTML = user;\nchild_process.exec(cmd)\n"),
    ("client.py", "requests.get(url, verify=False)\nos.system(cmd)\n"),
    (".github/workflows/ci.yml", "run: echo ok\n"),
])
def test_a_matching_write_carries_mains_warning(tmp_path: Path, path: str, content: str) -> None:
    seen = _both(tmp_path, [_write(path, content), {"text": "done"}], GUIDANCE)
    ours, theirs = seen["ours"][0], seen["main"][0]
    assert MARK in theirs
    assert ours[ours.index(MARK):] == theirs[theirs.index(MARK):]
    assert (seen["ours"][1] / path).read_text() == content


@pytest.mark.parametrize(("steps", "config"), [
    ([_write("ok.py", "import json\nx = json.loads(b)\n"), {"text": "done"}], GUIDANCE),
    ([_write("notes.md", "Never call eval( on input.\n"), {"text": "done"}], GUIDANCE),
    ([_write("loader.py", "pickle.loads(b)\n"), {"text": "done"}], ""),
])
def test_clean_content_docs_and_a_disabled_plugin_leave_the_result_alone(tmp_path: Path, steps: list[dict],
                                                                          config: str) -> None:
    seen = _both(tmp_path, steps, config)
    assert MARK not in seen["main"][0] and MARK not in seen["ours"][0]


def test_the_kill_switch_silences_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECURITY_GUIDANCE_DISABLE", "1")
    seen = _both(tmp_path, [_write("loader.py", "pickle.loads(b)\n"), {"text": "done"}], GUIDANCE)
    assert MARK not in seen["main"][0] and MARK not in seen["ours"][0]


def test_block_mode_refuses_the_write_with_mains_words(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECURITY_GUIDANCE_BLOCK", "1")
    seen = _both(tmp_path, [_write("loader.py", "x = pickle.loads(b)\n"), {"text": "done"}], GUIDANCE)
    for side, (_text, work) in seen.items():
        assert not (work / "loader.py").exists(), side
    start = "security-guidance refused this write: "
    end = "To override, unset SECURITY_GUIDANCE_BLOCK and retry."

    def reason(text: str) -> str:
        decoded = json.loads(text)["error"] if text.lstrip().startswith("{") else text
        return decoded[decoded.index(start):decoded.index(end) + len(end)]

    assert reason(seen["ours"][0]) == reason(seen["main"][0])


_STAMP = re.compile(r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] ", re.MULTILINE)
# Each build leaves different empty folders in a new profile (`main`: platforms/pairing, image_cache, ...): the
# sweep's lines for those and its folder counts are not the plugin's behaviour. The turn's own empty folder is.
_FOREIGN_EMPTY = re.compile(r"^\[\$TIME\] DELETED: \$HOME/(?!scratch_empty \().* \(empty dir\)\n", re.MULTILINE)
_DIR_COUNTS = re.compile(r"(dirs=)\d+|\d+( dirs,)")


# Created by the turn and still never disposable: the user's workspace, kanban's files, a git checkout's file.
KEPT = ("workspace/test_kept.py", "kanban/test_card.py", "proj/test_regression.py")


def _cleanup(tmp_path: Path, side: str, config: str, before: tuple[str, ...] = ()) -> tuple[Path, str]:
    """One turn whose terminal call creates `test_scratch.py`, `workspace/test_kept.py` and touches the files
    *before* names (made before the run) in the profile; the profile and its cleanup log after."""
    home = tmp_path / side / "home"
    names = ("test_scratch.py", *KEPT, *before)
    folders = ("workspace/empty_kept", "kanban", "proj/.git", "scratch_empty")
    command = (f"mkdir -p {' '.join(str(home / f) for f in folders)} && touch "
               + " ".join(str(home / n) for n in names))
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": command}}]}, {"text": "done"}]

    def prepare(_work: Path) -> None:
        for name in before:
            (home / name).write_text("kept\n")

    code, _stdout, _requests = oneshot.invoke(side, tmp_path, "Go.", steps, config, prepare)
    assert code == 0, side
    log = home / "disk-cleanup" / "cleanup.log"
    text = log.read_text() if log.exists() else ""
    text = _STAMP.sub("[$TIME] ", text.replace(str(home.resolve()), "$HOME").replace(str(home), "$HOME"))
    return home, _DIR_COUNTS.sub(lambda m: (m.group(1) or "") + "N" + (m.group(2) or ""), _FOREIGN_EMPTY.sub("", text))


def test_a_test_file_the_turn_created_is_cleaned_at_its_end_as_main_does(tmp_path: Path) -> None:
    logs = {}
    for side in ("main", "ours"):
        home, logs[side] = _cleanup(tmp_path, side, CLEANUP, before=("test_old.py",))
        assert not (home / "test_scratch.py").exists(), side
        assert (home / "test_old.py").read_text() == "kept\n", side
        assert all((home / name).exists() for name in KEPT), side
        assert (home / "workspace" / "empty_kept").is_dir(), side
        assert not (home / "scratch_empty").exists(), side
        assert json.loads((home / "disk-cleanup" / "tracked.json").read_text()) == [], side
    assert "TRACKED: $HOME/test_scratch.py (test, 0.0 B)" in logs["main"]
    assert "DELETED: $HOME/scratch_empty (empty dir)" in logs["main"]
    assert logs["ours"] == logs["main"]


def test_not_enabled_it_does_nothing(tmp_path: Path) -> None:
    for side in ("main", "ours"):
        home, log = _cleanup(tmp_path, side, "")
        assert (home / "test_scratch.py").exists(), side
        assert log == "" and not (home / "disk-cleanup").exists(), side
