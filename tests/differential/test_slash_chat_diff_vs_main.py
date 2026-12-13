"""A chat's `/diff` against `main`'s gateway handler on the same repository.

`main`'s side is its own `GatewaySlashCommandsMixin._handle_diff_command`, run in its environment (`b.sh`) with
the chat's working folder (`_terminal_cwd`, its `TERMINAL_CWD`) set to the repository. The rewrite's side is the
gateway's slash table on the server's host over a stored chat conversation working in that folder. A whole-chat
comparison waits on the gateway giving chats their folder (plans/gateway-v1.md "From slash ~18:30"; today a
chat works in the profile folder), so the handler is compared here on the folder both are given."""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_home import main_python
from main_tree import launcher, requires_main

from hermes.core.config import yaml
from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.gateway.inbound.slash_host import TABLE
from hermes.rpc import assembly
from hermes.rpc.handlers.slash import ServerHost
from hermes.rpc.types import SessionId
from hermes.slash import Surface, dispatch
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

pytestmark = requires_main

LINES = ["", "--stat", "staged", "all", "stat all", "cached --stat", "session"]
MAIN = """
import asyncio, json, sys
from gateway.slash_commands import GatewaySlashCommandsMixin

class Runner(GatewaySlashCommandsMixin):
    def __init__(self):
        pass
    def _terminal_cwd(self):
        return sys.argv[1]
    def _checkpoint_manager(self, source=None):
        return None   # checkpoints off, as the rewrite's side is configured

class Event:
    source = None
    def __init__(self, args):
        self.args = args
    def get_command_args(self):
        return self.args

print(json.dumps([asyncio.run(Runner()._handle_diff_command(Event(a))) for a in json.loads(sys.argv[2])]))
"""


def _repository(folder: Path, untracked: int) -> Path:
    folder.mkdir(parents=True)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main"]
    subprocess.run([*git, "init", "-q"], cwd=folder, check=True)
    (folder / "notes.txt").write_text("".join(f"line {n}\n" for n in range(80)))
    subprocess.run([*git, "add", "notes.txt"], cwd=folder, check=True)
    subprocess.run([*git, "commit", "-qm", "first"], cwd=folder, check=True)
    (folder / "notes.txt").write_text("".join(f"line {n * 2}\n" for n in range(80)))   # a body past 60 lines
    (folder / "staged.txt").write_text("staged\n")
    subprocess.run([*git, "add", "staged.txt"], cwd=folder, check=True)
    for n in range(untracked):
        (folder / f"loose-{n:02}.txt").write_text("loose\n")
    return folder


def _main(repo: Path) -> list[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "BENCH_"))}
    env |= {"BENCH_HOME": str(repo.parent / "main-home"), "BENCH_CWD": str(repo)}
    (repo.parent / "main-home").mkdir()
    done = subprocess.run([str(launcher()), main_python(), "-c", MAIN, str(repo), json.dumps(LINES)], env=env,
                          capture_output=True, text=True, timeout=120, check=True)
    return json.loads(done.stdout.splitlines()[-1])


def _ours(home: Path, repo: Path) -> list[str]:
    home.mkdir()
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                      "  base_url: http://127.0.0.1:9/v1\n")
    store = SessionStore(open_state(home))
    store.create(SessionRecord(id="chat", source="telegram", model="fake-model", started_at=1.0, cwd=str(repo),
                               profile_name="default", user_id=None, system_prompt="sys", tool_surface="[]",
                               billing_provider="custom", billing_base_url="http://127.0.0.1:9/v1"),
                 MessageRecord(role="user", content="hello", timestamp=1.0))
    store.db.close()
    app = assembly.start(Home.at(home))
    try:
        config: Any = yaml.parse((home / "config.yaml").read_text())
        strings = Strings.for_profile(home, config, {})
        host = ServerHost(app.services, SessionId("chat"), dict(os.environ), config, strings, Surface.GATEWAY, home)
        return [dispatch(f"/diff {line}".strip(), host, TABLE).plain()   # type: ignore[arg-type]  # the chat's table
                for line in LINES]
    finally:
        app.close()


@pytest.mark.parametrize("untracked", [2, 17])
def test_a_chats_diff_reads_as_mains_gateway(tmp_path: Path, untracked: int) -> None:
    """Each mode, `--stat`, `session` with checkpoints off; a body past what a chat holds is cut with main's
    note, and more untracked files than a chat lists are counted."""
    theirs = _main(_repository(tmp_path / "main" / "repo", untracked))
    ours = _ours(tmp_path / "new" / "home", _repository(tmp_path / "new" / "repo", untracked))
    assert "```diff\n" in theirs[0] and "truncated" in theirs[0]
    assert ours == theirs
