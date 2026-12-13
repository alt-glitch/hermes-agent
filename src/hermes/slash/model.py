"""Shared /model argument and persistence rules. Parsing never opens a profile or a connection."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from hermes.model import parse_reasoning

type Scope = Literal["default", "session", "global", "once"]

# v1.0 leaves out `main`'s Codex app-server runtime (`/model --runtime`, `model.openai_runtime`; SPEC-v1 section 6).
RUNTIME_UNAVAILABLE = ("The Codex app-server runtime (/model --runtime) is not available in this version of Hermes. "
                       "Conversations use the built-in runtime; nothing was changed, and model.openai_runtime in "
                       "config.yaml is left as it is.")


@dataclass(frozen=True, slots=True)
class Switch:
    target: str
    provider: str = ""
    reasoning: str = ""
    scope: Scope = "default"
    refresh: bool = False

    @property
    def reset(self) -> bool:
        return self.target.lower() == "reset"

    def persist(self, model: object) -> bool:
        """Explicit scope wins. An unconfigured profile keeps its first choice."""
        if self.reset:
            return False
        if self.scope != "default":
            return self.scope == "global"
        if isinstance(model, Mapping):
            return not (model.get("default") or model.get("provider")) or model.get("persist_switch_by_default") is True
        return not model


def parse(args: str) -> Switch:
    """Keep version tags and qualified IDs intact. Accept phone keyboards' long dashes."""
    tokens = iter(args.split())
    values: dict[str, str] = {}
    flags: set[str] = set()
    target = ""
    for raw in tokens:
        token = re.sub(r"^[\u2012\u2013—―](?=provider|reasoning|global|session|refresh|once|runtime)", "--", raw)
        if token == "--runtime" or token.startswith("--runtime="):
            raise ValueError(RUNTIME_UNAVAILABLE)
        if token in {"--provider", "--reasoning"}:
            value = next(tokens, "")
            if not value or value.startswith(("--", "\u2012", "\u2013", "—", "―")):
                raise ValueError(f"/model {token} requires a value.")
            values[token] = value
        elif token in {"--session", "--global", "--once", "--refresh", "--tui-session"}:
            flags.add("--session" if token == "--tui-session" else token)
        elif token.startswith("--") or target:
            raise ValueError("Use /model [id] [--provider name] [--reasoning level] [--session | --global].")
        else:
            target = token

    if "--once" in flags and "--global" in flags:
        raise ValueError("/model --once cannot be combined with --global")
    if "--session" in flags and "--global" in flags:
        raise ValueError("/model --session cannot be combined with --global")
    provider = values.get("--provider", "")
    if "--once" in flags and not (target or provider):
        raise ValueError("/model --once requires a model or provider.")
    reasoning = ""
    if "--reasoning" in values:
        parsed = parse_reasoning(values["--reasoning"])
        if parsed is None:
            raise ValueError("/model --reasoning takes none, minimal, low, medium, high, xhigh, max or ultra.")
        reasoning = parsed.requested or "none"
    if target.lower() == "reset" and (values or flags - {"--refresh"}):
        raise ValueError("/model reset takes no flags — it clears this session's model override so the "
                         "configured default applies again.")
    scope: Scope = "default"
    if "--once" in flags:
        scope = "once"
    elif "--session" in flags:
        scope = "session"
    elif "--global" in flags:
        scope = "global"
    return Switch(target, provider, reasoning, scope, "--refresh" in flags)
