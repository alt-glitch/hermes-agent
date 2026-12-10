"""The agent: one conversation, run turn by turn.

- `types`: `OneshotOptions`, the `hermes -z` flags.
- `transcript`: `Transcript`, the owner of the one-result-per-tool-call rule.
- `prompt/`: the system prompt as pure sections, pinned in a `PromptSnapshot`.
- `turn`: the turn loop as an explicit state machine.
- `oneshot`: `run_oneshot`, the `hermes -z` driver.
"""

from hermes.agent.oneshot import run as run_oneshot
from hermes.agent.types import OneshotOptions

__all__ = ["OneshotOptions", "run_oneshot"]
