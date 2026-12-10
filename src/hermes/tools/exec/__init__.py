"""Command execution: where commands run, how a child is started and ended, the terminal and
process_manage tools.

- `policy`: `TerminalPolicy` (the `terminal.*` settings, parsed once), `BACKENDS` (one `BackendSpec`
  row per backend name), `isolated()` and `unavailable()`.
- `backends/`: one module per backend (`local`, `docker`, `ssh`, `singularity`, `modal`, `daytona`,
  `vercel`) behind the `Backend` protocol in `backends/_base`.
- `_spawn`: the one spawn-and-kill primitive (own session, `ProcessId` handles, whole-tree kill).
- `_env`: the allowlisted environment every child gets.
- `_shell`: the wrapper that carries `cd` and exports between commands on every backend.
- `_environment`: the conversation's backend, shell state and processes; teardown and notices.
- `_processes`, `_completion`: background processes and their once-only completion.
- `terminal`, `process_manage`: the tool handlers. `_output`, `_hints`, `_guards`: what the model
  sees of a command, the recovery hint, the foreground refusals.
- `local`: bounded helper runs for other tool families (ripgrep, git, node).
"""

from hermes.tools.exec._completion import Notice, completions, expecting, next_completion
from hermes.tools.exec._env import child_environ
from hermes.tools.exec.local import run_bounded, run_text
from hermes.tools.exec.policy import (
    BACKENDS,
    BackendSpec,
    PolicyError,
    TerminalPolicy,
    isolated,
    policy,
    unavailable,
)

__all__ = [
    "BACKENDS", "BackendSpec", "Notice", "PolicyError", "TerminalPolicy", "child_environ", "completions", "expecting",
    "isolated", "next_completion", "policy", "run_bounded", "run_text", "unavailable",
]
