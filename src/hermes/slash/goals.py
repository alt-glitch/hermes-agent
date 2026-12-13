"""Standing goals (`/goal`): an objective that stays active across turns. After each turn a judge
model (`auxiliary.goal_judge`) decides whether it is done; while it is not, the next turn is a plain
user message asking the agent to continue (nothing in the system prompt or the tools changes, so the
prompt cache holds). Judge failures fail open (`continue`); the turn budget is the backstop, and a
judge that keeps failing pauses the goal and says which setting to fix.

The state is `main`'s, row for row: `state_meta` key `goal:<session id>`, the JSON `main`'s
`hermes_cli/goals.py` `GoalState` writes, so a goal set by either version keeps running in the other.
The texts are `main`'s (`goal_texts.json`). Quality gates and wait barriers are kept in the row as
`main` wrote them; this build does not run them yet.
"""

import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
from importlib.resources import files
from typing import Any

from hermes.core import units
from hermes.core.config.views import GoalsSection
from hermes.core.ids import SessionId
from hermes.model import ModelError, RouteError
from hermes.store import state_meta
from hermes.store.db import Database

DEFAULT_MAX_TURNS = 20
JUDGE_TIMEOUT = units.seconds(30.0)
JUDGE_MAX_TOKENS = 4096   # reasoning models spend hidden tokens before the verdict; `auxiliary.goal_judge.max_tokens`
_RESPONSE_SNIPPET = 4000
_MAX_PARSE_FAILURES = 3
_MAX_TRANSPORT_FAILURES = 5
_REPASTE_MIN_CHARS = 400
_REPASTE_MIN_SHARE = 0.8
_JSON_OBJECT = re.compile(r"\{.*?\}", re.DOTALL)

CONTRACT_FIELDS = ("outcome", "verification", "constraints", "boundaries", "stop_when")
_CONTRACT_LABELS = {"outcome": "Outcome", "verification": "Verification", "constraints": "Constraints",
                    "boundaries": "Boundaries", "stop_when": "Stop when blocked"}
_CONTRACT_ALIASES = {
    "outcome": "outcome", "goal": "outcome", "done": "outcome", "done when": "outcome",
    "verification": "verification", "verify": "verification", "verified by": "verification",
    "evidence": "verification", "proof": "verification",
    "constraints": "constraints", "constraint": "constraints", "preserve": "constraints",
    "must not": "constraints", "do not change": "constraints",
    "boundaries": "boundaries", "boundary": "boundaries", "scope": "boundaries",
    "allowed": "boundaries", "files": "boundaries",
    "stop when": "stop_when", "stop_when": "stop_when", "blocked": "stop_when",
    "stop if blocked": "stop_when", "give up when": "stop_when",
}


@cache
def texts() -> dict[str, str]:
    return json.loads(files("hermes.slash").joinpath("goal_texts.json").read_text(encoding="utf-8"))


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "… [truncated]"


# --- the completion contract ------------------------------------------------------------------------

@dataclass
class Contract:
    """What "done" means, how to prove it, what must not regress, what is in bounds, when to stop."""

    outcome: str = ""
    verification: str = ""
    constraints: str = ""
    boundaries: str = ""
    stop_when: str = ""

    def empty(self) -> bool:
        return not any(getattr(self, name).strip() for name in CONTRACT_FIELDS)

    def to_dict(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in CONTRACT_FIELDS}

    @classmethod
    def from_dict(cls, data: object) -> Contract:
        if not isinstance(data, dict):
            return cls()
        return cls(**{name: str(data.get(name) or "").strip() for name in CONTRACT_FIELDS})

    def block(self) -> str:
        return "\n".join(f"- {_CONTRACT_LABELS[name]}: {getattr(self, name).strip()}"
                         for name in CONTRACT_FIELDS if getattr(self, name).strip())


def parse_contract(text: str) -> tuple[str, Contract]:
    """The headline, and the contract from inline `field: value` lines (`verify: tests pass`). A
    headline without an explicit `outcome:` is the outcome and is not repeated in the contract."""
    headline: list[str] = []
    found: dict[str, list[str]] = {name: [] for name in CONTRACT_FIELDS}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if ":" in line:
            prefix, _, value = line.partition(":")
            key = _CONTRACT_ALIASES.get(prefix.strip().lower())
            if key is not None and value.strip():
                found[key].append(value.strip())
                continue
        headline.append(line)
    return " ".join(headline).strip(), Contract(**{name: " ".join(v).strip() for name, v in found.items()})


def _extra_criteria(subgoals: list[str]) -> str:
    return "\n".join(f"- Extra criterion {i}: {text}" for i, text in enumerate(subgoals, start=1))


# --- the stored state -------------------------------------------------------------------------------

@dataclass
class GoalState:
    """`main`'s `GoalState`, field for field and in its order (the row is a shared contract)."""

    goal: str
    status: str = "active"              # active | paused | done | cleared
    turns_used: int = 0
    max_turns: int = DEFAULT_MAX_TURNS
    created_at: float = 0.0
    last_turn_at: float = 0.0
    last_verdict: str = ""              # done | blocked | continue | wait | skipped; "" before the first
    last_reason: str = ""
    paused_reason: str = ""
    consecutive_parse_failures: int = 0
    consecutive_transport_failures: int = 0
    subgoals: list[str] = field(default_factory=list)
    waiting_on_pid: int = 0             # 0: none (main writes null)
    waiting_on_session: str = ""
    waiting_until: float = 0.0
    waiting_on_delegations: int = 0
    waiting_reason: str = ""
    waiting_since: float = 0.0
    contract: Contract = field(default_factory=Contract)
    gates: list[dict[str, Any]] = field(default_factory=list)   # main's quality gates, kept as written

    def to_json(self) -> str:
        data = {name: getattr(self, name) for name in self.__dataclass_fields__}
        for name in _NULLABLE:   # main's row says null for "none", and reads it back that way
            data[name] = data[name] or None
        data["contract"] = self.contract.to_dict()
        return json.dumps(data, ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> GoalState:
        data = json.loads(raw)
        subgoals = data.get("subgoals") or []
        ints = {k: int(data.get(k) or 0) for k in ("turns_used", "consecutive_parse_failures",
                                                   "consecutive_transport_failures", "waiting_on_delegations")}
        floats = {k: float(data.get(k) or 0.0)
                  for k in ("created_at", "last_turn_at", "waiting_until", "waiting_since")}
        return cls(
            goal=data.get("goal", ""), status=data.get("status", "active"),
            max_turns=int(data.get("max_turns") or DEFAULT_MAX_TURNS), last_verdict=data.get("last_verdict") or "",
            last_reason=data.get("last_reason") or "", paused_reason=data.get("paused_reason") or "",
            subgoals=[str(s).strip() for s in subgoals if str(s).strip()] if isinstance(subgoals, list) else [],
            waiting_on_pid=int(data.get("waiting_on_pid") or 0),
            waiting_on_session=str(data.get("waiting_on_session") or ""),
            waiting_reason=str(data.get("waiting_reason") or ""), contract=Contract.from_dict(data.get("contract")),
            gates=[g for g in (data.get("gates") or []) if isinstance(g, dict) and str(g.get("command") or "").strip()],
            **ints, **floats)

    def has_contract(self) -> bool:
        return not self.contract.empty()

    def subgoals_block(self) -> str:
        return "\n".join(f"- {i}. {text}" for i, text in enumerate(self.subgoals, start=1))

    def clear_wait(self) -> None:
        self.waiting_on_pid, self.waiting_on_session, self.waiting_until = 0, "", 0.0
        self.waiting_on_delegations, self.waiting_reason, self.waiting_since = 0, "", 0.0


_NULLABLE = ("last_verdict", "last_reason", "paused_reason", "waiting_on_pid", "waiting_on_session", "waiting_reason")


def _key(conversation: SessionId) -> str:
    return f"goal:{conversation}"


# --- the judge --------------------------------------------------------------------------------------

type Judge = Callable[[str, str], str]
"""Ask the judge model: (system prompt, user prompt) -> its reply text; raises when the call fails."""


def _json_object(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`")
        newline = text.find("\n")
        if newline != -1:
            text = text[newline + 1:]
    try:
        data = json.loads(text)
    except ValueError:
        match = _JSON_OBJECT.search(text)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except ValueError:
            return None
    return data if isinstance(data, dict) else None


def parse_verdict(raw: str) -> tuple[str, str, bool]:
    """(verdict, reason, the reply was unusable). `main`'s `_parse_judge_response`, fail-open; a `wait`
    verdict continues in this build (no wait barriers yet), as `main` does for a wait with no target."""
    if not raw:
        return "continue", "judge returned empty response", True
    data = _json_object(raw)
    if data is None:
        return "continue", f"judge reply was not JSON: {_truncate(raw, 200)!r}", True
    reason = str(data.get("reason") or "").strip() or "no reason provided"
    named = data.get("verdict")
    if isinstance(named, str):
        verdict = named.strip().lower()
    else:
        done = data.get("done")
        verdict = "done" if (done.strip().lower() in {"true", "yes", "1", "done"} if isinstance(done, str)
                             else bool(done)) else "continue"
    if verdict not in {"done", "blocked", "continue", "wait"}:
        verdict = "continue"
    if verdict == "wait":
        return "continue", f"{reason} (wait verdict had no target — continuing)", False
    return verdict, reason, False


def judge_prompt(state: GoalState, response: str, now: datetime) -> str:
    t = texts()
    common = {"goal": _truncate(state.goal, 2000), "response": _truncate(response, _RESPONSE_SNIPPET),
              "background_block": "", "current_time": now.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")}
    subgoals = [s.strip() for s in state.subgoals if s.strip()]
    if state.has_contract():
        block = state.contract.block() + (f"\n{_extra_criteria(subgoals)}" if subgoals else "")
        return t["judge_user_prompt_with_contract_template"].format(contract_block=_truncate(block, 2500), **common)
    if subgoals:
        block = "\n".join(f"- {i}. {text}" for i, text in enumerate(subgoals, start=1))
        return t["judge_user_prompt_with_subgoals_template"].format(subgoals_block=_truncate(block, 2000), **common)
    return t["judge_user_prompt_template"].format(**common)


@dataclass(frozen=True, slots=True)
class Decision:
    status: str | None
    should_continue: bool
    prompt: str | None          # the next turn's user message when the loop continues
    verdict: str
    reason: str
    message: str                # the line the user is shown


# --- the manager ------------------------------------------------------------------------------------

class GoalManager:
    """One conversation's goal: its stored state, the `/goal` controls, and the decision after a turn."""

    def __init__(self, db: Database, conversation: SessionId, default_max_turns: int = DEFAULT_MAX_TURNS) -> None:
        self.db, self.conversation = db, conversation
        self.default_max_turns = default_max_turns or DEFAULT_MAX_TURNS
        raw = state_meta.get(db, _key(conversation))
        self._row = raw          # the row as read: the judge's writes land only while it is unchanged
        self.superseded = False  # another writer replaced the goal while the judge ran
        self.state: GoalState | None = None
        if raw:
            try:
                self.state = GoalState.from_json(raw)
            except (ValueError, TypeError):
                self.state = None

    def active(self) -> bool:
        return self.state is not None and self.state.status == "active"

    def has_goal(self) -> bool:
        return self.state is not None and self.state.status in {"active", "paused"}

    def status_line(self) -> str:
        s = self.state
        if s is None or s.status == "cleared":
            return "No active goal. Set one with /goal <text>."
        meta = f"{s.turns_used}/{s.max_turns} turns"
        if s.subgoals:
            meta += f", {len(s.subgoals)} subgoal{'s' if len(s.subgoals) != 1 else ''}"
        if s.has_contract():
            meta += ", contract"
        if s.gates:
            meta += f", {len(s.gates)} gate{'s' if len(s.gates) != 1 else ''}"
        if s.status == "active":
            if s.waiting_until and time.time() < s.waiting_until:
                remaining = int(s.waiting_until - time.time())
                return f"⏳ Goal (parked {remaining}s — {s.waiting_reason or f'{remaining}s'}, {meta}): {s.goal}"
            return f"⊙ Goal (active, {meta}): {s.goal}"
        if s.status == "paused":
            return f"⏸ Goal (paused, {meta}{f' — {s.paused_reason}' if s.paused_reason else ''}): {s.goal}"
        if s.status == "done":
            return f"✓ Goal done ({meta}): {s.goal}"
        return f"Goal ({s.status}, {meta}): {s.goal}"

    def contract_text(self) -> str:
        if self.state is None:
            return "(no active goal)"
        return self.state.contract.block() if self.state.has_contract() else (
            "(no completion contract — set one with /goal draft <objective> or inline field: value lines)")

    def subgoals_text(self) -> str:
        if self.state is None:
            return "(no active goal)"
        return self.state.subgoals_block() or "(no subgoals — use /goal add <criterion> to add criteria)"

    def _save(self, *, guarded: bool = False) -> GoalState:
        """Write the state; *guarded* (the judge's writes, `main`'s `unless_replaced`) only over the row as
        read, so a `/goal clear` or a new goal typed while the judge ran is never overwritten."""
        assert self.state is not None
        row = self.state.to_json()
        if guarded:
            if self._row is None or not state_meta.replace(self.db, _key(self.conversation), self._row, row):
                self.superseded = True
                return self.state
        else:
            state_meta.put(self.db, _key(self.conversation), row)
        self._row = row
        return self.state

    def _require(self) -> GoalState:
        if self.state is None or not self.has_goal():
            raise RuntimeError("no active goal")
        return self.state

    def set(self, goal: str, contract: Contract | None = None) -> GoalState:
        goal = goal.strip()
        if not goal:
            raise ValueError("goal text is empty")
        self.state = GoalState(goal=goal, created_at=time.time(), max_turns=self.default_max_turns,
                               contract=contract or Contract())
        return self._save()

    def pause(self, reason: str = "user-paused") -> GoalState | None:
        if self.state is None:
            return None
        self.state.status, self.state.paused_reason = "paused", reason
        self.state.clear_wait()
        return self._save()

    def resume(self) -> GoalState | None:
        if self.state is None:
            return None
        self.state.status, self.state.paused_reason, self.state.turns_used = "active", "", 0
        self.state.clear_wait()
        return self._save()

    def clear(self) -> None:
        if self.state is None:
            return
        self.state.status = "cleared"
        self._save()
        self.state = None

    def stop_waiting(self) -> bool:
        """`/goal unwait`: drop a wait barrier `main` set; False when there was none."""
        state = self.state
        if state is None or not (state.waiting_on_pid or state.waiting_on_session or state.waiting_until):
            return False
        state.clear_wait()
        self._save()
        return True

    def add_subgoal(self, text: str) -> str:
        state, text = self._require(), text.strip()
        if not text:
            raise ValueError("subgoal text is empty")
        state.subgoals.append(text)
        self._save()
        return text

    def remove_subgoal(self, index: int) -> str:
        items = self._require().subgoals
        if not 1 <= index <= len(items):
            raise IndexError(f"index out of range (1..{len(items)})")
        removed = items.pop(index - 1)
        self._save()
        return removed

    def clear_subgoals(self) -> int:
        state = self._require()
        count, state.subgoals = len(state.subgoals), []
        self._save()
        return count

    def continuation_prompt(self) -> str | None:
        s, t = self.state, texts()
        if s is None or s.status != "active":
            return None
        if s.has_contract():
            block = s.contract.block() + (f"\n{_extra_criteria(s.subgoals)}" if s.subgoals else "")
            return t["continuation_prompt_with_contract_template"].format(goal=s.goal, contract_block=block)
        if s.subgoals:
            return t["continuation_prompt_with_subgoals_template"].format(goal=s.goal,
                                                                          subgoals_block=s.subgoals_block())
        return t["continuation_prompt_template"].format(goal=s.goal)

    def _pause_decision(self, paused: str, verdict: str, reason: str, message: str) -> Decision:
        assert self.state is not None
        self.state.status, self.state.paused_reason = "paused", paused
        return self._decided(Decision("paused", False, None, verdict, reason, message))

    def _decided(self, decision: Decision) -> Decision:
        """Save the judge's outcome over the row as read; when another writer replaced it meanwhile,
        nothing is said or queued."""
        self._save(guarded=True)
        return Decision(None, False, None, "superseded", "", "") if self.superseded else decision

    def after_turn(self, response: str, judge: Judge, *, now: datetime | None = None) -> Decision:
        """`main`'s `evaluate_after_turn` without gates or wait barriers: count the turn, ask the judge,
        and decide whether the loop goes on, stops (done), or pauses (blocked, budget, a broken judge)."""
        state = self.state
        if state is None or state.status != "active":
            return Decision(state.status if state else None, False, None, "inactive", "no active goal", "")
        state.turns_used += 1
        state.last_turn_at = time.time()
        verdict, reason, unusable, failed = self._judge(state, response, judge, now or datetime.now(UTC))
        state.last_verdict, state.last_reason = verdict, reason
        state.consecutive_parse_failures = state.consecutive_parse_failures + 1 if unusable else 0
        state.consecutive_transport_failures = state.consecutive_transport_failures + 1 if failed else 0
        hint = texts()["judge_config_hint"]
        if verdict == "blocked":
            return self._pause_decision(f"judged unachievable: {reason}", "blocked", reason,
                                        f"🚫 Goal judged unachievable — paused: {reason} Re-scope with /goal set, "
                                        "or override with /goal resume.")
        if verdict == "done":
            state.status = "done"
            return self._decided(Decision("done", False, None, "done", reason, f"✓ Goal achieved: {reason}"))
        failures, unparsed = state.consecutive_transport_failures, state.consecutive_parse_failures
        if failures >= _MAX_TRANSPORT_FAILURES:
            return self._pause_decision(
                f"judge API unreachable {failures} turns in a row (check auxiliary.goal_judge provider/key in "
                "config.yaml)", "continue", reason,
                f"⏸ Goal paused — judge API returned errors ({failures} turns). Check the goal_judge provider/key in "
                + hint.format(provider="deepseek", model="deepseek-flash"))
        if unparsed >= _MAX_PARSE_FAILURES:
            return self._pause_decision(
                f"judge model returned unparseable output {unparsed} turns in a row", "continue", reason,
                f"⏸ Goal paused — the judge model ({unparsed} turns) isn't returning the required JSON verdict. "
                "Route the judge to a stricter model in "
                + hint.format(provider="openrouter", model="google/gemini-3-flash-preview"))
        if state.turns_used >= state.max_turns:
            return self._pause_decision(
                f"turn budget exhausted ({state.turns_used}/{state.max_turns})", "continue", reason,
                f"⏸ Goal paused — {state.turns_used}/{state.max_turns} turns used. Use /goal resume to keep "
                "going, or /goal clear to stop.")
        return self._decided(Decision("active", True, self.continuation_prompt(), "continue", reason,
                                      f"↻ Continuing toward goal ({state.turns_used}/{state.max_turns}): {reason}"))

    @staticmethod
    def _judge(state: GoalState, response: str, judge: Judge, now: datetime) -> tuple[str, str, bool, bool]:
        """(verdict, reason, unusable reply, the call failed)."""
        if not state.goal.strip():
            return "skipped", "empty goal", False, False
        if not response.strip():
            return "continue", "empty response (nothing to evaluate)", False, False
        try:
            raw = judge(texts()["judge_system_prompt"], judge_prompt(state, response, now))
        except (ModelError, RouteError, KeyError, OSError) as error:   # fail open: five in a row pause
            return "continue", f"judge error: {type(error).__name__}", False, True
        verdict, reason, unusable = parse_verdict(raw)
        return verdict, reason, unusable, False


def goal_budget(config: Mapping[str, object]) -> int:
    """`goals.max_turns`: the turns a new goal may use, 20 when unset or not a positive number."""
    turns = GoalsSection.of(config).max_turns
    return turns if isinstance(turns, int) and not isinstance(turns, bool) and turns > 0 else DEFAULT_MAX_TURNS


def kick_prompt(goal: str, last_user_message: str) -> str:
    """The first turn's message: the goal, or `main`'s "already seen" nudge when the user's last
    message was essentially the goal text pasted again."""
    goal_norm, last_norm = " ".join(goal.split()), " ".join(last_user_message.split())
    if (len(goal_norm) >= _REPASTE_MIN_CHARS and goal_norm in last_norm
            and len(goal_norm) >= _REPASTE_MIN_SHARE * len(last_norm)):
        return texts()["goal_already_seen_kick"]
    return goal
