"""A repeat read answered "unchanged" points the model at an earlier result; once that result has left the
conversation (a compaction summarized it, a rewind removed it) the repeat must serve the content again
(harness invariant 13, A-tools.md).

Real `Session`s against the scripted provider, the real file and skill tools. `main` advances its read_file and
skill_view dedup to a fresh generation at every boundary that drops tool results (`agent/conversation_compression.py`
`_reset_read_dedup_caches`; #32106, #84857, #112763; 22127999be for micro-compaction): the first repeat after it
returns content, later repeats are stubs again, and the stub-hit count restarts. Within one generation a repeat is
still a stub (e3f8347be3, 2a3a7e6f53).
"""

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from tests.e2e.fake_provider import serve

from hermes.agent import Session, SessionOptions
from hermes.core.home import Home

SECRET, STEP = "the secret number is 4242", "stir for exactly 7171 seconds"
READ = {"tool_calls": [{"name": "read_file", "arguments": {"path": "notes.txt"}}]}
VIEW = {"tool_calls": [{"name": "skill_view", "arguments": {"name": "recipe"}}]}
OPTIONS = SessionOptions(toolsets=("file", "skills"))


@contextmanager
def scripted(tmp_path: Path, steps: list[dict]) -> Iterator[Session]:
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    work.mkdir(parents=True)
    (work / "notes.txt").write_text(SECRET + "\n")
    skill = home / "skills" / "cooking" / "recipe"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(f"---\nname: recipe\ndescription: How to cook it.\n---\n\nThen {STEP}.\n")
    server = serve(steps, log, "## Goal\nCook and read notes.")
    try:
        # No background review: its requests would take the script's steps.
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
                                          "memory:\n  nudge_interval: 0\nskills:\n  creation_nudge_interval: 0\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home), "TZ": "UTC"}
        with Session.open(Home.at(home), environ=environ, cwd=work, options=OPTIONS) as session:
            yield session
    finally:
        server.shutdown()
        server.server_close()


def results(session: Session) -> list[str]:
    return [str(row["content"]) for row in session.transcript.messages if row.get("role") == "tool"]


def unchanged(result: str) -> bool:
    return json.loads(result).get("status") == "unchanged"


FILLER = [{"text": f"paragraph {i} " * 800} for i in range(8)]   # past the protected tail (10K tokens)


def test_after_a_compaction_a_repeat_read_and_view_serve_the_content_again(tmp_path: Path) -> None:
    steps = [{"text": "Hello."},                                         # the head a compaction keeps
             READ, {"text": "Read."}, VIEW, {"text": "Viewed."},
             READ, {"text": "Same."}, VIEW, {"text": "Same."},          # within the context: stubs
             *FILLER,
             READ, {"text": "Again."}, VIEW, {"text": "Again."},        # after the compaction: content
             READ, {"text": "Same."}]                                   # and then a stub once more
    with scripted(tmp_path, steps) as session:
        session.run_turn("Hi.")
        session.run_turn("Read notes.txt.")
        session.run_turn("Open the recipe skill.")
        session.run_turn("Read notes.txt again.")
        session.run_turn("Open the recipe skill again.")
        assert [unchanged(r) for r in results(session)] == [False, False, True, True]
        for i in range(8):
            session.run_turn(f"Tell me more, part {i}.")
        report = session.compact()
        assert report.outcome == "compacted"
        assert not any(SECRET in r or STEP in r for r in results(session))   # the bodies left the context
        session.run_turn("Read notes.txt once more.")
        session.run_turn("Open the recipe skill once more.")
        session.run_turn("And read notes.txt again.")
        after = results(session)[-3:]
    assert SECRET in after[0] and not unchanged(after[0])
    assert STEP in after[1] and not unchanged(after[1])
    assert unchanged(after[2])


def test_after_a_rewind_a_repeat_read_serves_the_content_again(tmp_path: Path) -> None:
    steps = [READ, {"text": "Read."}, READ, {"text": "Same."}, READ, {"text": "Again."}]
    with scripted(tmp_path, steps) as session:
        session.run_turn("Read notes.txt.")
        session.run_turn("Read notes.txt again.")
        assert [unchanged(r) for r in results(session)] == [False, True]
        assert session.rewind(2) is not None
        assert results(session) == []
        session.run_turn("Read notes.txt.")
        (after,) = results(session)
    assert SECRET in after and not unchanged(after)
