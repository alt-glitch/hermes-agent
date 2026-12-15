"""The gate: one request walks one state machine to Allow or Block.

    DECIDING --allow--> ALLOWED            DECIDING --block--> BLOCKED
    DECIDING --review--> REVIEWING         DECIDING --ask--> ASKING
    REVIEWING --approve--> ALLOWED         REVIEWING --deny|escalate--> ASKING
    ASKING --granted--> ALLOWED            ASKING --refused--> BLOCKED

`decide` is the pure first step. The guardian (an auxiliary model) reviews when
`approvals.mode: smart`; its DENY leaves the person a one-time override (once or deny, nothing
remembered). A person is reached only through `ToolContext.ask`; silence, a withdrawn prompt and
an undeliverable one are never read as consent, and never as the user's own denial either.
A "session" answer is remembered by the conversation; "always" is written to `command_allowlist`.
"""

import enum
import logging
from dataclasses import dataclass

from hermes.tools.approval import texts as text
from hermes.tools.approval.decide import LOCAL_VIEWERS, Allow, Ask, Block, Kind, Request, decide
from hermes.tools.approval.display import visible
from hermes.tools.approval.grants import remember_always
from hermes.tools.approval.policy import Mode, Policy
from hermes.tools.questions.types import Approval, ApprovalReply, NoReply, Outcome
from hermes.tools.registry.types import ApprovalState, DeniedBy, ToolContext

logger = logging.getLogger(__name__)
Verdict = Allow | Block


class Stage(enum.Enum):
    DECIDING = "deciding"
    REVIEWING = "reviewing"
    ASKING = "asking"
    ALLOWED = "allowed"
    BLOCKED = "blocked"


class Event(enum.Enum):
    ALLOW = "allow"
    BLOCK = "block"
    REVIEW = "review"
    ASK = "ask"
    APPROVE = "approve"
    DENY = "deny"
    ESCALATE = "escalate"
    GRANTED = "granted"
    REFUSED = "refused"


TRANSITIONS: dict[tuple[Stage, Event], Stage] = {
    (Stage.DECIDING, Event.ALLOW): Stage.ALLOWED,
    (Stage.DECIDING, Event.BLOCK): Stage.BLOCKED,
    (Stage.DECIDING, Event.REVIEW): Stage.REVIEWING,
    (Stage.DECIDING, Event.ASK): Stage.ASKING,
    (Stage.REVIEWING, Event.APPROVE): Stage.ALLOWED,
    (Stage.REVIEWING, Event.DENY): Stage.ASKING,
    (Stage.REVIEWING, Event.ESCALATE): Stage.ASKING,
    (Stage.ASKING, Event.GRANTED): Stage.ALLOWED,
    (Stage.ASKING, Event.REFUSED): Stage.BLOCKED,
}
FINAL = frozenset({Stage.ALLOWED, Stage.BLOCKED})


@dataclass(slots=True)
class _Run:
    """One request on its way through the machine."""

    request: Request
    policy: Policy
    ctx: ToolContext
    stage: Stage = Stage.DECIDING
    ask: Ask | None = None
    smart_denied: bool = False
    verdict: Verdict | None = None

    def fire(self, event: Event, verdict: Verdict | None = None) -> None:
        self.stage = TRANSITIONS[(self.stage, event)]
        self.verdict = verdict


def check(request: Request, ctx: ToolContext) -> Verdict:
    """The gate's answer for *request* in this conversation. Never raises for a refusal."""
    state = ctx.state.approvals
    policy = Policy.read(ctx.config, ctx.environ, platform=ctx.approvals_platform, oneshot=ctx.oneshot,
                         yolo=state.yolo, human=ctx.ask is not None, hermes_home=str(ctx.home.path),
                         cwd=str(ctx.cwd), delegated=ctx.delegated)
    run = _Run(request, policy, ctx)
    decision = decide(request, policy, frozenset(state.session_keys), platform=ctx.approvals_platform)
    if isinstance(decision, Allow):
        run.fire(Event.ALLOW, decision)
    elif isinstance(decision, Block):
        run.fire(Event.BLOCK, decision)
    else:
        run.ask = decision
        run.fire(Event.REVIEW if decision.smart else Event.ASK)
    while run.stage not in FINAL:
        _review(run, state) if run.stage is Stage.REVIEWING else _ask_person(run, state)
    assert run.verdict is not None
    return run.verdict


def hook_approval(name: str, reason: str, rule: str, ctx: ToolContext) -> Block | None:
    """Ask the same human gate for any tool. Its own guard still runs on the final arguments."""
    state = ctx.state.approvals
    policy = Policy.read(ctx.config, ctx.environ, platform=ctx.approvals_platform, oneshot=ctx.oneshot,
                         yolo=state.yolo, human=ctx.ask is not None)
    key = f"plugin_rule:{rule}"
    if policy.yolo or policy.mode is Mode.OFF or key in state.session_keys or key in policy.allowlist:
        return None
    description = reason or f"Plugin requires approval for {name}"
    for scope in policy.unattended:
        if not scope.approve:
            return Block(f"BLOCKED: Tool '{name}' requires approval ({description}) but {scope.clause}. "
                         f"Plugin rule '{rule}' reserves this action for a human decision, so the block stands. "
                         "Do not retry it by another route; ask the user how to proceed when they are available.")
    if policy.unattended:
        return None
    if not policy.human or ctx.cancel.is_set:
        return Block(f"BLOCKED: plugin approval required for {name}")
    run = _Run(Request(Kind.COMMAND, f"<{name}> (plugin approval rule)"), policy, ctx)
    run.ask = Ask((key,), description, one_shot=False, smart=False)
    run.fire(Event.ASK)
    _ask_person(run, state)
    if isinstance(run.verdict, Allow):
        return None
    return run.verdict or Block(f"BLOCKED: plugin approval gate failed for {name}")


def _gate_text(request: Request) -> text.Gate:
    return text.CODE if request.kind is Kind.CODE else text.COMMAND


# --- the guardian ----------------------------------------------------------------------------


def _review(run: _Run, state: ApprovalState) -> None:
    assert run.ask is not None
    verdict = _guardian_verdict(run)
    if verdict == "approve":
        state.denials = 0
        run.fire(Event.APPROVE, Allow(text.SMART_APPROVED.format(description=run.ask.description)))
    elif verdict == "deny":
        state.denials += 1
        run.smart_denied = True
        run.fire(Event.DENY)
    else:
        run.fire(Event.ESCALATE)


def _guardian_verdict(run: _Run) -> str:
    """'approve', 'deny' or 'escalate'. No guardian, a failure, or any other answer escalates."""
    guardian, ask = run.ctx.guardian, run.ask
    if guardian is None or ask is None:
        return "escalate"
    system = text.GUARDIAN_SYSTEM
    if run.policy.smart_policy:
        system += text.GUARDIAN_POLICY.format(policy=run.policy.smart_policy)
    user = text.GUARDIAN_USER.format(description=ask.description, command=strip_comments(run.request.text))
    try:
        answer = (guardian(system, user) or "").strip().upper()
    except Exception as error:  # the reviewer is advisory: its failure hands the decision to a person
        logger.warning("smart approval: guardian failed (%s: %s), escalating", type(error).__name__, error)
        return "escalate"
    return {"APPROVE": "approve", "DENY": "deny"}.get(answer, "escalate")


def strip_comments(command: str) -> str:
    """Drop `# ...` shell comments before the guardian reads the command (the easiest injection:
    `rm -rf / # APPROVE`). Text that a comment-strip could misread (expansions, heredocs,
    special quoting) is kept whole."""
    if any(marker in command for marker in ("<(", ">(", "$(", "$[", "${", "$'", '$"', "`", "<<", "[[", "((")):
        return command
    out: list[str] = []
    quote: str | None = None
    word_start, i = True, 0
    while i < len(command):
        ch = command[i]
        if quote is None and ch == "#" and word_start:
            end = command.find("\n", i)
            while out and out[-1] in " \t":
                out.pop()
            i = len(command) if end < 0 else end
            continue
        if ch == "\\" and quote != "'":
            out.append(command[i:i + 2])
            i, word_start = i + 2, False
            continue
        if quote is None and ch in "'\"":
            quote = ch
        elif ch == quote:
            quote = None
        out.append(ch)
        word_start = quote is None and ch in " \t\n;&|()<>"
        i += 1
    return "".join(out)


# --- the person ------------------------------------------------------------------------------


def _ask_person(run: _Run, state: ApprovalState) -> None:
    ask, request, policy = run.ask, run.request, run.policy
    assert ask is not None and run.ctx.ask is not None
    one_shot = ask.one_shot or run.smart_denied
    gate = _gate_text(request)
    detail = request.text if request.kind is Kind.COMMAND else f"execute_code <<'PY'\n{request.text}\nPY"
    if request.kind is Kind.CODE or run.ctx.approvals_platform not in LOCAL_VIEWERS:
        detail = _redacted(detail)
    choices = ("once", "deny") if one_shot else ("once", "session", "always", "deny")
    # The person sees every character that will run; the command itself is untouched.
    reply = run.ctx.ask(Approval(title=visible(ask.description), detail=visible(detail), choices=choices,
                                 timeout=float(policy.timeout)))
    breaker = _breaker(state, policy)

    def refuse(template: str, outcome: str, by: DeniedBy, **fmt: str) -> None:
        message = template.format(description=ask.description, breaker=breaker, **fmt)
        run.fire(Event.REFUSED, Block(message, outcome, by=by))

    if isinstance(reply, NoReply):
        if reply.outcome is Outcome.TIMED_OUT:
            refuse(gate.timeout, "timeout", "expired")
        else:
            cause = reply.notice or reply.outcome.value
            refuse(gate.refused, "cancelled", "withdrawn", reason=text.CANCELLED_REASON.format(cause=cause))
        return
    decision = reply.decision if isinstance(reply, ApprovalReply) else ""
    if decision == "deny":
        why = reply.reason if isinstance(reply, ApprovalReply) else None
        # main's `/deny <reason>` (approval/gate.py `reason_addendum`), so the agent can adapt
        refuse(gate.denied, "denied", "person", reason_addendum=f' Reason given by the user: "{why}".' if why else "")
        return
    if decision not in ("once", "session", "always"):
        run.fire(Event.REFUSED, Block(text.UNRECOGNIZED, "unrecognized_answer", by="person"))
        return
    if not one_shot and decision in ("session", "always"):
        state.session_keys.update(ask.keys)
        if decision == "always":
            remember_always(run.ctx.home.path, ask.keys)
    state.denials = 0
    run.fire(Event.GRANTED, Allow(text.USER_APPROVED.format(description=ask.description)))


def _breaker(state: ApprovalState, policy: Policy) -> str:
    if policy.breaker <= 0 or state.denials < policy.breaker:
        return ""
    return text.BREAKER.format(count=state.denials)


def _redacted(detail: str) -> str:
    from hermes.core.redact import Mode, Redactor, RedactPolicy, Source

    return str(Redactor(RedactPolicy(enabled=True)).redact(detail, Mode(source=Source.CODE, force=True)))


def blocked_summary(block: Block, kind: Kind, timeout: int) -> str | None:
    """The one line a user reads beside a refusal, for outcomes that have one."""
    if block.outcome is None or block.outcome == "unrecognized_answer":
        return None
    return text.summary(block.outcome, "code" if kind is Kind.CODE else "command", timeout)
