"""The tool-call loop guard of one turn (`main`'s agent/tool_guardrails.py, `tool_loop_guardrails.*`).

A pure controller: it watches the turn's calls and answers with typed decisions; the turn loop decides what each
becomes (a note on the result, a refusal in place of the call, the turn's end).

- Warnings never stop a call. The same failing call (same arguments) warns at its 2nd failure, one tool failing with
  different arguments at its 3rd, a read-only tool returning the same result at its 2nd.
- A replay past `hard_stop_after` (5) is not run: it is answered with a steer naming the attempt (`main` 11da2bebc7,
  b44fec404d, 7959b8b116), on every surface; the turn goes on, the iteration budget is the backstop (#96247).
- `same_tool_failure` ends the turn only with `hard_stop_enabled`, which unattended platforms turn on by default
  (`non_interactive_hard_stop_enabled`; ee2147f9e6, 384fc4bf83, 76648a7faf). Per-turn caps on web_search and
  subagents end it on every platform.
- Pollers never count (5fe3154766); a throttled retry is not a replay warning (455e0a7402); a harness refusal is not
  a failure (c962c698f8); a landed edit resets the reads' progress (5f692637c0); repeating 2-4 call cycles are caught
  (1fec70ea48); a byte-identical repeat result of 512+ characters becomes a reference stub from its 2nd repeat;
  execute_code's bookkeeping is ignored in the result hash (0cc43227d9); JSON results are judged by top-level shape.
"""

import enum
import hashlib
import json
import threading
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from hermes.core.config.store import Config
from hermes.tools import throttled, write_landed

IDEMPOTENT_TOOLS = frozenset({
    "read_file", "search_files", "web_search", "web_extract", "session_search", "skill_view", "skills_list",
    "browser_snapshot", "browser_console", "browser_get_images", "tool_search", "tool_describe",
})
# Pollers: re-invoked with identical arguments by design; the identical-call notice never fires for them.
_REPEATABLE = frozenset({"process_manage"})
_REPEATABLE_SUFFIXES = ("_get_result", "_poll")
IDENTICAL_CALL_THRESHOLD = 3          # the Nth consecutive identical (tool, args, result) call draws the notice
_MAX_CYCLE_PERIOD = 4
_CYCLE_HISTORY = 64
STUB_MIN_CHARS = 512                  # a byte-identical repeat at least this long is sent as a reference stub
_STUB_ARGS_PREVIEW = 120
# Their "failure" is normal work output (a red test run, an empty grep): different commands failing never halt.
FAILURE_TOLERANT = frozenset({"terminal", "execute_code", "process_manage", "process", "browser_navigate",
                              "web_extract"})
# A success of one of these is progress: the next retry of a failing call is a new experiment, not a replay.
PROGRESS_RESET = frozenset({
    "write_file", "patch", "terminal", "execute_code", "browser_click", "browser_type", "browser_press",
    "browser_navigate", "process_manage", "process", "delegate_task", "send_message", "cronjob", "cronjob_manage",
    "todo", "todo_list", "memory", "skill_manage",
})
_READ_ONLY_ACTIONS = frozenset({"list", "status", "get", "show", "read", "view", "search", "poll", "wait", "log",
                                "logs", "info", "describe"})
# Tools that change nothing (`main` tools/results.py NO_EFFECT_TOOL_NAMES); unknown, plugin and MCP tools may.
_NO_EFFECT = frozenset({
    "read_file", "search_files", "session_search", "skill_view", "skills_list", "web_extract", "web_search",
    "vision_analyze", "browser_snapshot", "browser_get_images", "browser_console", "read_terminal",
    "read_window_below", "kanban_show", "kanban_list", "kanban_attachments",
})
# Interactive surfaces and supervised loops keep the warn-only default for same_tool_failure.
_ATTENDED = frozenset({"cli", "tui", "desktop", "acp", "subagent", "api_server"})
REFUSAL_KEY = "guardrail_refusal"


class Action(enum.StrEnum):
    ALLOW = "allow"
    WARN = "warn"
    STEER = "steer"     # not run; the turn goes on
    BLOCK = "block"     # not run; the turn ends after this round
    HALT = "halt"       # ran; the turn ends after this round


class Code(enum.StrEnum):
    ALLOW = "allow"
    REPEATED_EXACT_FAILURE_STEER = "repeated_exact_failure_steer"
    IDEMPOTENT_NO_PROGRESS_STEER = "idempotent_no_progress_steer"
    REPEATED_SUCCESSFUL_CALL_STEER = "repeated_successful_call_steer"
    SAME_TOOL_FAILURE_HALT = "same_tool_failure_halt"
    REPEATED_EXACT_FAILURE_WARNING = "repeated_exact_failure_warning"
    SAME_TOOL_FAILURE_WARNING = "same_tool_failure_warning"
    IDEMPOTENT_NO_PROGRESS_WARNING = "idempotent_no_progress_warning"
    IDENTICAL_CALL_STREAK_STEER = "identical_call_streak_steer"
    IDENTICAL_CYCLE_STEER = "identical_cycle_steer"
    LOOP_WEB_SEARCH_CAP = "loop_web_search_cap"
    LOOP_SUBAGENT_CAP = "loop_subagent_cap"


_CHANGE_COURSE = ("Repeating it will not change the outcome. Change your approach (different arguments or a "
                  "different tool) or answer the user with what you already have.")
_MESSAGES: dict[Code, str] = {
    Code.REPEATED_EXACT_FAILURE_STEER: (
        "Not run again: this is attempt {count} of the exact same {tool} call with identical arguments, and every "
        "run failed the same way. " + _CHANGE_COURSE),
    Code.IDEMPOTENT_NO_PROGRESS_STEER: (
        "Not run again: this is attempt {count} of the exact same {tool} call with identical arguments, and every "
        "run returned the same result (already above). " + _CHANGE_COURSE),
    Code.REPEATED_SUCCESSFUL_CALL_STEER: (
        "Not run again: this is attempt {count} of the exact same {tool} call with identical arguments; it already "
        "succeeded, so the action is done and running it again would only duplicate its effect. Take the next step "
        "or answer the user."),
    Code.SAME_TOOL_FAILURE_HALT: (
        "Stopped {tool}: it failed {count} times this turn. Stop retrying the same failing tool path and choose a "
        "different approach."),
    Code.REPEATED_EXACT_FAILURE_WARNING: (
        "{tool} has failed {count} times with identical arguments. This looks like a loop; inspect the error and "
        "change strategy instead of retrying it unchanged."),
    Code.IDEMPOTENT_NO_PROGRESS_WARNING: (
        "{tool} returned the same result {count} times. Use the result already provided or change the query "
        "instead of repeating it unchanged."),
    Code.IDENTICAL_CALL_STREAK_STEER: (
        "This is the {ordinal} consecutive identical call to {tool}: you have now made it {count} times in a row "
        "with identical arguments and it returned the same result each time. " + _CHANGE_COURSE),
    Code.IDENTICAL_CYCLE_STEER: (
        "You have now repeated the same cycle of {period} tool calls (ending with {tool}) {count} times with "
        "identical arguments and identical results. " + _CHANGE_COURSE),
    Code.LOOP_WEB_SEARCH_CAP: (
        "Blocked web_search: this turn has already made {cap} web searches, the per-turn limit. This looks like a "
        "runaway search loop. Work with the results you already have and give the user your answer."),
    Code.LOOP_SUBAGENT_CAP: (
        "Blocked delegate_task: this turn has already spawned {count} subagents (limit {cap}). This looks like a "
        "runaway delegation loop. Finish the work with the results you have and answer the user."),
}
_CALL_NOTICE = ("[hermes note: this is the {ordinal} consecutive identical call to {tool} with identical arguments "
                "returning the same result. Do not repeat it — change arguments, use a different tool, or proceed "
                "with what you have.]")
_CYCLE_NOTICE = ("[hermes note: the last {count} rounds repeated the same cycle of {period} tool calls (ending with "
                 "{tool}) with identical arguments and identical results. Do not repeat the batch — change "
                 "arguments, use a different tool, or proceed with what you have.]")
_SUCCESS_NOTICE = ("[hermes note: this is the {ordinal} consecutive call to {tool} with identical arguments, and "
                   "each one succeeded. The action is already done — repeating it unchanged only duplicates its "
                   "effect. Move on to the next step or report back.]")
HALT_REPLY = ("I stopped retrying because I kept running {tool} {count} times without making progress. The last "
              "result above shows what blocked it. Tell me how you'd like to proceed, or send `continue` and I'll "
              "try a different approach.")


@dataclass(frozen=True, slots=True)
class GuardConfig:
    """`tool_loop_guardrails` as `main` reads it for one platform (nested `warn_after`/`hard_stop_after` win over the
    flat legacy keys; junk or out-of-range values keep the default)."""

    warnings: bool = True
    hard_stop: bool = False
    exact_failure_warn_after: int = 2
    exact_failure_block_after: int = 5
    same_tool_failure_warn_after: int = 3
    same_tool_failure_halt_after: int = 8
    no_progress_warn_after: int = 2
    no_progress_block_after: int = 5
    max_web_searches: int = 50          # 0: no cap
    max_subagents: int = 50
    stall_guards: bool = True           # `agent.stall_guards`: the identical-call notices and stubs

    @classmethod
    def read(cls, config: Config, platform: str) -> GuardConfig:
        data = config.get(("tool_loop_guardrails",), None)
        data = data if isinstance(data, Mapping) else {}
        d = cls()
        warnings = _as_bool(data.get("warnings_enabled"), d.warnings)
        hard_stop = _as_bool(data.get("hard_stop_enabled"), d.hard_stop)
        if _as_bool(data.get("non_interactive_hard_stop_enabled"), True) and _unattended(platform):
            hard_stop = True

        def threshold(flat: str, section: str, key: str, default: int) -> int:
            nested = data.get(section)
            value = nested.get(key, data.get(flat)) if isinstance(nested, Mapping) else data.get(flat)
            return _int_at_least(value, default, 1)

        caps = data.get("loop_caps")
        caps = caps if isinstance(caps, Mapping) else {}
        return cls(
            warnings=warnings, hard_stop=hard_stop,
            exact_failure_warn_after=threshold("exact_failure_warn_after", "warn_after", "exact_failure", 2),
            same_tool_failure_warn_after=threshold("same_tool_failure_warn_after", "warn_after", "same_tool_failure",
                                                   3),
            no_progress_warn_after=threshold("no_progress_warn_after", "warn_after", "idempotent_no_progress", 2),
            exact_failure_block_after=threshold("exact_failure_block_after", "hard_stop_after", "exact_failure", 5),
            same_tool_failure_halt_after=threshold("same_tool_failure_halt_after", "hard_stop_after",
                                                   "same_tool_failure", 8),
            no_progress_block_after=threshold("no_progress_block_after", "hard_stop_after", "idempotent_no_progress",
                                              5),
            max_web_searches=_int_at_least(caps.get("max_web_searches"), 50, 0),
            max_subagents=_int_at_least(caps.get("max_subagents"), 50, 0),
            stall_guards=bool(config.get(("agent", "stall_guards"), True)))


@dataclass(frozen=True, slots=True)
class Signature:
    """A tool and its canonical arguments, hashed (no argument value is kept)."""

    tool: str
    args_hash: str

    @classmethod
    def of(cls, tool: str, args: dict[str, Any]) -> Signature:
        return cls(tool, _sha256(_canonical(args)))


NO_CALL = Signature("", "")   # no streak running


@dataclass(frozen=True, slots=True)
class Decision:
    action: Action = Action.ALLOW
    code: Code = Code.ALLOW
    message: str = ""
    tool: str = ""
    count: int = 0
    signature: Signature | None = None

    @property
    def runs(self) -> bool:
        return self.action in (Action.ALLOW, Action.WARN)

    @property
    def ends_turn(self) -> bool:
        return self.action in (Action.BLOCK, Action.HALT)

    def note(self) -> str:
        """The bracketed line a warn, steer or halt adds to a result."""
        label = {Action.HALT: "Tool loop hard stop", Action.STEER: "Tool loop steer"}.get(self.action,
                                                                                         "Tool loop warning")
        return f"[{label}: {self.code}; count={self.count}; {self.message}]"

    def refusal(self) -> str:
        """The result a call that is not run gets. A steer is a harness refusal: nothing failed."""
        meta: dict[str, Any] = {"action": self.action.value, "code": self.code.value, "message": self.message,
                                "tool_name": self.tool, "count": self.count}
        if self.signature is not None:
            meta["signature"] = {"tool_name": self.signature.tool, "args_hash": self.signature.args_hash}
        body: dict[str, Any] = {"error": self.message, "guardrail": meta}
        if self.action is Action.STEER:
            body.update({"error": self.note(), REFUSAL_KEY: True})
        return json.dumps(body, ensure_ascii=False)


type Signal = Literal["repeated_tool_call", "loop_detected"]
type Detector = Literal["exact_failure", "idempotent_no_progress", "identical_call_streak", "identical_cycle",
                        "same_tool_failure", "subagent_cap", "web_search_cap"]
type Mark = tuple[Signal, Detector]
"""What `main` meters for a guard verdict: (signal, detector)."""

# Decision codes and streak kinds to the detector `main` meters them under (shared_metrics_harness._GUARD_DETECTORS).
DETECTORS: dict[str, Detector] = {
    **dict.fromkeys(("repeated_exact_failure_steer", "repeated_exact_failure_warning"), "exact_failure"),
    **dict.fromkeys(("idempotent_no_progress_steer", "idempotent_no_progress_warning"), "idempotent_no_progress"),
    **dict.fromkeys(("same_tool_failure_halt", "same_tool_failure_warning"), "same_tool_failure"),
    "identical_call_streak_steer": "identical_call_streak", "identical_call_streak": "identical_call_streak",
    "identical_cycle_steer": "identical_cycle", "identical_cycle": "identical_cycle",
    "loop_web_search_cap": "web_search_cap", "loop_subagent_cap": "subagent_cap",
}


def mark(signal: Signal, code: str) -> tuple[Mark, ...]:
    """The metered mark for *code*, or none for a detector `main` does not meter."""
    return ((signal, DETECTORS[code]),) if code in DETECTORS else ()


@dataclass(frozen=True, slots=True)
class Observation:
    """What an identical-call streak adds: `notice` after the result, `stub` in place of a byte-identical one;
    `marks` what it meters."""

    notice: str | None = None
    stub: str | None = None
    marks: tuple[Mark, ...] = ()


@dataclass(frozen=True, slots=True)
class Guarded:
    """What the guard does to a result that ran: `stub` replaces its text (a byte-identical repeat), then each of
    `notes` joins it as its own paragraph, in order."""

    stub: str | None = None
    notes: tuple[str, ...] = ()
    marks: tuple[Mark, ...] = ()

    def apply(self, text: str) -> str:
        return "".join((self.stub if self.stub is not None else text, *("\n\n" + note for note in self.notes)))


@dataclass(slots=True)
class LoopGuard:
    """One turn's controller. Thread-safe: a parallel round asks it from several threads."""

    config: GuardConfig = field(default_factory=GuardConfig)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _exact: dict[Signature, int] = field(default_factory=dict)
    _same_tool: dict[str, set[Signature]] = field(default_factory=dict)   # distinct failing calls per tool
    _progressed: dict[Signature, bool] = field(default_factory=dict)      # a mutation landed since it last failed
    _no_progress: dict[Signature, tuple[str, int]] = field(default_factory=dict)
    _success_sig: Signature = field(default_factory=lambda: NO_CALL)
    _success_result: str = ""
    _success_count: int = 0
    _halt: Decision | None = None
    _streak_sig: Signature = field(default_factory=lambda: NO_CALL)
    _streak_result: str = ""
    _streak_count: int = 0
    _streak_first_call: str = ""
    _history: deque[tuple[Signature, str, bool]] = field(default_factory=lambda: deque(maxlen=_CYCLE_HISTORY))
    _web_searches: int = 0
    _subagents: int = 0

    @property
    def halt(self) -> Decision | None:
        """The first decision that ends the turn, once the round is answered."""
        return self._halt

    def before(self, tool: str, args: dict[str, Any]) -> Decision:
        with self._lock:
            return self._before(tool, args)

    def after(self, tool: str, args: dict[str, Any], result: str, *, failed: bool) -> Decision:
        with self._lock:
            return self._after(tool, args, result, failed)

    def observe(self, tool: str, args: dict[str, Any], result: str | None, *, call_id: str = "",
                failed: bool = False) -> Observation:
        """The identical-call streak for a call that ran; *result* None for a result with pictures."""
        with self._lock:
            return self._observe(tool, args, result, call_id, failed)

    def answer(self, tool: str, args: dict[str, Any], result: str, *, failed: bool, call_id: str = "",
               pictures: bool = False) -> Guarded:
        """Everything the guard adds to the result of a call that ran (`main`'s _append_guardrail_observation):
        the decision after it, then the identical-call streak, observed on the result as the tool returned it. A
        result with pictures never forms a streak and is never replaced by a stub."""
        decision = self.after(tool, args, result, failed=failed)
        seen = self.observe(tool, args, None if pictures else result, call_id=call_id, failed=failed) \
            if self.config.stall_guards else Observation()
        notes = [decision.note()] if decision.action in (Action.WARN, Action.HALT) and decision.message else []
        if seen.notice:
            notes.append(seen.notice)
        signal: Signal = "repeated_tool_call" if decision.action is Action.WARN else "loop_detected"
        marks = mark(signal, decision.code) if decision.action in (Action.WARN, Action.HALT) else ()
        return Guarded(None if pictures else seen.stub, tuple(notes), (*marks, *seen.marks))

    def _decide(self, action: Action, code: Code, signature: Signature, count: int, *, message: str | None = None,
                **fmt: object) -> Decision:
        tool = signature.tool
        text = message if message is not None else _MESSAGES[code].format(tool=tool, count=count, **fmt)
        decision = Decision(action, code, text, tool, count, signature)
        if decision.ends_turn and self._halt is None:
            self._halt = decision
        return decision

    def _before(self, tool: str, args: dict[str, Any]) -> Decision:
        signature = Signature.of(tool, args)
        if signature != self._success_sig:
            self._success_sig, self._success_count = NO_CALL, 0
        elif self._tracks_replay(tool, args) and self._success_count >= self.config.no_progress_block_after:
            self._success_count += 1
            return self._decide(Action.STEER, Code.REPEATED_SUCCESSFUL_CALL_STEER, signature, self._success_count)
        exact = 0 if self._progressed.get(signature) else self._exact.get(signature, 0)
        if exact >= self.config.exact_failure_block_after:
            self._exact[signature] = exact + 1
            return self._decide(Action.STEER, Code.REPEATED_EXACT_FAILURE_STEER, signature, exact + 1)
        record = self._no_progress.get(signature) if tool in IDEMPOTENT_TOOLS else None
        if record is not None and record[1] >= self.config.no_progress_block_after:
            self._no_progress[signature] = (record[0], record[1] + 1)
            return self._decide(Action.STEER, Code.IDEMPOTENT_NO_PROGRESS_STEER, signature, record[1] + 1)
        return self._cap(tool, args, signature) or Decision(tool=tool, signature=signature)

    def _cap(self, tool: str, args: dict[str, Any], signature: Signature) -> Decision | None:
        """A per-turn cap reached refuses the call before it runs; delegate_task's control actions spawn nothing."""
        if tool == "web_search":
            if self.config.max_web_searches and self._web_searches >= self.config.max_web_searches:
                return self._decide(Action.BLOCK, Code.LOOP_WEB_SEARCH_CAP, signature, self._web_searches,
                                    cap=self.config.max_web_searches)
            self._web_searches += 1
        elif tool == "delegate_task":
            cap = self.config.max_subagents
            spawned = _spawns(args) if cap else 0
            if spawned and self._subagents >= cap:
                return self._decide(Action.BLOCK, Code.LOOP_SUBAGENT_CAP, signature, self._subagents, cap=cap)
            self._subagents += spawned
        return None

    def _after(self, tool: str, args: dict[str, Any], result: str, failed: bool) -> Decision:
        signature = Signature.of(tool, args)
        warnings = self.config.warnings
        if failed:
            self._success_sig, self._success_count = NO_CALL, 0
            if self._progressed.pop(signature, False):
                self._exact.pop(signature, None)
            rate_limited = throttled(result)
            exact = self._exact[signature] = self._exact.get(signature, 0) + 1
            failing = self._same_tool.setdefault(tool, set())
            failing.add(signature)
            same = len(failing)
            self._no_progress.pop(signature, None)
            if self.config.hard_stop and tool not in FAILURE_TOLERANT \
                    and same >= self.config.same_tool_failure_halt_after:
                return self._decide(Action.HALT, Code.SAME_TOOL_FAILURE_HALT, signature, same)
            if warnings and not rate_limited and exact >= self.config.exact_failure_warn_after:
                return self._decide(Action.WARN, Code.REPEATED_EXACT_FAILURE_WARNING, signature, exact)
            if warnings and same >= self.config.same_tool_failure_warn_after:
                return self._decide(Action.WARN, Code.SAME_TOOL_FAILURE_WARNING, signature, same,
                                    message=_recovery_hint(tool, same))
            return Decision(tool=tool, count=exact)

        self._exact.pop(signature, None)
        self._same_tool.pop(tool, None)
        if tool in PROGRESS_RESET or write_landed(tool, result):
            self._progressed.update(dict.fromkeys(self._exact, True))
            self._same_tool.clear()
            self._no_progress.clear()
        replay = _replay_hash(result) if self._tracks_replay(tool, args) else None
        if replay is None:
            self._success_sig, self._success_count = NO_CALL, 0
        elif (signature, replay) == (self._success_sig, self._success_result):
            self._success_count += 1
        else:
            self._success_sig, self._success_result, self._success_count = signature, replay, 1
        if tool not in IDEMPOTENT_TOOLS:
            self._no_progress.pop(signature, None)
            return Decision(tool=tool)
        digest = _result_hash(result, tool)
        previous = self._no_progress.get(signature)
        repeats = previous[1] + 1 if previous is not None and previous[0] == digest else 1
        self._no_progress[signature] = (digest, repeats)
        if warnings and repeats >= self.config.no_progress_warn_after:
            return self._decide(Action.WARN, Code.IDEMPOTENT_NO_PROGRESS_WARNING, signature, repeats)
        return Decision(tool=tool, count=repeats)

    def _tracks_replay(self, tool: str, args: dict[str, Any]) -> bool:
        """Whether an identical-arguments success counts toward the successful-replay streak: only calls that change
        something and are not pollers, drivers of a live page or read-only actions."""
        action = args.get("action")
        return not (tool in IDEMPOTENT_TOOLS or tool in _NO_EFFECT or tool in FAILURE_TOLERANT or repeatable(tool)
                    or _drives_live_ui(tool)
                    or (isinstance(action, str) and action.strip().lower() in _READ_ONLY_ACTIONS))

    def _observe(self, tool: str, args: dict[str, Any], result: str | None, call_id: str,
                 failed: bool) -> Observation:
        signature = Signature.of(tool, args)
        digest = _result_hash(result, tool) if result is not None else ""
        if result is not None and (signature, digest) == (self._streak_sig, self._streak_result):
            self._streak_count += 1
        else:
            self._streak_sig = signature if result is not None else NO_CALL
            self._streak_result = digest
            self._streak_count = 1 if result is not None else 0
            self._streak_first_call = call_id
        count = self._streak_count
        notice: str | None = None
        kind = ""
        steer: Decision | None = None
        if not repeatable(tool) and count >= IDENTICAL_CALL_THRESHOLD:
            notice, kind = _CALL_NOTICE.format(ordinal=_ordinal(count), tool=tool), "identical_call_streak"
            if count >= self.config.no_progress_block_after:
                steer = self._decide(Action.STEER, Code.IDENTICAL_CALL_STREAK_STEER, signature, count,
                                     ordinal=_ordinal(count))
        if result is not None:
            self._history.append((signature, digest, repeatable(tool)))
        else:
            self._history.clear()
        if notice is None and result is not None and (cycle := self._cycle()) is not None:
            period, laps = cycle
            notice, kind = _CYCLE_NOTICE.format(count=laps, period=period, tool=tool), "identical_cycle"
            if laps >= self.config.no_progress_block_after:
                steer = self._decide(Action.STEER, Code.IDENTICAL_CYCLE_STEER, signature, laps, period=period)
        successes = self._success_count if signature == self._success_sig else 0
        if notice is None and not failed and successes >= IDENTICAL_CALL_THRESHOLD:
            notice = _SUCCESS_NOTICE.format(ordinal=_ordinal(successes), tool=tool)
        stub = None
        if result is not None and count >= 2 and not failed and len(result) >= STUB_MIN_CHARS:
            stub = self._stub(tool, args)
        marks = mark("loop_detected", steer.code) if steer is not None else mark("repeated_tool_call", kind)
        if steer is not None:
            notice = steer.note()   # the steer supersedes the notice it escalates
        return Observation(notice, stub, marks)

    def _cycle(self) -> tuple[int, int] | None:
        """(period, laps) of a repeating identical cycle of 2..4 calls ending at the latest call; a cycle made only
        of pollers is legitimate waiting."""
        history = self._history
        for period in range(2, _MAX_CYCLE_PERIOD + 1):
            if len(history) < period * IDENTICAL_CALL_THRESHOLD:
                continue
            laps = 1
            while True:
                base = len(history) - period * (laps + 1)
                if base < 0 or not all(history[base + i][:2] == history[len(history) - period + i][:2]
                                       for i in range(period)):
                    break
                laps += 1
            if laps >= IDENTICAL_CALL_THRESHOLD:
                if all(history[len(history) - period + i][2] for i in range(period)):
                    continue
                return period, laps
        return None

    def _stub(self, tool: str, args: dict[str, Any]) -> str:
        preview = _canonical(args)
        if len(preview) > _STUB_ARGS_PREVIEW:
            preview = preview[:_STUB_ARGS_PREVIEW] + "…"
        ref = f" (tool_call_id {self._streak_first_call})" if self._streak_first_call else ""
        return (f"[hermes note: this result is byte-identical to the {tool} result earlier this turn{ref}. Refer to "
                f"that result; it has not changed. Args: {preview}]")


def repeatable(tool: str) -> bool:
    """A poller: exempt from the identical-call notice."""
    return tool in _REPEATABLE or tool.endswith(_REPEATABLE_SUFFIXES)






def _unattended(platform: str) -> bool:
    return bool(platform.strip()) and platform.strip().lower() not in _ATTENDED


def _recovery_hint(tool: str, count: int) -> str:
    common = (f"{tool} has failed {count} times this turn. This looks like a loop. Do not switch to text-only "
              "replies; keep using tools, but diagnose before retrying. First inspect the latest error/output and "
              "verify your assumptions. ")
    if tool == "terminal":
        return common + ("For terminal failures, run a small diagnostic such as `pwd && ls -la` in the same tool, "
                         "then try an absolute path, a simpler command, a different working directory, or a "
                         "different tool such as read_file/write_file/patch.")
    return common + ("Try different arguments, a narrower query/path, an absolute path when relevant, or a different "
                     "tool that can make progress. If the blocker is external, report the blocker after one "
                     "diagnostic attempt instead of repeating the same failing path.")


def _ordinal(count: int) -> str:
    return f"{count}{'th' if 11 <= count % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(count % 10, 'th')}"


def _drives_live_ui(tool: str) -> bool:
    return tool == "computer_use" or tool.rpartition("__")[2].startswith("browser_")


def _spawns(args: dict[str, Any]) -> int:
    if str(args.get("action") or "").strip().lower() in ("list", "steer", "stop"):
        return 0
    tasks = args.get("tasks")
    return len(tasks) if isinstance(tasks, list) and tasks else 1


_IDENTIFIER_KEYS = frozenset({"id", "ids", "uuid", "guid", "url", "uri", "href", "link", "etag", "timestamp",
                              "created", "updated"})
_IDENTIFIER_SUFFIXES = ("_id", "_ids", "_url", "_uri", "_at", "_ts", "Id", "Ids", "Url", "At")


def _without_identifiers(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_identifiers(v) for k, v in value.items()
                if not (isinstance(k, str) and (k.lower() in _IDENTIFIER_KEYS or k.endswith(_IDENTIFIER_SUFFIXES)))}
    if isinstance(value, list):
        return [_without_identifiers(v) for v in value]
    return value


def _replay_hash(result: str) -> str:
    """A success's fingerprint for the replay streak: identifier fields dropped (a re-posted comment matches)."""
    parsed = _loads(result or "")
    return _sha256(result or "") if parsed is None else _sha256(_canonical(_without_identifiers(parsed)))


def _result_hash(result: str, tool: str) -> str:
    parsed = _loads(result or "")
    if parsed is None:
        return _sha256(result or "")
    if tool == "execute_code" and isinstance(parsed, dict):
        parsed = {k: v for k, v in parsed.items() if k != "duration_seconds"}
        kernel = parsed.get("kernel")
        if isinstance(kernel, dict):
            parsed["kernel"] = {k: v for k, v in kernel.items() if k != "execution_count"}
    return _sha256(_canonical(parsed))


def _loads(text: str) -> Any:
    """`main`'s safe_json_loads: the parsed value, or None for text that is not JSON."""
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()


_BOOL_WORDS = {w: True for w in ("1", "true", "yes", "on", "enabled")} | {
    w: False for w in ("0", "false", "no", "off", "disabled")}


def _as_bool(value: object, default: bool) -> bool:
    if isinstance(value, (bool, int, float)):
        return bool(value)
    if isinstance(value, str):
        return _BOOL_WORDS.get(value.strip().lower(), default)
    return default


def _int_at_least(value: object, default: int, minimum: int) -> int:
    if not isinstance(value, (int, float, str)):
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return parsed if parsed >= minimum else default

