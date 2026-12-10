"""`hermes -z PROMPT`: one turn on a new session, the final reply on stdout, nothing else.

Exit 0 when the model answered, 1 when the turn failed, 2 when a flag asks for something this
build cannot do yet (said on stderr before anything runs), 130 on Ctrl-C. No gateway is started:
nothing a one-shot prints depends on one.
"""
from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from hermes.agent.events import EndReason
from hermes.agent.session import Session, SessionOptions
from hermes.core.home import Home
from hermes.model import RouteError

FAILED_TURN_NOTICE = "Your request was not processed. Send it again if you still want me to carry it out."
PARTIAL_FAILED_TURN_NOTICE = ("This turn did not complete. Some actions may already have run; verify their effects "
                              "before resending.")

# Flags whose feature has no code in this build yet; running without it would quietly do less.
_NOT_YET = (("skills", "--skills"), ("usage_file", "--usage-file"), ("checkpoints", "--checkpoints"),
            ("accept_hooks", "--accept-hooks"))


def run(prompt: str, home: Home, options: SessionOptions, *, environ: Mapping[str, str], cwd: Path) -> int:
    missing = [flag for field, flag in _NOT_YET if getattr(options, field)]
    if missing:
        sys.stderr.write(f"hermes: {', '.join(missing)} is not supported by this build yet\n")
        return 2
    options = replace(options, source="oneshot", oneshot=True)
    try:
        session = Session.open(home, environ=environ, cwd=cwd, options=options)
    except RouteError as error:
        sys.stderr.write(f"hermes: {error}\n")
        return 1
    with session:
        result = session.run_turn(prompt)
    if result.reason is EndReason.ANSWER or (result.reason is EndReason.BUDGET and result.text):
        sys.stdout.write(result.text + "\n")
        sys.stdout.flush()
        return 0
    if result.reason is EndReason.MODEL_ERROR and result.text:
        # As `main`: the failure in words on stdout, then the turn's boundary notice; exit 2.
        notice = PARTIAL_FAILED_TURN_NOTICE if result.api_calls else FAILED_TURN_NOTICE
        sys.stdout.write(f"{result.text}\n\n{notice}\n")
        sys.stdout.flush()
        return 2
    sys.stderr.write(f"hermes: {result.error or result.reason.value}\n")
    return 130 if result.reason is EndReason.INTERRUPTED else 1
