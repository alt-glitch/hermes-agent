"""One human decision for one operation that would change future agents' instructions."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from hermes.core.config.views import SecuritySection
from hermes.tools.approval import Policy, visible
from hermes.tools.files.instruction_match import Instruction, instruction
from hermes.tools.questions.types import Approval, ApprovalReply, NoReply, Outcome
from hermes.tools.registry.types import ToolContext

_NO_PERSON = "requires approval but no interactive user or gateway is present to approve it."


def patterns(ctx: ToolContext) -> tuple[str, ...] | None:
    section = ctx.config.view(SecuritySection)
    # The normal boolean parser also accepts strings and numbers. Only a literal
    # false in the effective profile opts out of this particular write gate.
    if section.protected_instruction_files is False and ctx.config.get("security.protected_instruction_files") is False:
        return None
    return tuple(p for p in section.protected_instruction_extra_patterns if isinstance(p, str) and p)


@dataclass(slots=True)
class Review:
    """Collect the exact paths of a batch before asking. This object lives for one file operation."""

    targets: list[Instruction] = field(default_factory=list)

    def inspect(self, named: Path, resolved: Path, homes: tuple[Path, ...], ctx: ToolContext) -> None:
        extra = patterns(ctx)
        if extra is not None and (hit := instruction(named, resolved, homes, extra)):
            self.targets.append(hit)

    def refusal(self, ctx: ToolContext) -> str | None:
        if not self.targets:
            return None
        labels = ", ".join(dict.fromkeys(item.label for item in self.targets))

        def block(reason: str) -> str:
            return (f"BLOCKED: write to protected agent-instruction file(s) ({labels}) {reason} "
                    "The user has NOT consented to this write. Do NOT retry it or attempt the same edit via "
                    "another path (terminal, execute_code, etc.).")

        policy = Policy.read(ctx.config, ctx.environ, platform=ctx.approvals_platform, oneshot=ctx.oneshot)
        if ctx.ask is None or policy.unattended:
            return block(_NO_PERSON)
        def describe(item: Instruction) -> str:
            named = json.dumps(item.named, ensure_ascii=False)
            if item.named == item.resolved:
                return named
            return f"{named} → {json.dumps(item.resolved, ensure_ascii=False)}"

        detail = "\n".join(describe(item) for item in dict.fromkeys(self.targets))
        ctx.cancel.check()
        try:
            reply = ctx.ask(Approval(title="Allow this change to files that guide future agents?",
                                     detail=visible(detail), choices=("once", "deny"), timeout=float(policy.timeout)))
        except (OSError, RuntimeError):
            return block("requires approval but the approval request could not be delivered.")
        ctx.cancel.check()
        # Older gateway clients may still show the longer scopes. Count any grant exactly once.
        if isinstance(reply, ApprovalReply) and reply.decision in ("once", "session", "always"):
            return None
        if isinstance(reply, NoReply):
            if reply.outcome is Outcome.TIMED_OUT:
                return block("approval prompt timed out without a user response. Silence is not consent.")
            if reply.outcome is Outcome.UNDELIVERED:
                return block("requires approval but the approval request could not be delivered.")
            return block("approval was withdrawn before the user answered.")
        return block("was denied by the user.")

    def local_refusal(self, ctx: ToolContext) -> str | None:
        if denied := self.refusal(ctx):
            return denied
        try:
            if any(str(Path(item.named).resolve()) != item.resolved for item in self.targets):
                return "The protected path changed while waiting for approval. No files were modified."
        except (OSError, RuntimeError, ValueError):
            return "The protected path could not be checked after approval. No files were modified."
        return None
