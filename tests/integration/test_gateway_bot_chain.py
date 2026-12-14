"""The chain gate on real Bot Chat turns (main's agent/bot_chain.py): hops only the runtime writes, the hop cap, the
same ask twice refused, the reply rule and the one reply path.

main's fixes it keeps: #137027 (hop count in the author envelope, cap gateway.bot_loop_guard.max_hops), #144789 (a
reply to the bot that messaged you is notify-only), #95074 (one reply path: the answer to a teammate's message goes
back in the final response, never as a second message).
"""

from collections.abc import Callable
from contextlib import ExitStack, closing
from pathlib import Path

from tests.integration.test_gateway_reactions import Agent

from hermes.core.config.views import GatewayBotLoopGuardSection
from hermes.core.home import Home, ProfileId
from hermes.gateway.bots import botchat
from hermes.gateway.bots.chain import LIMIT, REPEATED, Chains
from hermes.gateway.bots.door import ONE_REPLY_PATH, GatewayDoor
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.host import App, Ended, Host, Job, start
from hermes.rpc.methods import Send
from hermes.rpc.types import RequestId
from hermes.tools.bots.message import Gate, Route

type Act = Callable[[str, Job], None]


class Scripted(Agent):
    """A Bot Chat agent that, mid-turn, does what the test asks of its door."""

    def __init__(self, home: Path, name: str, act: Act) -> None:
        super().__init__(home)
        self.name, self.act = name, act

    def run(self, job: Job, host: Host) -> Ended:
        self.act(self.name, job)
        return super().run(job, host)


def test_hops_cap_the_chain_and_a_person_starts_a_new_one(tmp_path: Path) -> None:
    apps: dict[str, App] = {}
    chains = {name: Chains(lambda: GatewayBotLoopGuardSection.parse({"max_hops": 3})) for name in ("default", "eve",
                                                                                                    "sam")}
    seen: list[tuple[str, str, Gate]] = []

    def door(name: str, job: Job) -> GatewayDoor:
        return GatewayDoor(apps[name], job.session, apps.get, tmp_path, lambda: None, chains[name])

    def send(name: str, job: Job, to: str, body: str) -> Gate:
        gate = door(name, job)
        verdict = gate.gate([Route("local", to, f"@{to}")], body)
        seen.append((name, to, verdict))
        if verdict.refusal is None and to not in verdict.refused:
            gate.deliver(Route("local", to, f"@{to}"), f"Message from 🤖 {name}: {body}", to not in verdict.notify_only)
        return verdict

    def act(name: str, job: Job) -> None:
        if name == "default" and job.text.startswith("go"):
            send(name, job, "eve", "plan the beds")
        elif name == "default" and "sam" in job.text:
            send(name, job, "eve", "sam says the soil is fine")   # its bot turn runs at hop 3: this is hop 4
        elif name == "eve":
            send(name, job, "default", "here is the plan")        # the author: one reply path
            send(name, job, "sam", "check the soil")              # hop 2
            send(name, job, "sam", "check the soil")              # hop 3, the same ask again
        elif name == "sam":
            send(name, job, "default", "soil is fine")            # hop 3
            send(name, job, "default", "water on Friday")         # hop 4 > 3

    with ExitStack() as stack:
        for name in ("default", "eve", "sam"):
            home = Home.at(tmp_path) if name == "default" else Home.of(tmp_path, ProfileId.parse(name))
            home.path.mkdir(parents=True, exist_ok=True)
            engine = Scripted(home.path, name, act)
            stack.enter_context(closing(engine.db))
            apps[name] = stack.enter_context(closing(start(home, engine=engine)))
        chat = session_ref(botchat.ensure(apps["default"].services.state))
        services = apps["default"].services
        services.live.send(Send(session=chat, request=RequestId("go-1"), text="go ask eve"),
                           lambda key: services.catalog.get(key) is not None)
        for _ in range(4):   # each hop starts the next profile's turn
            for app in apps.values():
                app.services.live.join(5)
        # Each profile's turn runs on its own thread: compare what each sender was told, not the interleaving.
        verdicts = sorted((name, to, v.refusal or "", v.refused.get(to, ""), to in v.notify_only)
                          for name, to, v in seen)
        assert verdicts == sorted([
            ("default", "eve", "", "", False),
            ("eve", "default", "", ONE_REPLY_PATH.format(label="@default"), False),
            ("eve", "sam", "", "", False),
            ("eve", "sam", "", REPEATED, False),
            ("sam", "default", "", "", False),
            ("sam", "default", LIMIT.format(max_hops=3), "", False),
            ("default", "eve", LIMIT.format(max_hops=3), "", False),
        ])
        # A person's next message starts a new chain: the same words go out again.
        seen.clear()
        services.live.send(Send(session=chat, request=RequestId("go-2"), text="go ask eve again"),
                           lambda key: services.catalog.get(key) is not None)
        services.live.join(5)
        assert next((n, t, v.refusal, v.refused.get(t)) for n, t, v in seen) == ("default", "eve", None, None)
