"""AC9: each accepted /steer reaches the model exactly once, as its own user row right after a
complete tool run, or is handed back (`TurnResult.unsent_steers`) when the turn ended first.

Drives a real `Session` (real home, `state.db`, real terminal tool, real HTTP to the scripted
provider) through generated turns of zero to three tool rounds ending in text, with steers sent
from the host's event sink at generated moments: when a tool starts, when one finishes, while
the final reply streams, and after the turn ended (refused: nothing to steer). Some steers carry a
picture (harness invariant 31): it lands on the same row as its words, sent as the route takes
pictures, or comes back with them.
"""

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.e2e import fake_provider

from hermes.agent import Event, Session, TextDelta, ToolFinished, ToolStarted, Upload
from hermes.agent.conversation import wire
from hermes.agent.conversation.parts import Message, UserMessage
from hermes.core.home import Home

MOMENTS = st.lists(st.sampled_from(["tool_started", "tool_finished", "text", "after"]), max_size=5)
# 1x1 PNG
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def run(tmp: Path, rounds: int, moments: list[str], cut: bool = False, pictures: frozenset[int] = frozenset(),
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
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
                                          "agent:\n  image_input_mode: native\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "HERMES_HOME": str(home)}
        with Session.open(Home.at(home), environ=environ, cwd=work) as session:
            pending = list(moments)

            def steer() -> None:
                n = len(accepted)
                text = f"steer {n}"
                if n in pictures:
                    picture = work / f"shot-{n}.png"
                    picture.write_bytes(PNG)
                    accepted[text] = session.steer(text, uploads=(Upload(f"u{n}", picture.name, "image/png"),),
                                                   pictures=(picture,))
                else:
                    accepted[text] = session.steer(text)

            def sink(event: Event) -> None:
                kind = {ToolStarted: "tool_started", ToolFinished: "tool_finished", TextDelta: "text"}.get(type(event))
                if pending and pending[0] == kind:
                    steer()
                    pending.pop(0)

            result = session.run_turn("go", sink)
            for moment in pending:
                if moment == "after":
                    steer()
            rows = [_row(row, typed) for row, typed in zip(session.transcript.messages, session.transcript.typed,
                                                            strict=True)]
    finally:
        server.shutdown()
        server.server_close()
    return rows, result.unsent_steers, accepted


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(rounds=st.integers(0, 3), moments=MOMENTS, cut=st.booleans(),
       pictures=st.frozensets(st.integers(0, 4), max_size=3))
@example(rounds=1, moments=["tool_started", "text", "after"], cut=False, pictures=frozenset())
@example(rounds=1, moments=["text"], cut=True, pictures=frozenset())  # `main` a7800e13f5: pending at a request
                                                                      # with no tool-result tail
@example(rounds=2, moments=["tool_started", "tool_started", "tool_finished"], cut=False,
         pictures=frozenset({1}))   # words and a picture taken at one boundary share one row
def test_each_steer_is_delivered_once_or_handed_back(tmp_path_factory, rounds: int, moments: list[str],
                                                     cut: bool, pictures: frozenset[int]) -> None:
    rows, unsent, accepted = run(tmp_path_factory.mktemp("steer"), rounds, moments, cut, pictures)
    for n, (text, ok) in enumerate(accepted.items()):
        carriers = [i for i, row in enumerate(rows)
                    if row["role"] == "user" and text in _lines(row["content"])]
        if not ok:
            assert not carriers and text not in unsent, f"{text} was refused but still went somewhere"
            continue
        assert len(carriers) + unsent.count(text) == 1, f"{text}: delivered {len(carriers)}, returned {unsent}"
        for i in carriers:
            assert rows[i - 1]["role"] == "tool", f"{text} not right after a tool run"
            assert rows[i]["content"].startswith('<hermes-notice kind="steer"')
            assert rows[i]["display_kind"] == "steer"
            if n in pictures:   # the picture is on the row its words are on, sent to the model as a picture
                assert any(image.endswith(f"shot-{n}.png") for image in _pictures(rows[i])), f"{text} lost its picture"
    assert json.dumps(rows)  # the transcript stayed JSON (a valid request was sent each time)


def _lines(content: object) -> list[str]:
    return content.splitlines() if isinstance(content, str) else []


def _row(row: Mapping[str, Any], typed: Message) -> dict[str, Any]:
    """A row as it is stored (a user row's columns; its pictures' paths) beside its role."""
    if not isinstance(typed, UserMessage):
        return {"role": row["role"], "content": row.get("content")}
    stored = wire.stored(typed)
    return {"role": "user", "content": stored.content, "display_kind": stored.display_kind,
            "pictures": [image.named for image in typed.images]}


def _pictures(row: Mapping[str, Any]) -> list[str]:
    return list(row.get("pictures") or ())
