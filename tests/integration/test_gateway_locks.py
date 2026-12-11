"""What names a bot for the one-holder lock (`PlatformSpec.lock`): where no credential names it
(an IRC nick on a server, a Signal account behind a shared daemon, a WhatsApp session directory),
the identity `connect` found does, so two profiles with the same bot are refused and two with
different bots on one server both run. `main` locked `server:nickname` for IRC and the account for
Signal; the run-2 lock took the first configuration value (`IRC_SERVER`, `WHATSAPP_ENABLED=true`),
so two bots on one server, or every WhatsApp profile, shared one lock.

`_supervise.supervise` with real kernel leases and loopback adapters standing in for the bots.
"""

import asyncio
from pathlib import Path

from hermes.core.secret import Secret
from hermes.gateway.process.supervisor import supervise
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.supervisor import supervise

TOKEN = Secret("irc.example:6667")


async def _sink(_inbound: object) -> None:
    return None


def _contend(tmp_path: Path, first: str, second: str, lock: str) -> str | None:
    async def scenario() -> str | None:
        one, two = LoopbackAdapter(bot=first), LoopbackAdapter(bot=second)
        held = asyncio.Event()
        holder = asyncio.create_task(supervise("irc", one, _sink, token=TOKEN, locks=tmp_path,
                                               commands=(), connected=lambda _i: held.set(), lock=lock))
        await held.wait()
        try:
            contender = asyncio.create_task(supervise("irc", two, _sink, token=TOKEN, locks=tmp_path,
                                                      commands=(), connected=lambda _i: None, lock=lock))
            done, _ = await asyncio.wait({contender}, timeout=3)
            if not done:
                await two.close()
                await contender
                return None
            return contender.result()
        finally:
            await one.close()
            await holder

    return asyncio.run(scenario())


def test_one_identity_one_holder(tmp_path: Path) -> None:
    refused = _contend(tmp_path / "a", "irc.example:hermes", "irc.example:hermes", "identity")
    assert refused is not None and "already serving this irc bot" in refused


def test_two_bots_on_one_server_both_run(tmp_path: Path) -> None:
    assert _contend(tmp_path / "b", "irc.example:hermes", "irc.example:athena", "identity") is None
    refused = _contend(tmp_path / "c", "irc.example:hermes", "irc.example:athena", "token")   # run 2's lock
    assert refused is not None and "already serving this irc bot token" in refused
