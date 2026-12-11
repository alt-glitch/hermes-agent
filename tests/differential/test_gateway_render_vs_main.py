"""What a chat is told when a background process ends: `hermes.gateway.delivery.render.process_finished` against
`main`'s own functions, byte for byte, over generated processes (commands with newlines and runs of spaces,
long commands, exit codes, signals, a lost process, outputs with blank lines, long tails, durations across the
minute and hour boundaries) in each `display.background_process_notifications` mode.

`main`: `gateway/run.py` `_format_concise_process_notification` (concise; the header of the other modes) and
`gateway/run_notifications.py` `_format_process_final_message` (the header plus `gateway.background.final_output`
over the last 1,000 characters of the redacted output). Its `exit_code` for a signal or a lost process is the one
`hermes.core.background.exit_code` renders from the state (`main`'s receipts).

Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""

import random

from baseline import requires_baseline, run_baseline

from hermes.core.background import Exited, Lost, Output, Process, Running, Signalled, StartedBy, Watch, exit_code
from hermes.core.units import epoch_seconds
from hermes.gateway.delivery.render import PROCESS_NOTICES, ProcessNotices, process_finished

_CODE = r"""
import json, sys
from gateway.run import _format_concise_process_notification
from agent.i18n import t
out = []
for case in json.load(sys.stdin):
    if case["mode"] == "off" or (case["mode"] == "error" and case["code"] in (0, None)):
        out.append(None)
        continue
    output = case["output"][-1000:]
    if case["mode"] == "concise":
        out.append(_format_concise_process_notification("proc_1", case["command"], case["code"], output,
                                                        duration_seconds=case["seconds"]))
        continue
    header = _format_concise_process_notification("proc_1", case["command"], case["code"], "",
                                                  duration_seconds=case["seconds"])
    out.append(t("gateway.background.final_output", header=header, output=output.strip()) if output.strip()
               else header)
print(json.dumps(out))
"""

COMMANDS = ["npm run build", "python -m http.server 8000", "  sleep 5 &&\n  echo done  ", "", "x" * 120,
            "make test | tee log.txt", "echo `date`"]
OUTPUTS = ["", "ok\n", "line 1\n\nline 2\n   \nline 3\nline 4\nline 5\nline 6\nError: boom\n", "y" * 3000,
           "Traceback (most recent call last):\n  File \"a.py\", line 1\nValueError: bad\n", "\n\n\n"]


def _cases(count: int) -> list[tuple[Process, ProcessNotices, dict[str, object]]]:
    rng = random.Random(11)
    out = []
    for n in range(count):
        started = 1_700_000_000.0 + n
        seconds = rng.choice([0.4, 7.9, 59.99, 60.0, 61.5, 3599.0, 3600.0, 7322.0])
        at = epoch_seconds(started + seconds)
        state = rng.choice([Exited(code=0, at=at), Exited(code=rng.choice([1, 2, 127]), at=at),
                            Signalled(signal=15, code=-15, stopped_by="user", at=at),
                            Signalled(signal=9, code=-9, stopped_by=None, at=at), Lost(cause="backend_gone", at=at)])
        command, output = rng.choice(COMMANDS), rng.choice(OUTPUTS)
        mode = rng.choice(PROCESS_NOTICES)
        process = Process(id="proc_000000000001", command=command, cwd="/tmp", backend="local", pty=False,
                          started_by=StartedBy(session="s", turn=1), started_at=epoch_seconds(started), notify=False,
                          heartbeat_s=0, persist=False, state=state,
                          output=Output(seen=len(output), kept=len(output), tail=output[-2000:], tail_cut=0,
                                        truncated=False), watch=Watch(patterns=()))
        out.append((process, mode, {"command": command, "code": exit_code(state), "output": output[-2000:],
                              "seconds": seconds, "mode": mode}))
    return out


@requires_baseline
def test_a_finished_process_reads_in_the_chat_as_mains_does() -> None:
    cases = _cases(400)
    expected = run_baseline(_CODE, [case for _process, _mode, case in cases])
    for (process, mode, case), theirs in zip(cases, expected, strict=True):
        assert process_finished(process, mode) == theirs, case

