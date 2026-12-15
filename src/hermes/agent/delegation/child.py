"""One delegated child: a `Session` of its own, opened for one task and run for one turn (plus one
schema correction turn), whose ending becomes the task's result entry.

A child is opened on the parent's thread, in task order, and run on whatever thread the batch
gives it. Nobody can answer its questions (`ask` is None); it can be steered and stopped while it
runs; its row ends `agent_close`.
"""

import os
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.agent.conversation.parts import Image, Inline, Kept, Linked, Typed, UserMessage
from hermes.agent.delegation import entries, schema
from hermes.agent.delegation.live import TaskLog
from hermes.agent.delegation.routing import ChildRoute, section
from hermes.agent.delegation.spec import ChildSpec
from hermes.agent.delegation.tasks import Task
from hermes.agent.delegation.texts import text
from hermes.agent.delegation.watch import STALE_GRACE, Activity, Clock, Ending, Monotonic, Verdict, watch
from hermes.agent.events import EndReason, Event, SteersLanded, TurnResult, UsageReported
from hermes.agent.images import load
from hermes.agent.metering import Attribution
from hermes.core.clock import Instant
from hermes.core.config.store import Config
from hermes.core.delegation import ChildAction, StopBy, StopChild
from hermes.core.home import Home
from hermes.core.scalars import parse_bool
from hermes.model import Cancel, Catalog, Route
from hermes.model.cancel import Stop, StopIssuer
from hermes.tools import Provisioner

if TYPE_CHECKING:
    from hermes.agent.memory import Memory
    from hermes.agent.plugin_hooks import Fired
    from hermes.agent.questions import Showing
    from hermes.agent.session import Session, SessionOptions
    from hermes.plugins import Plugins

# What a child may never call (main's DELEGATE_BLOCKED_TOOLS, by toolset). An orchestrator keeps
# `delegation`. `manage_connections` goes after the build (`ChildSpec.dropped_tools`).
BLOCKED_TOOLSETS = ("delegation", "kanban", "clarify", "memory", "messaging", "cronjob", "desktop")
_UNLIMITED = 9223372036854775807
_IMAGE_URL = ("http://", "https://", "data:image/")


@dataclass(frozen=True, slots=True)
class Family:
    """What every child of one parent inherits."""

    home: Home
    environ: Mapping[str, str]
    config: Config
    route: Route
    options: SessionOptions            # the parent's
    cwd: Path
    parent_id: str
    depth: int                         # the parent's depth (0: a conversation of the user's)
    packages: Provisioner
    hooks: Fired | None = None         # the parent's plugin `subagent.*` hooks
    memory: Memory | None = None       # the parent's memory provider: told each child's result
    providers: Catalog | None = None   # the parent's provider table (its plugins' providers); None: the shipped one
    plugins: Plugins | None = None     # the parent's plugins (a delegation backend may be one's)
    # the delegation backend the parent's delegate_task was built from (`backends`; its tools pin it)
    backend: Callable[[], str] = lambda: "default"
    launch_environ: Mapping[str, str] = field(default_factory=dict, repr=False)  # before the home's .env
    # the parent's running turn, where a background child's question is shown (None: none runs)
    showing: Callable[[], Showing | None] = lambda: None


def knob(config: Config, key: str, default: int, floor: int = 1) -> int:
    value = section(config).get(key)
    try:
        return max(floor, int(value)) if value is not None else default
    except (TypeError, ValueError):
        return default


def max_iterations(config: Config) -> int | None:
    raw = section(config).get("max_iterations")
    try:
        value = int(raw) if raw is not None and str(raw).strip().lower() not in ("none", "unlimited", "") else None
    except (TypeError, ValueError):
        value = None
    return value if value and value > 0 else None


def is_orchestrator(family: Family) -> bool:
    enabled = parse_bool(section(family.config).get("orchestrator_enabled"), True)
    return enabled and family.depth + 1 < knob(family.config, "max_spawn_depth", 1)


def system_block(family: Family) -> str:
    """The child block every request of the child carries after its system prompt."""
    parts = [text("child_prompt", "head"), text("child_prompt", "workspace").format(path=family.cwd)]
    if files := _context_files(family):
        parts.append(text("child_prompt", "context_files_intro") + files.strip())
    parts.append(text("child_prompt", "completion"))
    if is_orchestrator(family):
        depth, cap = family.depth + 1, knob(family.config, "max_spawn_depth", 1)
        note = text("child_prompt", "leaf_children" if depth + 1 >= cap else "nested_children")
        parts.append(text("child_prompt", "orchestrator") + text("child_prompt", "depth_note").format(
            depth=depth, max=cap) + note)
    return "\n".join(parts)


def _context_files(family: Family) -> str:
    """The workspace's project files (SOUL.md is the parent's identity, never the child's)."""
    from hermes.agent.prompt import context_files as context_files
    from hermes.agent.prompt.facts import Facts
    from hermes.agent.prompt.types import PromptInputs

    inputs = PromptInputs(home=family.home, cwd=family.cwd, scratch=family.home.path / "cache" / "scratch",
                          config=family.config, environ=family.environ,
                          model=family.route.model, provider=family.route.provider, platform="subagent",
                          session_id=None, started=Instant(time.time()), tool_names=frozenset())
    facts = Facts.of(inputs, None, None, None, None, False, False, True)
    return context_files.render(facts)


def first_message(task: Task, native: bool = False) -> str | UserMessage:
    """The brief: context (with the output contract) before the goal. A task's images go after it:
    on a route that sees pictures (*native*) as one text part (the brief, then a hint per image)
    and one `image_url` part each (a file as a `data:` URL, a URL verbatim); otherwise as hint lines
    naming files that exist and http(s) URLs for `vision_analyze` (inline `data:` images dropped)."""
    context = schema.with_contract(task.context, task.schema) if task.schema is not None else task.context
    framed = (lambda goal: text("task_message").format(context=context, goal=goal)) if context and context.strip() \
        else (lambda goal: goal)
    inline = [s for s in task.images if s.startswith("data:image/")]
    urls = [s for s in task.images if s.startswith(_IMAGE_URL) and s not in inline]
    paths = [s for s in task.images if not s.startswith(_IMAGE_URL)]
    if task.images and native:
        # One text part (the brief, then a hint line per file or URL), then the pictures (`wire.sent`).
        pictures = [Image(Kept(Path(p), loaded[0]), loaded[1]) for p in paths
                    if os.path.isfile(p) and (loaded := load(Path(p)))]
        pictures += [Image(Linked(u), u) for u in urls]
        pictures += [Image(Inline(u.removeprefix("data:").split(";", 1)[0]), u) for u in inline]
        return UserMessage((Typed(framed(task.goal)), *pictures)) if pictures else framed(task.goal)
    goal = task.goal
    hints = [text("images", "path").format(path=p) for p in paths if os.path.isfile(p)]
    hints += [text("images", "url").format(url=u) for u in urls]
    if hints:
        goal = goal + "\n\n" + "\n".join(hints) + text("images", "tail")
    return framed(goal)


def new_subagent_id(index: int) -> str:
    return f"sa-{index}-{secrets.token_hex(4)}"


def open_options(family: Family, subagent_id: str, overlay: str, routed: ChildRoute | None = None, *,
                 as_profile: bool = False) -> SessionOptions:
    """The child's options: the parent's, as a `subagent` conversation with its own budget, on the
    route `routing` chose (None: the parent's). *as_profile*: the child runs as another profile, whose own
    config picks its model, provider and reasoning level."""
    orchestrator = is_orchestrator(family)
    blocked = tuple(t for t in BLOCKED_TOOLSETS if not (orchestrator and t == "delegation"))
    limit = max_iterations(family.config)
    parent = family.options
    spec = ChildSpec(parent_id=family.parent_id, subagent_id=subagent_id, depth=family.depth + 1, overlay=overlay,
                     surface_platform=parent.child.surface_platform if parent.child else parent.platform,
                     disabled_toolsets=blocked, max_iterations=limit,
                     model_config={"_delegate_from": family.parent_id, "max_iterations": limit or _UNLIMITED,
                                   "_subagent_id": subagent_id},
                     route=routed.route if routed else None, fallback=routed.chain if routed else (),
                     foreign=as_profile)
    reasoning = routed.reasoning if routed else None
    level = parent.reasoning if reasoning is None else ("none" if not reasoning.enabled else reasoning.effort)
    who = parent.attribution or Attribution.of(parent.source, oneshot=parent.oneshot)
    if as_profile:
        return replace(parent, source="subagent", platform="subagent", ignore_rules=True, child=spec, model=None,
                       provider=None, reasoning=None, detached_results=False, attribution=who.delegated())
    return replace(parent, source="subagent", platform="subagent", ignore_rules=True, child=spec,
                   model=(routed.model if routed else None) or parent.model, reasoning=level,
                   detached_results=False, attribution=who.delegated())


def open_child(family: Family, subagent_id: str, overlay: str, routed: ChildRoute | None = None,
               profile: Home | None = None) -> Session:
    """*profile*: run the child as that profile (its home, config, model, credentials, skills and terminal
    policy, from the launch environment plus its own `.env`), never the parent's."""
    from hermes.agent.session import Session

    if profile is not None and profile.key != family.home.key:
        return Session.open(profile, environ=family.launch_environ, cwd=family.cwd,
                            options=open_options(family, subagent_id, overlay, as_profile=True))
    return Session.open(family.home, environ=family.environ, cwd=family.cwd,
                        options=open_options(family, subagent_id, overlay, routed), packages=family.packages)


@dataclass(slots=True)
class Child:
    """A built child, waiting to run or running."""

    task: Task
    subagent_id: str
    session: Session
    log: TaskLog | None
    home: Home
    brief: str | None = None           # a `continue`'s message, sent bare instead of the task brief
    started_at: float = field(default_factory=time.time)
    running: bool = False
    window: float | None = None        # `delegation.child_timeout_seconds`, parsed
    native_images: bool = False        # the task's images go as pictures (the child's route sees them)
    clock: Clock = field(default_factory=Monotonic)
    cancel: Cancel = field(default_factory=Cancel)  # Includes startup and the gap before a schema retry.
    stopped_by: StopBy | None = None   # who stopped it, set by the stop that took effect
    report: dict[str, Any] | None = None  # the delegation backend's route label ({backend, label}); None: default
    request: Mapping[str, Any] = field(default_factory=dict)  # the backend's task fields it was routed with
    effort: str | None = None          # the reasoning level it was given ("none": off; None: the provider's default)
    _steers: dict[str, str] = field(default_factory=dict)   # uid -> text, until it lands
    _stopping: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def ran_on(self) -> dict[str, Any]:
        """What a backend-routed child ran on: its backend and label plus the provider and model of its route
        when its result is assembled, the reasoning level it was given (None: the provider's default) and its
        speed tier (`main`'s `_route_report`; this build has no speed tiers, so always "normal")."""
        route = self.session.route
        return {**(self.report or {}), "provider": route.provider or None, "model": route.model or None,
                "reasoning_effort": self.effort, "service_tier": "normal"}

    def apply(self, action: ChildAction, by: StopBy) -> bool:
        """Stop or steer it; *by* is who asks (a person through a surface, or the parent agent)."""
        if isinstance(action, StopChild):
            return self.stop(by, "stopped by the parent")
        return not self.cancel.is_set and self.steer(action.message)

    def stop(self, by: StopBy, reason: str) -> bool:
        """Stop it (once: a later stop changes nothing, and who stopped it stays the first)."""
        with self._stopping:
            if self.cancel.is_set:
                return False
            self.stopped_by = by
        return self.cancel.set(Stop.by(StopIssuer.SESSION_CLOSED, reason) if by == "session_close" else Stop(reason))

    def steer(self, text_: str) -> bool:
        """Queue *text_* for the child's next boundary (the parent's steer, the budget warning)."""
        uid = secrets.token_hex(8)
        self._steers[uid] = text_.strip()
        if self.session.steer(text_, uid=uid):
            return True
        self._steers.pop(uid, None)
        return False

    def run(self, on_event: Callable[[Event], None] | None = None) -> dict[str, Any]:
        """Run the task to its entry on a worker thread, watched (`watch`): a child that finishes
        gives its own entry; one that goes quiet past its window or freezes is stopped and gets a
        timeout entry. The worker closes the child's session once its turn unwinds."""
        started = time.monotonic()
        activity = Activity(self.clock)
        done = threading.Event()
        outcome: list[Any] = []

        def observe(event: Event) -> None:
            activity.observe(event)
            if isinstance(event, SteersLanded):
                for uid in event.uids:
                    self._steers.pop(uid, None)
            if on_event is not None:
                on_event(event)

        def work() -> None:
            try:
                outcome.append(self._turns(observe, started))
            except Exception as failure:  # a child that raised still answers its task
                outcome.append(failure)
            finally:
                self.running = False
                self.session.end("agent_close")
                self.session.close()
                done.set()

        self.running = True
        threading.Thread(target=work, name=f"subagent-{self.subagent_id}", daemon=True).start()
        ending = watch(done, activity, self.window, self.clock,
                       lambda idle, window: self.steer(text("timeout", "warning").format(idle=idle, window=window)))
        if ending.verdict is Verdict.STALE:
            self.cancel.set(Stop.by(StopIssuer.STALE))
            self.clock.wait(done, STALE_GRACE)
        if done.is_set() and outcome:
            return self._settled(outcome[0], ending)
        return self._timed_out(ending, activity, started)

    def _settled(self, result: dict[str, Any] | Exception, ending: Ending) -> dict[str, Any]:
        if isinstance(result, Exception):
            return entries.fabricated(self.task.index, "error", str(result))
        if ending.verdict is Verdict.STALE and result.get("status") == "interrupted":
            # it unwound on the stale verdict's stop, not on a person's: a timeout
            result["status"] = result["exit_reason"] = "timeout"
            result["error"] = text("timeout", "stale_stopped").format(after=ending.after)
        return result

    def _timed_out(self, ending: Ending, activity: Activity, started: float) -> dict[str, Any]:
        """Stop the child (steering closes first, so a queued steer is reported, never lost)."""
        missed = "\n".join(self._steers.values())
        self._steers.clear()
        self.cancel.set(Stop.by(StopIssuer.TIMED_OUT, "timed out"))
        duration = time.monotonic() - started
        diagnostic = _diagnostic(self, ending.after or 0.0, duration) if activity.calls == 0 else None
        entry = entries.timed_out(entries.Timeout(
            self.task.index, activity.calls, duration, ending.after or 0.0, ending.verdict is Verdict.STALE,
            activity.age(self.clock.now()), diagnostic, missed))
        if self.log is not None:
            self.log.completed(entry)
        return entry

    def _turns(self, observe: Callable[[Event], None], started: float) -> dict[str, Any]:
        tokens = [0, 0]

        def counted(event: Event) -> None:
            if isinstance(event, UsageReported):
                tokens[0] += event.usage.prompt_tokens
                tokens[1] += event.usage.completion_tokens
            if self.log is not None:
                self.log.observe(event)
            observe(event)

        if self.log is not None:
            self.log.line("start", self.task.goal[:500])
        brief = self.brief or first_message(self.task, self.native_images)
        result = self.session.run_turn(brief, counted, cancel=self.cancel)
        result, verdict = self._checked(result, counted)
        self.running = False
        outcome = entries.Outcome(self.task.index, result, self.session.transcript.messages,
                                  time.monotonic() - started, self.session.route.model, (tokens[0], tokens[1]),
                                  failure_text(result, self.session.route, self.home), verdict)
        entry = entries.build(outcome)
        if self.log is not None:
            self.log.completed(entry)
        return entry

    def _checked(self, result: TurnResult, observe: Callable[[Event], None]) -> tuple[TurnResult,
                                                                                         entries.SchemaVerdict]:
        """An answer that breaks the task's output contract gets exactly one correction turn."""
        contract = self.task.schema
        if contract is None:
            return result, entries.SchemaVerdict()
        errors = schema.validate(result.text, contract)
        if not errors or not result.text.strip() or result.reason is EndReason.INTERRUPTED:
            return result, entries.SchemaVerdict(contract, errors)
        retry = self.session.run_turn(schema.retry_message(errors, contract), observe, cancel=self.cancel)
        merged = replace(retry, text=retry.text if retry.text.strip() else result.text,
                         api_calls=result.api_calls + retry.api_calls)
        return merged, entries.SchemaVerdict(contract, schema.validate(retry.text, contract), 1)


def _diagnostic(child: Child, after: float, duration: float) -> str | None:
    """`main`'s diagnostic for a child that timed out before its first request
    (`logs/subagent-timeout-<id>-<stamp>.log`); None when it cannot be written."""
    logs = child.home.path / "logs"
    path = logs / f"subagent-timeout-{child.subagent_id}-{datetime.now():%Y%m%d_%H%M%S}.log"
    lines = ["# Subagent timeout diagnostic — issue #14726", f"# Generated: {datetime.now().isoformat()}", "",
             "## Timeout", f"  task_index:        {child.task.index}", f"  subagent_id:       {child.subagent_id}",
             f"  configured_timeout: {after}s", f"  actual_duration:   {duration:.2f}s", "", "## Goal",
             child.task.goal.strip()[:1000] or "(empty)", "", "## Child config",
             f"  model: {child.session.route.model!r}", f"  provider: {child.session.route.provider!r}", "",
             "## Notes", "  This file is written ONLY when a subagent times out with 0 API calls.",
             "  0-API-call timeouts mean the child never reached its first LLM request.",
             "  Common causes: oversized prompt rejected by provider, transport hang,",
             "  credential resolution stuck. See issue #14726 for context."]
    try:
        logs.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        return None
    return str(path)


def failure_text(result: TurnResult, route: Route, home: Home) -> str:
    """What the user would have been told about a failed model call (`main`'s copy)."""
    failure = result.failure
    if failure is None:
        return ""
    label = route.provider
    reason = failure.reason.value
    key = reason if reason in ("auth", "auth_permanent") else "default"
    shown_home = str(home.path).replace(str(Path.home()), "~", 1)
    copy = text("failure_copy", key).format(label=label, home=shown_home)
    detail = f"HTTP {failure.status}: {failure.message}" if failure.status else failure.message
    return text("failure_copy", "provider_said").format(copy=copy, detail=detail)
