"""`hermes -z PROMPT`: one turn on a new session, the final reply on stdout, nothing else.

Exit codes as `main` (`hermes_cli/oneshot.py:_oneshot_exit_code`): 0 when the turn completed with a
reply, 1 when it completed with no text, 2 when it failed or stopped short (the iteration cap) or a flag
asks for something this build cannot do yet (said on stderr before anything runs), 130 on Ctrl-C. No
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
from hermes.agent.session import Session, SessionOptions
from hermes.core.home import Home
from hermes.core.ids import SessionId, new_local_session_id
from hermes.model import RouteError

# Flags whose feature has no code in this build yet; running without it would quietly do less.
_NOT_YET = (("skills", "--skills"), ("accept_hooks", "--accept-hooks"))


def run(prompt: str, home: Home, options: SessionOptions, *, environ: Mapping[str, str], cwd: Path) -> int:
    missing = [flag for field, flag in _NOT_YET if getattr(options, field)]
    if missing:
        sys.stderr.write(f"hermes: {', '.join(missing)} is not supported by this build yet\n")
        return 2
    session_id = new_local_session_id()
    options = local_chat(replace(options, source="oneshot", oneshot=True), session_id)
    try:
        session = Session.open(home, environ=environ, cwd=cwd, options=options, session_id=session_id)
    except RouteError as error:
        message = str(error)  # names an unloaded previous-API plugin the provider comes from (`setup`)
        sys.stderr.write(f"hermes: {message}\n")
        _write_usage(options.usage_file, {"failed": True, "failure": message})
        return 1
    tally = _Tally()
    with session:
        result = session.run_turn(prompt, tally)
        _write_usage(options.usage_file, tally.report(session, result))
    stopped_short = result.reason in (EndReason.BUDGET, EndReason.TRUNCATED)
    if result.reason is EndReason.ANSWER or (stopped_short and result.text):
        sys.stdout.write(result.text + "\n")
        sys.stdout.flush()
        if stopped_short:
            return 2  # `completed: false` (the iteration cap, a reply still cut), whatever it printed
        return 0 if result.text.strip() else 1
    if result.reason is EndReason.MODEL_ERROR and result.notice:
        # As `main`: the failure in words on stdout, closed by the turn's boundary notice; exit 2.
        sys.stdout.write(f"{result.notice}\n")
        sys.stdout.flush()
        return 2
    sys.stderr.write(f"hermes: {result.error or result.reason.value}\n")
    return 130 if result.reason is EndReason.INTERRUPTED else 1


def local_chat(options: SessionOptions, session_id: SessionId) -> SessionOptions:
    """*options* for a conversation of the local user at this terminal (`hermes`, `chat -q`, `-z`): id
    *session_id* (`local-` and 64 hex digits, as `main` names one), owned by `uid:<uid>`, filed under its
    surface (`cli`, `oneshot`) with no chat route, so `main` can continue it.

    `main` files its own with a route (`chat_id` = the id, `session_key` `agent:main:local:dm:<id>`, a
    `local` origin) beside a creation receipt only its gateway writes (`state_meta`
    `gateway.local_policy.v1:<id>`: the frozen launch policy). A routed row without that receipt is
    refused on every resume (`storage_unavailable`: `authorize` sends a `local-` chat id to
    `restore_local_session`, whose `local_receipt` finds no receipt). A routeless row under a local
    surface's label is old local history `main` adopts on its first resume, writing its receipt and
    route then (`session_rules/legacy_local.py:validate_legacy_row`; the label `local` is not one)."""
    user = f"uid:{os.getuid()}" if hasattr(os, "getuid") else None
    return replace(options, user_id=user, chat=None, filed_as=None)


# The `--usage-file` report's counters per side task, as `main` sums them (`_AUX_COUNTERS`).
_AUX = ("api_calls", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens",
        "estimated_cost_usd")


@dataclass(slots=True)
class _Tally:
    """The turn's model usage as its replies report it (`UsageReported`)."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    reasoning: int = 0

    def __call__(self, event: Event) -> None:
        if isinstance(event, UsageReported):
            usage = event.usage
            # `main`'s input tokens leave out what the cache served (`usage_pricing.normalize_usage`).
            self.input += max(0, usage.prompt_tokens - usage.cache_read_tokens)
            self.output += usage.completion_tokens
            self.cache_read += usage.cache_read_tokens
            self.reasoning += usage.reasoning_tokens

    def report(self, session: Session, result: TurnResult) -> dict[str, Any]:
        """`main`'s report (`hermes_cli/oneshot.py:_write_usage_file`). No price table is known for any
        route yet, so the cost is `main`'s "unknown" (what it reports for an unpriced model); a failed
        call reports what `main`'s failure result carries (no cost, counters null)."""
        route, failed = session.route, result.reason is EndReason.MODEL_ERROR
        cut = result.reason is EndReason.TRUNCATED and bool(result.text)   # `main`'s partial result: a reply still cut
        if failed:
            counters: dict[str, Any] = {
                "estimated_cost_usd": None, "cost_status": None, "cost_source": None, "input_tokens": 0,
                "output_tokens": 0, "cache_read_tokens": None, "cache_write_tokens": None, "reasoning_tokens": None,
                "total_tokens": None}
        else:
            counters = {
                "estimated_cost_usd": 0.0, "cost_status": "unknown", "cost_source": "none", "input_tokens": self.input,
                "output_tokens": self.output, "cache_read_tokens": self.cache_read, "cache_write_tokens": 0,
                "reasoning_tokens": self.reasoning, "total_tokens": self.input + self.output}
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


def _failure(result: TurnResult) -> str:
    classified = result.failure
    assert classified is not None
    return f"HTTP {classified.status}: {classified.message}" if classified.status else classified.message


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
