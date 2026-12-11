"""AC9: each accepted /steer reaches the model exactly once, as its own user row right after a
complete tool run, or is handed back (`TurnResult.unsent_steers`) when the turn ended first.

Drives a real `Session` (real home, `state.db`, real terminal tool, real HTTP to the scripted
provider) through generated turns of zero to three tool rounds ending in text, with steers sent
from the host's event sink at generated moments: when a tool starts, when one finishes, while
the final reply streams, and after the turn ended (refused: nothing to steer).
"""

import json
import os
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.e2e import fake_provider

from hermes.agent import Event, Session, TextDelta, ToolFinished, ToolStarted
from hermes.core.home import Home

MOMENTS = st.lists(st.sampled_from(["tool_started", "tool_finished", "text", "after"]), max_size=5)


def run(tmp: Path, rounds: int, moments: list[str], cut: bool = False,
        ) -> tuple[list[dict], tuple[str, ...], dict[str, bool]]:
    home, work = tmp / "home", tmp / "work"
    home.mkdir(parents=True)
    work.mkdir()
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": f"printf r{n}"}}]} for n in range(rounds)]
    # *cut*: the answer first comes cut by the output cap, so the turn asks again after a continuation
    # notice (a request whose tail is not a tool result).
    final = [{"text": "finished", "finish": "length"}, {"text": " now"}] if cut else [{"text": "finished now"}]
    server = fake_provider.serve([*steps, *final], tmp / "log.jsonl")
    accepted: dict[str, bool] = {}
    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "HERMES_HOME": str(home)}
        with Session.open(Home.at(home), environ=environ, cwd=work) as session:
            pending = list(moments)

            def sink(event: Event) -> None:
                kind = {ToolStarted: "tool_started", ToolFinished: "tool_finished", TextDelta: "text"}.get(type(event))
                if pending and pending[0] == kind:
                    text = f"steer {len(accepted)}"
                    accepted[text] = session.steer(text)
                    pending.pop(0)

            result = session.run_turn("go", sink)
            for moment in pending:
                if moment == "after":
                    text = f"steer {len(accepted)}"
                    accepted[text] = session.steer(text)
            rows = list(session.transcript.messages)
    finally:
        server.shutdown()
        server.server_close()
    return rows, result.unsent_steers, accepted


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(rounds=st.integers(0, 3), moments=MOMENTS, cut=st.booleans())
@example(rounds=1, moments=["tool_started", "text", "after"], cut=False)
@example(rounds=1, moments=["text"], cut=True)  # `main` a7800e13f5: pending at a request with no tool-result tail
def test_each_steer_is_delivered_once_or_handed_back(tmp_path_factory, rounds: int, moments: list[str],
                                                     cut: bool) -> None:
    rows, unsent, accepted = run(tmp_path_factory.mktemp("steer"), rounds, moments, cut)
    for text, ok in accepted.items():
        carriers = [i for i, row in enumerate(rows) if row["role"] == "user" and f"\n{text}\n" in row["content"]]
        if not ok:
            assert not carriers and text not in unsent, f"{text} was refused but still went somewhere"
            continue
        assert len(carriers) + unsent.count(text) == 1, f"{text}: delivered {len(carriers)}, returned {unsent}"
        for i in carriers:
            assert rows[i - 1]["role"] == "tool", f"{text} not right after a tool run"
            assert rows[i]["content"].startswith('<hermes-notice kind="steer"')
    assert json.dumps(rows)  # the transcript stayed JSON (a valid request was sent each time)
