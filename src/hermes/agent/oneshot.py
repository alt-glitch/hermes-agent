"""`hermes -z PROMPT`: one turn on a new session (or a resumed one), the final reply on stdout, nothing else.

Exit codes as `main` (`hermes_cli/oneshot.py:_oneshot_exit_code`): 0 when the turn completed with a
reply, 1 when it completed with no text, 2 when it failed or stopped short (the iteration cap) or no requested skill
can be loaded (said on stderr before a request), 130 on Ctrl-C. No
gateway is started: nothing a one-shot prints depends on one. `--usage-file` gets `main`'s JSON usage
report, written whatever the outcome.
"""

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from hermes.agent.events import EndReason, Event, TurnResult, UsageReported
from hermes.agent.failures import closed
from hermes.agent.session import Session, SessionOptions
from hermes.core.estop import Estop, paused_reply
from hermes.core.home import Home
from hermes.core.ids import new_local_session_id
from hermes.core.json import JsonObject
from hermes.model import RouteError, RouteProblem
from hermes.plugins import left_core_hint
from hermes.store import HistoryMissing
from hermes.tools.knowledge.skills.preload import Unavailable


def run(prompt: str, home: Home, options: SessionOptions, *, environ: Mapping[str, str], cwd: Path,
        resume: str | None = None, reserved: str | None = None) -> int:
    """One turn on a new conversation, on the stored one *resume* names (its frozen route and directory),
    or on the row *reserved* for a title (`-c NAME --create-if-missing`: the turn fills it)."""
    options = local_chat(replace(options, source="oneshot", oneshot=True, hygiene=True))
    try:
        session = (Session.resume(home, resume, environ=environ, options=options) if resume else
                   Session.open(home, environ=environ, cwd=cwd, options=options,
                                session_id=reserved or new_local_session_id()))
    except Unavailable as error:
        sys.stderr.write(f"hermes: {error}\n")
        _write_usage(options.usage_file, {"failed": True, "failure": str(error)})
        return 2
    except RouteError as error:
        if error.problem is RouteProblem.UNSUPPORTED and (hint := left_core_hint(home, error.provider)):
            # A provider that left `main`'s core with no plugin here: `main`'s words, on stdout, exit 2.
            told = closed(f"⚠️ Unknown provider '{error.provider}'.\n\n{hint}", partial=False)
            sys.stdout.write(told + "\n")
            _write_usage(options.usage_file, {"failed": True, "failure": told})
            return 2
        return _not_opened(options, str(error))  # names an unloaded previous-API plugin the provider comes from
    except HistoryMissing as error:
        return _not_opened(options, str(error))  # the missing messages
    tally = _Tally()
    with session:
        if (held := paused_reply(Estop.of(home))) is not None:
            # `hermes pause` holds new turns on every surface (`main`'s gateway refuses the one-shot's turn so): the
            # notice on stdout, nothing sent, exit 2 as for any turn that did not complete.
            _write_usage(options.usage_file, _held_report(session.id, held))
            session.finish("closed")
            sys.stdout.write(f"{held}\n")
            sys.stdout.flush()
            return 2
        result = session.run_turn(prompt, tally)
        _write_usage(options.usage_file, tally.report(session, result))
        session.finish("closed")   # the one-shot's conversation ends with its process (plugins' session.end)
    stopped_short = result.reason in (EndReason.BUDGET, EndReason.TRUNCATED)
    if result.reason is EndReason.ANSWER or (stopped_short and result.text):
        sys.stdout.write(result.text + "\n")
        sys.stdout.flush()
        if stopped_short:
            return 2  # `completed: false` (the iteration cap, a reply still cut), whatever it printed
        return 0 if result.text.strip() else 1
    if result.reason is EndReason.ERROR:
        # As `main`: its words on stdout, and the turn counts as incomplete, not failed (exit 0)
        sys.stdout.write(f"{result.notice}\n")
        sys.stdout.flush()
        return 0
    if result.reason in (EndReason.MODEL_ERROR, EndReason.TRUNCATED) and result.notice:
        # As `main`: the failure in words on stdout, closed by the turn's boundary notice; exit 2.
        sys.stdout.write(f"{result.notice}\n")
        sys.stdout.flush()
        return 2
    sys.stderr.write(f"hermes: {result.error or result.reason.value}\n")
    return 130 if result.reason is EndReason.INTERRUPTED else 1


def local_chat(options: SessionOptions) -> SessionOptions:
    """Keep local history under its originating surface and the OS user's identity.

    Only the gateway can issue a local route and its matching policy receipt. A route
    without that receipt prevents the original app from adopting this history on
    resume (session_rules/legacy_local.py, validate_legacy_row).
    """
    user = f"uid:{os.getuid()}" if hasattr(os, "getuid") else None
    return replace(options, user_id=user, chat=None)


# The `--usage-file` report's counters per side task, as `main` sums them (`_AUX_COUNTERS`).
_AUX = ("api_calls", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens",
        "estimated_cost_usd")


@dataclass(slots=True)
class _Tally:
    """The turn's model usage as its replies report it (`UsageReported`)."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    reasoning: int = 0

    def __call__(self, event: Event) -> None:
        if isinstance(event, UsageReported):
            usage = event.usage
            # `main`'s report counts the whole prompt as input, the cache's reads and writes beside it (its
            # sessions row leaves them out: `Usage.input_tokens`); measured against `main`, item 66's differential.
            self.input += usage.prompt_tokens
            self.output += usage.completion_tokens
            self.cache_read += usage.cache_read_tokens
            self.cache_write += usage.cache_write_tokens
            self.reasoning += usage.reasoning_tokens

    def report(self, session: Session, result: TurnResult) -> dict[str, Any]:
        """`main`'s report (`hermes_cli/oneshot.py:_write_usage_file`). No price table is known for any
        route yet, so the cost is `main`'s "unknown" (what it reports for an unpriced model); a failed
        call reports what `main`'s failure result carries (no cost, counters null)."""
        route, failed = session.route, result.reason is EndReason.MODEL_ERROR
        cut = result.reason is EndReason.TRUNCATED
        if failed:
            counters: dict[str, Any] = {
                "estimated_cost_usd": None, "cost_status": None, "cost_source": None, "input_tokens": 0,
                "output_tokens": 0, "cache_read_tokens": None, "cache_write_tokens": None, "reasoning_tokens": None,
                "total_tokens": None}
        else:
            counters = {
                "estimated_cost_usd": 0.0, "cost_status": "unknown", "cost_source": "none", "input_tokens": self.input,
                "output_tokens": self.output, "cache_read_tokens": self.cache_read,
                "cache_write_tokens": self.cache_write, "reasoning_tokens": self.reasoning,
                "total_tokens": self.input + self.output}
        report: dict[str, Any] = {
            **counters, "api_calls": result.api_calls + (1 if failed else 0), "model": route.model,
            "provider": route.provider or "custom", "session_id": session.id,
            "completed": result.reason is EndReason.ANSWER, "partial": cut,
            "interrupted": result.reason is EndReason.INTERRUPTED, "turn_exit_reason": result.exit_reason or None,
            "failed": failed or result.reason is EndReason.TRUNCATED, "service_tier": None}
        totals = dict.fromkeys(_AUX, 0)
        report["auxiliary"] = {**totals, "total_tokens": 0, "by_task": {}}
        cost = report["estimated_cost_usd"]
        report["total_including_auxiliary"] = {"estimated_cost_usd": cost, "total_tokens": report["total_tokens"] or 0,
                                               "api_calls": report["api_calls"]}
        if failed:
            report["failure"] = result.error.split(": ", 1)[-1] if result.failure is None else _failure(result)
        return report


# `main`'s report keys (hermes_cli/oneshot.py `_USAGE_KEYS`), each null when no turn ran.
_USAGE_KEYS = ("estimated_cost_usd", "cost_status", "cost_source", "input_tokens", "output_tokens", "cache_read_tokens",
               "cache_write_tokens", "reasoning_tokens", "total_tokens", "api_calls", "model", "provider", "session_id",
               "completed", "partial", "interrupted", "turn_exit_reason")


def _held_report(session_id: str, notice: str) -> JsonObject:
    """`main`'s report for a turn the pause refused: no counters, not completed, failed with the notice."""
    return {**dict.fromkeys(_USAGE_KEYS), "session_id": session_id, "completed": False, "interrupted": False,
            "failed": True, "service_tier": None, "failure": notice}


def _failure(result: TurnResult) -> str:
    classified = result.failure
    assert classified is not None
    return f"HTTP {classified.status}: {classified.message}" if classified.status else classified.message


def _not_opened(options: SessionOptions, message: str) -> int:
    """The conversation could not be opened: *message* on stderr and in the usage file, exit 1."""
    sys.stderr.write(f"hermes: {message}\n")
    _write_usage(options.usage_file, {"failed": True, "failure": message})
    return 1


def _write_usage(path: str | None, report: dict[str, Any]) -> None:
    """Best effort, as `main`: a broken write never masks the run's own outcome."""
    if not path:
        return
    try:
        out = Path(path).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError:
        pass
