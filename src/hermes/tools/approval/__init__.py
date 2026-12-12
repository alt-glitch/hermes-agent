"""Approval: which commands and scripts may run without asking, which need a person, and which
never run through the agent.

- `detect/`: the shell parser and the rule table (`scan`, `Finding`, `Scan`); pure and linear.
- `policy`: `Policy.read` parses `approvals.*`, `command_allowlist`, yolo and the unattended
  contexts once; `Mode`, `Unattended`.
- `decide`: the pure decision (`decide(request, policy, session_keys) -> Allow | Block | Ask`),
  `Request`, `Kind`; `allowlist_entry` for the allowlist's command-text entries.
- `gate`: the state machine from a decision to a verdict (guardian, then a person through
  `ToolContext.ask`); `check(request, ctx)`.
- `grants`: "always" answers written to `command_allowlist`.
- `display`: `visible`, the copy of a command a person is shown (invisible characters spelled out).
"""

from hermes.tools.approval.decide import (
    Allow,
    Ask,
    Assessment,
    Block,
    Decision,
    Kind,
    Request,
    allowlist_entry,
    assess,
    decide,
)
from hermes.tools.approval.display import visible
from hermes.tools.approval.gate import TRANSITIONS, Event, Stage, Verdict, blocked_summary, check
from hermes.tools.approval.policy import Mode, Policy, Unattended, parse_mode
from hermes.tools.registry.types import Guardian

__all__ = [
    "TRANSITIONS",
    "Allow",
    "Ask",
    "Assessment",
    "Block",
    "Decision",
    "Event",
    "Guardian",
    "Kind",
    "Mode",
    "Policy",
    "Request",
    "Stage",
    "Unattended",
    "Verdict",
    "allowlist_entry",
    "assess",
    "blocked_summary",
    "check",
    "decide",
    "parse_mode",
    "visible",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["detect", "display", "gate", "grants", "policy", "suggest"]
