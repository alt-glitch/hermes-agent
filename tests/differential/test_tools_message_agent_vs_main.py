"""`message_agent`'s decisions against `main`'s: every refusal it gives before anything is sent, and the signature
it puts on what it sends, on a generated Bot Mode install (the default profile and three named ones, one with a
Bot Mode title that a second shares as a display name, and a registered peer one profile's title collides with).

`main`'s tool is called as its agent calls it from a Bot Chat (`tools.message_agent_tool.message_agent_tool` with
an agent whose session title is "Bot Chat"); every case is refused, or (a local teammate with no live gateway
owning its Bot Chat) answered "not sent, safe to resend", so nothing is delivered on either side. This tree's
answer must be `main`'s (the delivery id's value aside).
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from tests.differential.baseline import requires_baseline, run_baseline

from hermes.core.home import Home
from hermes.tools.bots import relay
from hermes.tools.bots.message import Sender, message_agent, no_owner
from hermes.tools.bots.roster import Roster

HERMES = Path(sys.executable).with_name("hermes")
pytestmark = requires_baseline

CASES = [
    {"target": "scribe", "message": "  "},
    {"target": "scribe", "message": "x" * 16001},
    {"target": "scribe", "message": "x" * 15990, "constraints": "short", "expecting": "a list"},
    {"target": "", "message": "hello"},
    {"target": "a,b,c,d,e,f,g,h,i", "message": "hello"},
    {"target": "hermes", "message": "hello"},
    {"target": "default", "message": "hello"},
    {"target": "nobody", "message": "hello"},
    {"target": "Dr. Who?", "message": "hello"},
    {"target": "ghost/agent", "message": "hello"},
    {"target": "spark", "message": "hello"},
    {"target": "Helper", "message": "hello"},
    # Through the desktop relay (a roster in the sender's own folder): a name on two connections is refused with
    # the forms that reach each; an '@' name no connection answers to resolves on this install.
    {"target": "writer", "message": "hello"},
    {"target": "nobody@mini", "message": "hello"},
]
REMOTE = [{"profile": "writer", "handle": "writer", "connection_id": "mini"},
          {"profile": "writer", "handle": "writer", "connection_id": "box", "title": "Night Writer"}]

MAIN = """
import json, sys
from types import SimpleNamespace
from tools.message_agent_tool import message_agent_tool
from bots.roster_probe import _display_name, _handle, _roster, _hermes_root
from pathlib import Path
home, cases = json.load(sys.stdin)
agent = SimpleNamespace(_session_title_hint="Bot Chat", _bot_mode_protocol=True, persistence=None, session_id="s1",
                        _turn_author=None)
out = [message_agent_tool(agent=agent, **case) for case in cases]
root = _hermes_root(Path(home)); names = [n for n, _ in _roster(root)]
me = Path(home).name if Path(home).parent.name == "profiles" else "default"
out.append(f"Message from 🤖 {_display_name(me, Path(home), names)} (@{_handle(me, names)}): ")
print(json.dumps(out))
"""


def _install(root: Path) -> Path:
    root.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(root)}
    for name in ("scribe", "researcher", "ops"):
        assert subprocess.run([str(HERMES), "profile", "create", name], env=env, capture_output=True).returncode == 0
    bots = "ui_meta:\n  hermes-bots:\n    title: {}\n"
    (root / "profile.yaml").write_text(bots.format("Chief"))
    (root / "profiles" / "scribe" / "profile.yaml").write_text(bots.format("Helper"))
    (root / "profiles" / "researcher" / "profile.yaml").write_text(bots.format("Spark") + "display_name: Helper\n")
    (root / "config.yaml").write_text("bot_peers:\n  spark:\n    url: http://spark.lan:8377\n")
    return root / "profiles" / "ops"


def test_refusals_and_signature_are_mains(tmp_path: Path) -> None:
    home = _install(tmp_path / "root")
    relay.write_roster(home, REMOTE, time.time())
    main = run_baseline(MAIN, [str(home), CASES], home=str(home))
    roster = Roster.of(Home.at(home))
    sender = Sender(roster, roster.peers(), relay.live_roster(home, time.time()))

    ours = [message_agent(sender, case, no_owner) for case in CASES]
    for case, theirs, mine in zip(CASES, main, ours, strict=False):
        theirs, mine = json.loads(theirs), json.loads(mine)
        if "delivery_id" in theirs:  # a local teammate with no live owner here: not sent, on both sides
            assert len(mine.pop("delivery_id")) == len(theirs.pop("delivery_id")) == 64
        assert mine == theirs, case
    assert sender.signature(True) == main[-1]
