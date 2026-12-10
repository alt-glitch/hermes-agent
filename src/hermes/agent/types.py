"""What a caller hands the agent to start work: the `hermes -z` flags, parsed once by the CLI."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class OneshotOptions:
    """What `hermes -z PROMPT` was asked for beyond the prompt, the home, the environment and the
    working directory. None or empty means "not given": the profile's config decides.

    `ignore_user_config` and `ignore_rules` already fold in `--safe-mode` and
    `HERMES_IGNORE_USER_CONFIG=1`; `toolsets` and `skills` are already split on commas."""

    model: str | None = None
    provider: str | None = None
    reasoning: str | None = None
    toolsets: tuple[str, ...] | None = None
    skills: tuple[str, ...] = ()
    usage_file: str | None = None
    yolo: bool = False
    accept_hooks: bool = False
    pass_session_id: bool = False
    checkpoints: bool = False
    ignore_user_config: bool = False
    ignore_rules: bool = False
