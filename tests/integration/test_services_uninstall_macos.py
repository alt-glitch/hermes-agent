"""`hermes uninstall` on macOS: every gateway LaunchAgent of the account goes, under both label schemes `main`
installed (`ai.hermes.gateway*`, and older builds' `io.nousresearch.hermes-agent.gateway*`), each booted out of
launchd before its plist is removed, so no agent respawns a gateway after the code is gone (`main` #62209,
`_remove_launchd_gateway`). No macOS here: `launchctl` is a stand-in on PATH that records each call and whether
the plist was still there; everything else is the real filesystem."""

import os
from pathlib import Path

from hermes.services.uninstall import code

_LAUNCHCTL = """#!/bin/sh
state=absent; [ -e "$2" ] && state=present
echo "$* $state" >> "{log}"
"""

def test_every_gateway_launch_agent_is_booted_out_then_removed(tmp_path: Path) -> None:
    account = tmp_path / "account"
    agents = account / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    ours = ["ai.hermes.gateway.plist", "ai.hermes.gateway-work.plist", "io.nousresearch.hermes-agent.gateway.plist"]
    for name in [*ours, "com.example.other.plist"]:
        (agents / name).write_text("<plist/>")
    stand_in, log = tmp_path / "bin", tmp_path / "launchctl.log"
    stand_in.mkdir()
    (stand_in / "launchctl").write_text(_LAUNCHCTL.format(log=log))
    (stand_in / "launchctl").chmod(0o755)
    home = account / ".hermes"
    (home / "hermes-agent").mkdir(parents=True)
    install = code.Install(home / "hermes-agent", home, home, account, {"PATH": f"{stand_in}:/usr/bin:/bin"},
                           platform="darwin")
    lines: list[str] = []

    assert code.perform(install, lines.append, full=False)

    assert sorted(p.name for p in agents.iterdir()) == ["com.example.other.plist"]
    for name in ours:
        assert f"✓ Removed macOS gateway service ({agents / name})" in lines
    assert "→ No gateway service or processes found" not in lines
    uid = os.getuid()
    calls = log.read_text().splitlines()
    for name in sorted(ours):
        label = name.removesuffix(".plist")
        assert f"bootout gui/{uid}/{label} absent" in calls
        assert f"bootout user/{uid}/{label} absent" in calls
        assert f"unload {agents / name} present" in calls  # unloaded while its plist is still there
    assert len(calls) == 9
