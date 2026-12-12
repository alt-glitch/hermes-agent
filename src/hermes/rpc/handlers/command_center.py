"""The desktop's Command Center and System pages, bound to the serving profile."""

import os
import stat
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from typing import TYPE_CHECKING

from hermes.core import liveness
from hermes.core.log_tail import Filters, path_of, tail
from hermes.core.profiles.ownership import marker
from hermes.core.redact import Mode, Redactor
from hermes.rpc import methods as m
from hermes.rpc.server import Call, Fail, Handlers
from hermes.store import usage

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.USAGE_SUMMARY)(summary)
    handlers.add(m.LOGS_READ)(logs)
    handlers.add(m.GATEWAY_RESTART)(restart)


def summary(call: Call[Services], params: m.UsageWindow) -> m.UsageSummary:
    if not 1 <= params.days <= 36500:
        raise Fail("invalid_params", "Choose a period from 1 to 36500 days.", path="$.days")
    window = usage.Window(time.time() - params.days * 86400, None)
    history = call.services.state.read(lambda conn: usage.read(conn, window))
    models: Counter[str] = Counter()
    skills = Counter(item.skill for item in history.skill_calls)
    daily: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    calls, inputs, outputs = 0, 0, 0
    for session, row in usage.attributed(history):
        tokens = row.tokens
        inputs += tokens.input
        outputs += tokens.output
        calls += row.api_call_count
        models[row.model or "unknown"] += tokens.input + tokens.output
        if session.started_at is not None:
            try:
                day = datetime.fromtimestamp(session.started_at).date().isoformat()
            except (OverflowError, ValueError, OSError):
                continue
            daily[day][0] += tokens.input
            daily[day][1] += tokens.output

    def ranks(counts: Counter[str]) -> tuple[m.UsageCount, ...]:
        return tuple(m.UsageCount(name=name, count=n) for name, n in counts.most_common() if n)

    return m.UsageSummary(sessions=len(history.sessions), api_calls=calls, input_tokens=inputs, output_tokens=outputs,
                          daily=tuple(m.DailyUsage(date=day, input_tokens=a, output_tokens=b)
                                      for day, (a, b) in sorted(daily.items())),
                          models=ranks(models), skills=ranks(skills),
                          tools=tuple(m.UsageCount(name=k, count=n) for k, n in usage.tool_totals(history)))


def logs(call: Call[Services], params: m.ReadLogs) -> m.LogLines:
    if params.lines < 1:
        raise Fail("invalid_params", "Choose a positive line count.", path="$.lines")
    home = call.services.home
    path = path_of(params.file, home)
    limit = min(params.lines, 500)
    level = None if params.level == "all" else params.level.upper()
    needle = params.search.casefold()
    try:
        if path.parent.is_symlink():
            raise Fail("conflict", "The logs folder is a symbolic link.")
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            raise Fail("conflict", "This log is a symbolic link.")
        if not stat.S_ISREG(mode):
            raise Fail("conflict", "This log is not a regular file.")
        lines = tail(path, 2000 if needle else limit, Filters(level=level))
    except FileNotFoundError:
        return m.LogLines(lines=())
    except OSError:
        raise Fail("conflict", "Could not read the selected log.") from None
    mask = Redactor()
    text = mask.redact("".join(lines), Mode(force=True, egress=True, urls=True))
    return m.LogLines(lines=tuple(line for line in text.splitlines() if needle in line.casefold())[-limit:])


def restart(call: Call[Services], params: m.Empty) -> m.Ok:
    """A short-lived command restarts the gateway, which may itself be serving this request.
    The caller confirms completion by reconnecting and checking the new server's epoch.
    """
    home = call.services.home
    if owner := marker(home):
        raise Fail("conflict", owner.message())
    if liveness.gateway(home.path) is None:
        raise Fail("conflict", "No running gateway for this profile.")
    env = {**os.environ, "HERMES_HOME": str(home.path)}
    try:
        with (home.mkdir("logs") / "gateway.log").open("ab") as log:
            subprocess.Popen([sys.executable, "-m", "hermes.gateway", "--restart"], env=env,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                             creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    except OSError:
        raise Fail("internal", "Could not start the gateway restart command.") from None
    return m.Ok()
