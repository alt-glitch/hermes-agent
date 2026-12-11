"""AC13 / AC16 at the seam between the loop and the model layer: every step of an error's recovery
ladder has exactly one owner, and a failed call is resent only by the step its owner took.

`hermes.model.errors.REASON_LADDERS` gives each failure an ordered ladder of steps. The model
layer (`Caller`) takes `CALLER_STEPS` (wait, refresh, rotate, repair, fall back); the loop takes
`hermes.agent._turn.AGENT_STEPS` (compress, abort). A step both took would charge one failure twice
(two compactions for one overflow, a resend the model layer already made); a step neither took
would end a turn the ladder could still have saved.

Drives a real `Session` (real home and `state.db`, HTTP to the scripted provider) through one turn
whose first call fails with a provider error drawn from the classifier's own phrase table (each
reason's wording at a status it is read under), then answers. With one key, no fallback chain, one
attempt and no recovery cycles, every resend must be explained by exactly one notice: the model
layer's (`Retrying`, `RouteChanged`) or the loop's (a `Compacted` overflow); the loop tries to compact
exactly when the ladder's first step of its own is COMPRESS.
"""
from __future__ import annotations

import json
import os
import tomllib
from importlib import resources
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.e2e import fake_provider

from hermes.agent import Compacted, CompactionStarted, EndReason, Event, Retrying, RouteChanged, Session
from hermes.agent._turn import AGENT_STEPS, agent_step
from hermes.agent.compaction import stated_window
from hermes.agent.compaction._policy import FALLBACK_CONTEXT_LENGTH
from hermes.core.home import Home
from hermes.model import CALLER_STEPS, Action, Reason, classify
from hermes.model.errors import REASON_LADDERS


def _phrases() -> list[tuple[int, str]]:
    """(status, message) for each phrase of the classifier's table, at a status its rule accepts."""
    data = tomllib.loads(resources.files("hermes.model").joinpath("errors.toml").read_text(encoding="utf-8"))
    return [(next(iter(rule.get("statuses", ())), 400), phrase)
            for rule in data["rule"] for phrase in rule["phrases"]]


ERRORS = st.sampled_from(_phrases())
EARLIER = 4
OVERFLOW = (400, "This model's maximum context length is 8192 tokens. However, your messages resulted in 9000 tokens.")


def test_every_ladder_step_has_exactly_one_owner() -> None:
    """Static half: the two owners partition the steps of every ladder."""
    assert not CALLER_STEPS & AGENT_STEPS
    for reason in Reason:
        for step in REASON_LADDERS.get(reason, (Action.ABORT,)):
            assert (step in CALLER_STEPS) != (step in AGENT_STEPS), f"{reason.value}: {step.value}"


def converse(tmp: Path, status: int, message: str) -> tuple[list[dict], list[Event], EndReason]:
    home, work, log = tmp / "home", tmp / "work", tmp / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir()
    # Earlier turns long enough (4 x ~30 KB) that an overflow leaves something to summarize.
    steps = [*({"text": f"reply {n}: " + "word " * 6_000} for n in range(EARLIER)),
             {"status": status, "error": message}, {"text": "answered"}]
    server = fake_provider.serve(steps, log, "## Goal\nAnswer.")
    events: list[Event] = []
    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            "agent:\n  api_max_retries: 1\n  auto_recovery_cycles: 0\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "HERMES_HOME": str(home)}
        with Session.open(Home.at(home), environ=environ, cwd=work) as session:
            for n in range(EARLIER):
                session.run_turn(f"turn {n}")
            result = session.run_turn("now", events.append)
    finally:
        server.shutdown()
        server.server_close()
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    return [b for b in bodies if b.get("tools")], events, result.reason


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(error=ERRORS)
@example(error=OVERFLOW)
@example(error=(400, "invalid signature in thinking block"))
def test_each_resend_is_one_owners_step(tmp_path_factory, error: tuple[int, str]) -> None:
    status, message = error
    reason = classify(status, message).reason
    requests, events, ended = converse(tmp_path_factory.mktemp("ladder"), status, message)
    resends = len(requests) - EARLIER - 1              # the earlier turns and the failed call
    model_steps = sum(isinstance(e, Retrying | RouteChanged) for e in events)
    tried = sum(isinstance(e, CompactionStarted) and e.trigger == "overflow" for e in events)
    compactions = sum(isinstance(e, Compacted) for e in events)
    # The loop's COMPRESS step also asks again when the error stated a smaller window it adopted.
    stated = stated_window(message)
    adopted = int(bool(tried) and not compactions and stated is not None and stated < FALLBACK_CONTEXT_LENGTH)
    assert resends == model_steps + compactions + adopted, (reason.value, resends, model_steps, compactions)
    step = agent_step(REASON_LADDERS.get(reason, (Action.ABORT,)))
    assert tried == (step is Action.COMPRESS), f"{reason.value}: compaction tried {tried} times, ladder {step}"
    assert (ended is EndReason.ANSWER) == (resends > 0), (reason.value, ended)
