"""Profile-owned external hook commands and their stdin/stdout protocol."""

from hermes.tools.shell_hooks.config import EVENTS, Script, configured, outbound
from hermes.tools.shell_hooks.consent import Approval, Consent
from hermes.tools.shell_hooks.run import Block, Context, Continue, Directive, Escalate, Modify, Result, Runner, wire

__all__ = [
    "EVENTS", "Approval", "Block", "Consent", "Context", "Continue", "Directive", "Escalate",
    "Modify", "Result", "Runner", "Script", "configured", "outbound", "wire",
]
