"""Exercise the published-PR contract through real CLI, worker-tool and SQLite boundaries, with a local gh."""

import json
import os
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

from hermes.core.home import Home
from hermes.core.units import epoch_seconds
from hermes.kanban.acceptance import prepare
from hermes.kanban.dispatcher import claimer
from hermes.store.kanban import open_board
from hermes.store.kanban_writes import BoardWriter, KanbanRefused

pytestmark = pytest.mark.platforms("posix")
PR = "https://github.com/example/project/pull/7"
_CLI = Path(sys.executable).with_name("hermes")
_GH = """
import json, os, pathlib, sys
root=pathlib.Path(__file__).parent
mode=(root/'mode').read_text()
sha='a'*40
if os.environ.get('GH_TOKEN')!='profile-token' or os.environ.get('PROVIDER_TOKEN'):
    print("auth error local-secret HTTP 403",file=sys.stderr)
    sys.exit(1)
endpoint=sys.argv[2]
assert sys.argv[1]=='api' and sys.argv[3:5]==['--hostname','github.com']
if endpoint=="graphql":
    value={"data":{"repository":{"pullRequest":{"headRefOid":sha,"baseRefName":"release/one","state":"OPEN",
            "baseRef":{"branchProtectionRule":{"requiredStatusChecks":[{"context":"build","app":{"databaseId":4}}]}}}}}}
elif "/rules/branches/release%2Fone" in endpoint:
    value=[[{"type":"required_status_checks","parameters":{"required_status_checks":[{"context":"lint"}]}}]]
elif "/check-runs?" in endpoint:
    value=[{"check_runs":[],"total_count":1},{"check_runs":[{"id":42,"head_sha":sha,
       "name":"build","app":{"id":1 if mode=="app" else 4},"status":"in_progress" if mode=="pending" else "completed",
       "conclusion":"failure" if mode=="failure" else "success"}]}]
elif "/statuses?" in endpoint:
    value=[[{"id":7,"context":"lint","state":"failure"},{"id":9,"context":"lint","state":"success"},
            {"id":12,"context":"build","state":"success"}]]
elif "/pulls/7" in endpoint:
    value={"head":{"sha":"b"*40 if mode=="race" else sha},"base":{"ref":"release/one"},"state":"open"}
else:
    raise AssertionError(endpoint)
print(json.dumps(value))
"""


def _fixture(path: Path) -> dict[str, str]:
    profile = path / "profiles" / "maker"
    profile.mkdir(parents=True)
    (profile / "config.yaml").write_text("{}")
    (profile / ".env").write_text("GH_TOKEN=profile-token\nPROVIDER_TOKEN=profile-secret\n")
    gh = path / "gh"
    gh.write_text(f"#!{sys.executable}\n" + _GH)
    gh.chmod(0o700)
    (path / "mode").write_text("success")
    return {
        "PATH": str(path) + os.pathsep + os.environ["PATH"],
        "HOME": str(path.parent),
        "HERMES_HOME": str(path),
        "GH_TOKEN": "ambient",
        "PROVIDER_TOKEN": "ambient-secret",
    }


def test_publication_binds_once_and_checks_current_revision(tmp_path: Path) -> None:
    env = _fixture(tmp_path)
    with closing(open_board(tmp_path / "kanban.db")) as store:
        writer = BoardWriter(store.db)
        tid = writer.create(
            "publish", epoch_seconds(time.time()), assignee="maker", completion_contract="example/project"
        )

        def run(code: int, pr: str | None = None) -> None:
            args = [str(_CLI), "kanban", "complete", tid, "--summary", "shipped"]
            if pr:
                args += ["--metadata", json.dumps({"published_pr": pr})]
            done = subprocess.run(args, env=env, capture_output=True, text=True, timeout=20)
            assert done.returncode == code, (done.stdout, done.stderr)

        run(1)
        assert store.events(tid)[-1].payload["classification"] == "missing"
        for mode, classification in [
            ("failure", "failure"),
            ("app", "unverifiable_app"),
            ("pending", "pending"),
            ("race", "stale"),
        ]:
            (tmp_path / "mode").write_text(mode)
            run(1, PR)
            card = store.task(tid)
            assert card and card.completion_contract == PR and card.status == "ready"
            event = store.events(tid)[-1]
            assert event.kind == "pr_acceptance" and event.payload["classification"] == classification
            assert event.payload["head_sha"] == "a" * 40
        (tmp_path / "mode").write_text("success")
        run(1, PR[:-1] + "8")
        assert store.events(tid)[-1].payload["classification"] == "missing"
        run(0)
        assert [e.kind for e in store.events(tid)[-2:]] == ["pr_acceptance", "completed"]
        assert store.events(tid)[-2].payload["classification"] == "success"


def test_replacement_claim_and_profile_auth_are_not_accepted(tmp_path: Path) -> None:
    env = _fixture(tmp_path)
    with closing(open_board(tmp_path / "kanban.db")) as store:
        writer = BoardWriter(store.db)
        now = epoch_seconds(time.time())
        tid = writer.create("publish", now, assignee="maker", completion_contract=PR)
        card = store.task(tid)
        assert card
        with pytest.raises(KanbanRefused):
            writer.complete_by_hand(tid, now, summary="blind")
        checked = prepare(writer, card, None, Home.at(tmp_path), env)
        claim = writer.claim(tid, claimer(), now)
        assert claim
        with pytest.raises(KanbanRefused, match="changed meanwhile"):
            checked.complete_by_hand(tid, now, summary="late")
        assert all(e.kind != "pr_acceptance" for e in store.events(tid))
        (tmp_path / "profiles" / "maker" / ".env").write_text("GH_ENTERPRISE_TOKEN=enterprise\n")
        running = store.task(tid)
        assert running
        denied = prepare(BoardWriter(store.db, holder=claim), running, None, Home.at(tmp_path), env)
        with pytest.raises(KanbanRefused, match="PR acceptance auth"):
            denied.complete(claim, None, "failed", now)
        event = store.events(tid)[-1]
        assert event.kind == "pr_acceptance" and event.run_id == claim.run
        assert "local-secret" not in json.dumps(event.payload)
        assert store.runs(tid)[0].ended_at is None
