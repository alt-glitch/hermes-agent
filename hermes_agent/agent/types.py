"""Types the agent package exposes to its callers, written by the `entry` lead before the `core`
lead's package lands: `hermes_agent.agent.oneshot.run(prompt, home, options) -> int` takes a
`OneshotOptions` (the `hermes -z` flags, parsed once by the CLI).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class OneshotOptions:
    """What `hermes -z PROMPT` was asked for beyond the prompt and the profile home.

    None means "not given": the profile's config decides. `ignore_user_config` and `ignore_rules`
    already fold in `--safe-mode` and `HERMES_IGNORE_USER_CONFIG=1`."""

    model: str | None = None
    provider: str | None = None
    reasoning: str | None = None
    toolsets: str | None = None              # comma-separated, as typed
    skills: tuple[str, ...] = ()             # each -s value, as typed (may hold commas)
    usage_file: str | None = None
    yolo: bool = False
    accept_hooks: bool = False
    pass_session_id: bool = False
    checkpoints: bool = False
    ignore_user_config: bool = False
    ignore_rules: bool = False
    safe_mode: bool = False
