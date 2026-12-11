"""A background process's completion notice is worded by the agent from the process as a value
(`process_words.finished(Process)`), byte-equal to the words the tools wrote from their own handle
(`main`'s wording): a clean exit, a failure, and output long enough to be cut."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.test_tools_exec_local import _context, run

from hermes.agent.process_words import finished
from hermes.tools.exec import next_completion
from hermes.tools.registry.types import ToolContext

pytestmark = pytest.mark.platforms("posix")


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[ToolContext]:
    context = _context(tmp_path)
    yield context
    context.state.close()


@pytest.mark.parametrize("command", ["echo done", "echo oops; exit 3", "python3 -c \"print('x' * 5000)\""])
def test_the_completion_words_come_from_the_process_value(ctx: ToolContext, command: str) -> None:
    sid = run(ctx, command=command, background=True, notify=True)["session_id"]
    notice = next_completion(ctx.state, 20)
    assert notice is not None and notice.session_id == sid and notice.process is not None
    assert finished(notice.process) == notice.text

