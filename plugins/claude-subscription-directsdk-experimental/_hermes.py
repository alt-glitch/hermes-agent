"""What this provider reads from Hermes, through the plugin API (`hermes_plugin`, API 1.1) only.

The provider's modules used to import Hermes' internals for these (`hermes_cli.config`,
`hermes_constants`, `agent.secret_scope`, `agent.reasoning_effort`, `tools.schema_sanitizer`,
`tools.environments.local_env_policy`). Now the transport binds the request it is serving here
(`bind`), and the same few questions are answered from it: the profile's settings, its secrets, its
environment for the CLI (Hermes' child allowlist plus the names `plugin.toml` declares), and where
the profile keeps this plugin's data. Outside a request (nothing bound) each answer is its default.
"""

from __future__ import annotations

import contextvars
import os
from pathlib import Path

_CALL = contextvars.ContextVar("claude_directsdk_call", default=None)

# The data folder `main`'s plugin used (`<profile>/plugin-data/claude-subscription-directsdk/`), kept so
# the CLI's working directory, and with it the start of every request it sends, does not move.
DATA_FOLDER = "claude-subscription-directsdk"
EFFORT_LADDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")


def bind(call):
    return _CALL.set(call)


def unbind(token):
    _CALL.reset(token)


def current():
    return _CALL.get()


def environ():
    """The environment the CLI starts from."""
    call = _CALL.get()
    return dict(call.environ) if call is not None else dict(os.environ)


def settings():
    """The profile's settings for this plugin (each declared one, defaulted)."""
    call = _CALL.get()
    return call.plugin.settings if call is not None else {}


def secret(name):
    """A declared secret of the profile (its `.env`, then the environment), or None."""
    call = _CALL.get()
    if call is None:
        return os.environ.get(name) or None
    value = call.plugin.secret(name)
    return value.strip() if isinstance(value, str) and value.strip() else None


def data_root():
    """`<profile>/plugin-data`, or None outside a request."""
    call = _CALL.get()
    return Path(call.plugin.data_dir).parent if call is not None else None


def profile_key():
    """A name for the profile the request serves (for once-per-profile warnings)."""
    root = data_root()
    return str(root.parent) if root is not None else ""


def clamp_effort(effort, supported):
    """*effort* as one of *supported*: unchanged when supported or not a ladder level, else the nearest weaker
    supported level ("none" is never a target for an enabled ask), else the weakest supported one."""
    requested = str(effort or "").strip().lower()
    if not requested or not supported:
        return effort
    levels = [level for level in (str(s).strip().lower() for s in supported) if level in EFFORT_LADDER]
    if not levels or requested in levels or requested not in EFFORT_LADDER:
        return effort
    candidates = [level for level in levels if level != "none"]
    if not candidates:
        return effort
    rank = EFFORT_LADDER.index(requested)
    weaker = [level for level in candidates if EFFORT_LADDER.index(level) < rank]
    return max(weaker, key=EFFORT_LADDER.index) if weaker else min(candidates, key=EFFORT_LADDER.index)


_UNIONS = ("anyOf", "oneOf")
_CARRIED = ("title", "description", "default", "examples")


def strip_nullable_unions(schema):
    """Every `anyOf`/`oneOf` of exactly one schema and `{"type": "null"}` replaced by that schema (Anthropic
    refuses the null branch; optional fields are already optional through `required`), carrying the union's
    title, description, default (not beside a `$ref`) and examples. Bottom-up; the input is not changed."""
    if isinstance(schema, list):
        return [strip_nullable_unions(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    node = {key: strip_nullable_unions(value) for key, value in schema.items()}
    for key in _UNIONS:
        branches = node.get(key)
        if not isinstance(branches, list):
            continue
        kept = [b for b in branches if not (isinstance(b, dict) and b.get("type") == "null")]
        if len(kept) == 1 and len(kept) != len(branches):
            survivor = dict(kept[0]) if isinstance(kept[0], dict) else {}
            for meta in _CARRIED:
                if meta in node and meta not in survivor and not (meta == "default" and "$ref" in survivor):
                    survivor[meta] = node[meta]
            return strip_nullable_unions(survivor)
    return node
