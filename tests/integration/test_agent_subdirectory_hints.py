"""The project context file of a directory a tool reaches joins that tool's result the first time (harness invariant
13 (d), `main`'s progressive subdirectory hints, 12724e6295 #5291): real `Session`s against the scripted provider and
the real file tools, so what is checked is the tool row the model was sent. The text is `main`'s
(tests/differential/test_agent_subdirectory_hints_vs_main.py compares it call by call); here: it is in the result
the model reads, once per directory, again after a compaction took it out of the context, and never in a
conversation that skips context files (`--ignore-rules`, safe mode; `main` 5148b76677, #9441)."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from tests.e2e.fake_provider import serve

from hermes.agent import Session, SessionOptions
from hermes.core.home import Home

RULES = "Backend rules: use FastAPI and type every function."
HINT = "[Subdirectory context discovered: backend/AGENTS.md]"
READ = {"tool_calls": [{"name": "read_file", "arguments": {"path": "backend/app.py"}}]}
FILLER = [{"text": f"paragraph {i} " * 800} for i in range(8)]   # past the protected tail (10K tokens)


@contextmanager
def scripted(tmp_path: Path, steps: list[dict], options: SessionOptions) -> Iterator[Session]:
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    (work / "backend").mkdir(parents=True)
    (work / "AGENTS.md").write_text("Root rules: be brief.\n")
    (work / "backend" / "AGENTS.md").write_text(RULES + "\n")
    (work / "backend" / "app.py").write_text("app = None\n")
    server = serve(steps, log, "## Goal\nRead the backend.")
    try:
        (home / "config.yaml").parent.mkdir(parents=True)
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
                                          "memory:\n  nudge_interval: 0\nskills:\n  creation_nudge_interval: 0\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home), "TZ": "UTC"}
        with Session.open(Home.at(home), environ=environ, cwd=work, options=options) as session:
            yield session
    finally:
        server.shutdown()
        server.server_close()


def results(session: Session) -> list[str]:
    return [str(row["content"]) for row in session.transcript.messages if row.get("role") == "tool"]


def test_a_directory_s_rules_join_the_first_result_that_reaches_it_and_again_after_a_compaction(
        tmp_path: Path) -> None:
    steps = [{"text": "Hello."}, READ, {"text": "Read."}, READ, {"text": "Same."}, *FILLER, READ, {"text": "Again."}]
    with scripted(tmp_path, steps, SessionOptions(toolsets=("file",))) as session:
        session.run_turn("Hi.")
        session.run_turn("Read backend/app.py.")
        session.run_turn("Read it again.")
        first, second = results(session)
        assert first.endswith(f"\n\n{HINT}\n{RULES}") and HINT not in second
        assert "Root rules" not in first                        # the start directory's file is the prompt's
        for i in range(8):
            session.run_turn(f"Tell me more, part {i}.")
        assert session.compact().outcome == "compacted"
        assert not any(HINT in r for r in results(session))     # the rules left the context
        session.run_turn("Read backend/app.py once more.")
        assert results(session)[-1].endswith(f"\n\n{HINT}\n{RULES}")


def test_a_conversation_that_skips_context_files_gets_no_hints(tmp_path: Path) -> None:
    options = SessionOptions(toolsets=("file",), ignore_rules=True)
    with scripted(tmp_path, [READ, {"text": "Read."}], options) as session:
        session.run_turn("Read backend/app.py.")
        [result] = results(session)
        assert "app = None" in result and HINT not in result and RULES not in result


def test_a_hint_file_that_links_to_a_denied_file_is_never_read(tmp_path: Path) -> None:
    """`main` 5aca5406f0: a checked-in `AGENTS.md -> ../.env` passes the tree check but the file tools' read deny-list
    refuses the target, so nothing of it reaches the model."""
    read = {"tool_calls": [{"name": "read_file", "arguments": {"path": "web/page.html"}}]}
    with scripted(tmp_path, [read, {"text": "Read."}], SessionOptions(toolsets=("file",))) as session:
        work = session.cwd
        (work / ".env").write_text("API_TOKEN=do-not-leak\n")
        (work / "web").mkdir()
        (work / "web" / "page.html").write_text("<p>hi</p>\n")
        (work / "web" / "AGENTS.md").symlink_to(work / ".env")
        session.run_turn("Read web/page.html.")
        [result] = results(session)
        assert "<p>hi</p>" in result and "do-not-leak" not in result and "Subdirectory context" not in result
