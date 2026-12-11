"""Bundled skills synced by the rewrite are what `main` syncs: the same `.bundled_manifest`, and
`main`'s own sync over our home then finds nothing to copy, update or call user-modified.

Both sides sync this checkout's `skills/` (HERMES_BUNDLED_SKILLS), so the comparison is of the
sync rules, not of the skill set."""

from pathlib import Path

from tests.differential.baseline import requires_baseline, run_baseline

from hermes.core.home import Home
from hermes.tools.knowledge.skills.sync import ensure_bundled as sync_bundled_skills

REPO = Path(__file__).resolve().parents[2]
MAIN_SYNC = ("import json, sys; from tools.skills_sync import sync_skills; json.load(sys.stdin); "
             "r = sync_skills(quiet=True); "
             "print(json.dumps({k: r[k] for k in ('copied', 'updated', 'user_modified')}))")


@requires_baseline
def test_main_agrees_with_our_sync(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HERMES_BUNDLED_SKILLS", str(REPO / "skills"))
    ours, theirs = tmp_path / "ours", tmp_path / "theirs"
    ours.mkdir()
    theirs.mkdir()
    sync_bundled_skills(Home.at(ours), environ={"HERMES_BUNDLED_SKILLS": str(REPO / "skills")})
    first = run_baseline(MAIN_SYNC, {}, home=str(theirs))
    assert first["copied"]
    assert (ours / "skills/.bundled_manifest").read_bytes() == (theirs / "skills/.bundled_manifest").read_bytes()
    files = sorted(p for p in (ours / "skills").rglob("*") if p.is_file() and p.name != ".bundled_manifest")
    before = {p: p.stat().st_mtime_ns for p in files}
    again = run_baseline(MAIN_SYNC, {}, home=str(ours))
    assert again == {"copied": [], "updated": [], "user_modified": []}
    assert {p: p.stat().st_mtime_ns for p in files} == before
