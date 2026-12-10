"""`Facts`: everything a section reads, derived once from `PromptInputs`.

Sections never read the process environment, the clock or config files themselves: the
environment is `inputs.environ`, the clock is `inputs.started` (or the rebuild moment),
host facts come from `hermes_core.platform`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import tzinfo
from typing import TYPE_CHECKING, Any

from hermes_core import clock, paths, platform, scalars

if TYPE_CHECKING:
    from hermes_agent.agent.prompt.types import PromptInputs

# Backends whose tools run in a sandbox or on another host: the host's OS, home and cwd would mislead.
REMOTE_BACKENDS = frozenset({"docker", "modal", "daytona", "ssh", "vercel_sandbox", "managed_modal"})


@dataclass(frozen=True, slots=True)
class Facts:
    inputs: PromptInputs
    names: frozenset[str]
    toolsets: frozenset[str]
    oneshot: bool
    started: clock.Instant
    now: clock.Instant
    context_length: int | None
    pass_session_id: bool
    skip_context_files: bool
    skip_memory: bool
    zone: tzinfo
    zone_name: str            # the configured IANA name; "" means server-local
    backend: str              # terminal backend: "local", "docker", ...
    wsl: bool
    user_home: str

    @classmethod
    def of(cls, inputs: PromptInputs, oneshot: bool | None, toolsets: frozenset[str] | None,
           now: clock.Instant | None, context_length: int | None, pass_session_id: bool,
           skip_context_files: bool, skip_memory: bool) -> Facts:
        env = inputs.environ
        zone, zone_name = _zone(inputs)
        backend = terminal_backend(inputs.config, env)
        return cls(
            inputs=inputs, names=inputs.tool_names,
            toolsets=inputs.tool_names if toolsets is None else toolsets,
            oneshot=env.get("HERMES_SINGLE_QUERY_SESSION", "") == "1" if oneshot is None else oneshot,
            started=inputs.started, now=inputs.started if now is None else now,
            context_length=context_length if isinstance(context_length, int) and context_length > 0 else None,
            pass_session_id=pass_session_id, skip_context_files=skip_context_files, skip_memory=skip_memory,
            zone=zone, zone_name=zone_name, backend=backend, wsl=platform.is_wsl(),
            user_home=paths.user_home(env) or "")

    def agent(self, key: str, default: Any = None) -> Any:
        return self.inputs.config.get(("agent", key), default)

    def agent_flag(self, key: str) -> bool:
        """The default-on `agent.*` toggles (guidance blocks, toolchain probe)."""
        return scalars.parse_bool(self.agent(key), True)

    @property
    def remote(self) -> bool:
        return self.backend in REMOTE_BACKENDS


def terminal_backend(config: Any, environ: Any) -> str:
    """Where tools run: `TERMINAL_ENV` over `terminal.backend`, default local."""
    return (environ.get("TERMINAL_ENV") or str(config.get("terminal.backend") or "") or "local").strip().lower()


def wants_toolchain(config: Any, environ: Any) -> bool:
    """Whether the prompt carries the toolchain line: a local backend and `agent.environment_probe`
    (default on). Lets a caller start the probe before the prompt is built."""
    return (terminal_backend(config, environ) not in REMOTE_BACKENDS
            and scalars.parse_bool(config.get(("agent", "environment_probe")), True))


def _zone(inputs: PromptInputs) -> tuple[tzinfo, str]:
    """`HERMES_TIMEZONE`, then config `timezone`, else server-local. An unknown name falls back
    to server-local, as the old clock did (it logged and carried on)."""
    name = (inputs.environ.get("HERMES_TIMEZONE") or "").strip()
    if not name:
        configured = inputs.config.get("timezone")
        name = configured.strip() if isinstance(configured, str) else ""
    if name:
        try:
            return clock.named_zone(name), name
        except clock.UnknownZone:
            pass
    return clock.host_zone(inputs.environ), ""
