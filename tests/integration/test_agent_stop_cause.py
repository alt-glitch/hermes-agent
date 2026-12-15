"""Who stopped a turn is kept apart from a person pressing Stop (harness invariant 22).

Real `Session`s against the scripted provider. `main` 6a99766424 (#112647): a cron run stopped by the scheduler, a
turn aborted by a watchdog, a lost lease "all read as a human pressing stop, and the investigation went to the wrong
subsystem"; since then the exit reason is `interrupted_by_system(<issuer>)` between steps and
`interrupted_during_api_call(<issuer>)` when the stop cut a model call (agent/interrupt_control.py), and a person's
stop stays `interrupted_by_user` / `interrupted_during_api_call`. 027f587ea4: a shutdown never relabels a person's
Stop already pending (here: the first stop's cause stays).
"""

from pathlib import Path

import pytest
from tests.integration.test_agent_session import provider

from hermes.agent import EndReason, Event, MessageStarted, Session, ToolFinished, ToolStarted
from hermes.model.cancel import Stop, StopIssuer

CRON = Stop.by(StopIssuer.CRON, "cron run stopped")
SLEEP = {"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 30"}}]}


def stopped(tmp_path: Path, steps: list[dict], at: type, *stops: Stop) -> tuple[str, str]:
    """Run one turn, stopping it with *stops* (in order) when the event *at* is emitted: (exit reason, error)."""
    with (provider(tmp_path, steps) as (home, environ, _log),
          Session.open(home, environ=environ, cwd=tmp_path / "work") as session):
        def stop(event: Event) -> None:
            if isinstance(event, at):
                for each in stops:
                    session.interrupt(each)

        result = session.run_turn("go", stop)
    assert result.reason is EndReason.INTERRUPTED
    return result.exit_reason, result.error


@pytest.mark.parametrize(("stop", "expected"), [
    (Stop(), "interrupted_during_api_call"),
    (CRON, "interrupted_during_api_call(cron_run_stopped)"),
    (Stop.by(StopIssuer.SHUTDOWN), "interrupted_during_api_call(gateway_shutdown)"),
])
def test_a_stop_that_cuts_the_model_call_names_who_stopped_it(tmp_path: Path, stop: Stop, expected: str) -> None:
    assert stopped(tmp_path, [{"text": "too late", "delay": 30}], MessageStarted, stop) == (expected, stop.reason)


@pytest.mark.parametrize(("stop", "expected"), [
    (Stop(), "interrupted_by_user"),
    (CRON, "interrupted_by_system(cron_run_stopped)"),
])
def test_a_stop_during_a_command_names_who_stopped_it(tmp_path: Path, stop: Stop, expected: str) -> None:
    assert stopped(tmp_path, [SLEEP], ToolStarted, stop) == (expected, stop.reason)


def test_a_shutdown_after_a_persons_stop_does_not_relabel_it(tmp_path: Path) -> None:
    shutdown = Stop.by(StopIssuer.SHUTDOWN, "the server is shutting down")
    assert stopped(tmp_path, [SLEEP], ToolStarted, Stop(), shutdown) == ("interrupted_by_user", "interrupted")


def test_a_command_cut_by_a_stop_is_marked_stopped_and_keeps_mains_status(tmp_path: Path) -> None:
    """terminal (W3)'s R9 case: Esc during `sleep` answers `[Command interrupted]` (exit 130), and the call read
    `succeeded` on the wire. The call says it returned because of the stop (the wire shows `interrupted`); its
    status stays main's reading of the result, which the REPL, metering and the stored row's codec follow."""
    events: list[Event] = []
    with (provider(tmp_path, [SLEEP]) as (home, environ, _log),
          Session.open(home, environ=environ, cwd=tmp_path / "work") as session):
        def stop(event: Event) -> None:
            events.append(event)
            if isinstance(event, ToolStarted):
                session.interrupt()

        assert session.run_turn("go", stop).reason is EndReason.INTERRUPTED
    [finished] = [e for e in events if isinstance(e, ToolFinished)]
    assert finished.stopped and "[Command interrupted]" in finished.content
