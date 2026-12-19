"""A config that still declares a timed `session_reset` (core stopped rotating conversations on timers, `main`
1d5d059410): the gateway's start-up names it per profile and `hermes doctor` warns, in `main`'s words
(hermes_cli/session_reset_retirement.py `retired_reset_policy`, `format_notice`; gateway/run_startup.py
`_start_log_retired_session_reset`), unless the plugin that honours it is enabled. Skipped unless `HERMES_BASELINE`
is set."""

import asyncio
import logging
from pathlib import Path

import pytest
from baseline import requires_baseline, run_baseline
from tests.integration.test_gateway_reactions import Agent

from hermes.core.config import session_reset
from hermes.core.home import Home
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.assembly import start, stop

_CODE = r"""
import json, sys
from hermes_cli.session_reset_retirement import format_notice, retired_reset_policy
out = []
for config in json.load(sys.stdin):
    found = retired_reset_policy(config)
    out.append(None if found is None else format_notice(*found))
print(json.dumps(out))
"""

CONFIGS = [
    {},
    {"session_reset": {"mode": "idle", "idle_minutes": 60}},
    {"session_reset": {"mode": " Daily "}},
    {"session_reset": {"mode": "none"}},
    {"gateway": {"session_reset": {"mode": "both"}}},
    {"session_reset": {"mode": "never"}, "gateway": {"session_reset": {"mode": "idle"}}},
    {"session_reset": "idle"},
]


@requires_baseline
def test_the_notice_is_mains() -> None:
    theirs = run_baseline(_CODE, CONFIGS)
    ours = [None if (found := session_reset.retired_policy(config)) is None else session_reset.notice(*found)
            for config in CONFIGS]
    assert ours == theirs


def _started(tmp_path: Path, tree: dict, caplog: pytest.LogCaptureFixture) -> list[str]:
    async def scenario() -> None:
        engine = Agent(tmp_path)
        running = await start(Home.at(tmp_path), {"LOOPBACK_ALLOW_ALL_USERS": "true",
                                                  "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")},
                              {**tree, "loopback": {"home_channel": "c0"}}, {"loopback": {}}, engine=engine,
                              adapters={"loopback": LoopbackAdapter(bot="bot")})
        await stop(running)   # started, so its start-up notices are logged
        running.runtime.app.services.live.join(timeout=5)
        engine.db.close()

    with caplog.at_level(logging.WARNING, logger="hermes.gateway"):
        asyncio.run(scenario())
    return [r.getMessage() for r in caplog.records if "session_reset" in r.getMessage()]


def test_the_gateway_names_a_timed_reset_at_start_up(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    said = _started(tmp_path, {"session_reset": {"mode": "idle"}}, caplog)
    assert said == [f"Profile {Home.at(tmp_path).profile.name}: {session_reset.notice('session_reset', 'idle')}"]


def test_not_when_the_plugin_that_honours_it_is_enabled(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    tree = {"session_reset": {"mode": "idle"}, "plugins": {"enabled": [session_reset.PLUGIN]}}
    assert _started(tmp_path, tree, caplog) == []
