"""What a `config` key names: its segments, whether it is an environment setting or a credential,
whether the schema knows it, and how its value prints."""

from __future__ import annotations

import json
import re
from functools import cache
from typing import Any, NamedTuple

from hermes.core.config import schema

MISSING = object()

# Bare names `config set` routes to `.env` through the credential lifecycle.
_ENV_CONFIG_KEYS = frozenset(
    {
        "OPENROUTER_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "VOICE_TOOLS_OPENAI_KEY",
        "EXA_API_KEY",
        "PARALLEL_API_KEY",
        "FIRECRAWL_API_KEY",
        "FIRECRAWL_API_URL",
        "FIRECRAWL_GATEWAY_URL",
        "TOOL_GATEWAY_URL",
        "CONNECTOR_GATEWAY_URL",
        "TOOL_GATEWAY_DOMAIN",
        "TOOL_GATEWAY_SCHEME",
        "TOOL_GATEWAY_USER_TOKEN",
        "TAVILY_API_KEY",
        "PERPLEXITY_API_KEY",
        "API_SERVER_KEY",
        "BROWSERBASE_API_KEY",
        "BROWSERBASE_PROJECT_ID",
        "BROWSER_USE_API_KEY",
        "FAL_KEY",
        "TELEGRAM_BOT_TOKEN",
        "DISCORD_BOT_TOKEN",
        "TERMINAL_SSH_HOST",
        "TERMINAL_SSH_USER",
        "TERMINAL_SSH_KEY",
        "SUDO_PASSWORD",
        "SLACK_BOT_TOKEN",
        "SLACK_APP_TOKEN",
        "GITHUB_TOKEN",
    }
)
ENV_SHAPE = re.compile(r"^[A-Z][A-Z0-9_]*$")
# Leaf names whose value is a credential (exact match, so `token_count` stays visible).
_SECRET_LEAVES = frozenset(
    {
        "api_key",
        "apikey",
        "key",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "secret",
        "client_secret",
        "password",
        "passwd",
        "authorization",
        "private_key",
        "bearer",
        "jwt",
    }
)
_SECRET_SUFFIXES = ("_api_key", "_token", "_secret", "_password", "_key", "_access_key")
_PUBLIC_SUFFIXES = ("_url", "_host", "_user", "_id", "_domain", "_scheme")
PLACEHOLDER = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*\}$")
# Per-platform display settings `platforms.<name>.<key>` reads from `display.platforms`.
DISPLAY_KEYS = frozenset(
    {
        "busy_ack_detail",
        "busy_steer_ack_enabled",
        "cleanup_progress",
        "interim_assistant_messages",
        "live_status",
        "long_running_notifications",
        "reasoning_style",
        "show_reasoning",
        "streaming",
        "suppress_warning_notifications",
        "tool_preview_length",
        "tool_progress",
        "tool_progress_grouping",
    }
)
# Roots the runtime reads that the defaults leave out, and roots whose sub-keys are user-named.
_EXTRA_ROOTS = frozenset(
    {
        "allow_all_users",
        "always_log_local",
        "custom_providers",
        "fallback_model",
        "filter_silence_narration",
        "group_sessions_per_user",
        "image_gen",
        "known_builtin_toolsets",
        "known_plugin_toolsets",
        "mcp_servers",
        "multiplex_profiles",
        "platform_toolsets",
        "platforms",
        "plugins",
        "profile_routes",
        "require_mention",
        "reset_triggers",
        "signal",
        "smart_model_routing",
        "stt_echo_transcripts",
        "thread_sessions_per_user",
        "timeouts",
        "tool_gateway_declined_tools",
        "unauthorized_dm_behavior",
        "video_gen",
    }
)
_OPEN_ROOTS = frozenset(
    {
        "bluebubbles",
        "channel_prompts",
        "checkpoints",
        "command_allowlist",
        "credential_pool_strategies",
        "custom_providers",
        "discord",
        "email",
        "goals",
        "hooks",
        "loops",
        "matrix",
        "mattermost",
        "mcp_servers",
        "model_catalog",
        "personalities",
        "plugins",
        "providers",
        "quick_commands",
        "secrets",
        "server_actions",
        "sessions",
        "signal",
        "slack",
        "sms",
        "telegram",
        "whatsapp",
    }
)
# Unseeded paths a reader uses: backend selection keys, then core keys covering their subtree.
_SELECTION_KEYS = frozenset(
    [
        f"{area}.{k}"
        for area in ("image_gen", "stt", "tts", "video_gen")
        for k in ("backend", "cloud_provider", "provider", "use_gateway")
    ]
    + [
        "browser.cloud_provider",
        "browser.use_gateway",
        "web.backend",
        "web.extract_backend",
        "web.search_backend",
        "web.use_gateway",
    ]
)
_RUNTIME_TREES = ("computer_use.backend", "dashboard.kanban", "agent.personalities", "dashboard.sessions")
_AGGREGATOR_FIELDS = frozenset({"provider", "model", "reasoning_effort"})
_PRESET_FIELDS = frozenset(
    {
        "reference_models",
        "aggregator",
        "reference_temperature",
        "aggregator_temperature",
        "reference_timeout",
        "degraded_reference_policy",
        "fanout",
        "enabled",
    }
)


def is_env_config_key(key: str) -> bool:
    """A bare credential name `config set` saves to `.env` through the credential rules."""
    upper = key.upper()
    return "." not in key and (
        upper in _ENV_CONFIG_KEYS
        or upper.endswith(("_API_KEY", "_TOKEN", "_SECRET"))
        or upper.startswith("TERMINAL_SSH")
    )


def split_key(key: str) -> list[str]:
    """A dotted key's segments; `\\.` is a literal dot."""
    return [part.replace("\0", ".") for part in key.replace("\\.", "\0").split(".")]


def nested(tree: Any, parts: list[str]) -> Any:
    """The value at *parts*, preferring the longest existing literal dotted key at each mapping
    (`models.grok-4.6.context_length` reads the `grok-4.6` entry)."""
    i = 0
    while i < len(parts):
        if isinstance(tree, list):
            try:
                tree, i = tree[int(parts[i])], i + 1
            except ValueError, IndexError:
                return MISSING
        elif isinstance(tree, dict):
            n = next((n for n in range(len(parts) - i, 0, -1) if ".".join(parts[i : i + n]) in tree), 0)
            if not n:
                return MISSING
            tree, i = tree[".".join(parts[i : i + n])], i + n
        else:
            return MISSING
    return tree


def is_secret_key(key: str) -> bool:
    """Whether the last segment of *key* names a credential value."""
    leaf = key.rsplit(".", 1)[-1].lower().replace("-", "_")
    if is_env_config_key(key):
        return not leaf.endswith(_PUBLIC_SUFFIXES)
    return leaf in _SECRET_LEAVES or leaf.endswith(_SECRET_SUFFIXES)


def maskable(value: Any) -> str:
    """The text a scalar under a secret key shows masked; numbers count (YAML reads `1234` as int)."""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    return value if isinstance(value, str) else ""


def redact_value(value: Any, depth: int = 0, secret: bool = False) -> Any:
    """A copy of *value* with every scalar at or below a credential-named key masked, lists
    included (`api_key: [sk-...]`)."""
    if depth > 20:
        return value
    if isinstance(value, dict):
        return {
            k: redact_value(v, depth + 1, secret or (isinstance(k, str) and is_secret_key(k))) for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_value(v, depth + 1, secret) for v in value]
    text = maskable(value)
    return mask_secret(text) if secret and text and not PLACEHOLDER.match(text) else value


def format_value(value: Any, *, as_json: bool) -> str:
    if as_json:
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (dict, list)):
        return _yaml_block(value).rstrip()
    return str(value)


def _yaml_block(value: Any) -> str:
    """Block YAML as users read it (ruamel's safe emitter, YAML 1.1 quoting, no sort)."""
    import io

    from ruamel.yaml import YAML
    from ruamel.yaml.resolver import VersionedResolver

    class Yaml11(VersionedResolver):
        @property
        def processing_version(self) -> tuple[int, int]:
            return (1, 1)

    yaml = YAML(typ="safe", pure=True)
    yaml.Resolver = Yaml11
    yaml.default_flow_style, yaml.allow_unicode, yaml.width = False, True, 80
    yaml.sort_base_mapping_type_on_output = False
    yaml.indent(mapping=2, sequence=4, offset=2)
    out = io.StringIO()
    yaml.dump(value, out)
    return out.getvalue()


def roots() -> frozenset[str]:
    return frozenset(schema.defaults()) | _EXTRA_ROOTS | _OPEN_ROOTS


def validate(key: str) -> tuple[bool, str | None]:
    """Whether the schema (or a known runtime reader) knows *key*, and a near-miss suggestion."""
    known, suggestion = _schema_knows(key)
    if known or not key:
        return known, suggestion
    parts = split_key(key)
    dotted = ".".join(parts)
    preset = (
        len(parts) in (4, 5)
        and parts[:2] == ["moa", "presets"]
        and parts[3] in _PRESET_FIELDS
        and bool(parts[2])
        and parts[2] == parts[2].strip()
        and (len(parts) == 4 or (parts[3] == "aggregator" and parts[4] in _AGGREGATOR_FIELDS))
    )
    runtime = dotted in _SELECTION_KEYS or any(dotted == t or dotted.startswith(t + ".") for t in _RUNTIME_TREES)
    return (True, None) if preset or runtime else (False, suggestion)


def _schema_knows(key: str) -> tuple[bool, str | None]:
    import difflib

    def closest(word: str, names: set[str]) -> str | None:
        return next(iter(difflib.get_close_matches(word, sorted(names), n=1, cutoff=0.6)), None)

    if not key:
        return False, None
    segs = split_key(key)
    top, defaults = segs[0], schema.defaults()
    if top.startswith("_") or top == "platforms" or key == "terminal.singularity_image":
        return True, None
    known = set(roots())
    if top not in known:
        near = closest(top, known)
        rest = ".".join(segs[1:])
        return False, None if near is None else f"{near}.{rest}" if rest else near
    if top in _OPEN_ROOTS:
        return True, None
    node, consumed = defaults.get(top), [top]
    for seg in segs[1:]:
        if seg == "platforms" or not isinstance(node, dict) or not node:
            return True, None
        if seg not in node:
            rest = ".".join(segs[len(consumed) :])
            if split_key(rest)[0] in set(defaults) | _OPEN_ROOTS and validate(rest)[0]:
                return False, rest
            sibling = closest(seg, set(node))
            return False, None if sibling is None else ".".join([*consumed, sibling])
        consumed.append(seg)
        node = node[seg]
    return True, None


def mask_secret(value: str, empty: str = "") -> str:
    """`sk-p...7890`; `***` under 12 characters; control and invisible characters dropped first."""
    value = re.sub(r"[\x00-\x1f\x7f\x80-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064]", "", value) if value else value
    if not value:
        return empty
    return "***" if len(value) < 12 else f"{value[:4]}...{value[-4:]}"


def display_platform_key(segs: list[str]) -> tuple[list[str], str | None]:
    """`platforms.<name>.<display setting>` (or its `gateway.platforms` spelling) as the path the
    runtime reads, `display.platforms.<name>.<setting>`, and the legacy spelling typed, if any."""
    legacy = ".".join(segs) if len(segs) >= 3 and segs[:2] == ["gateway", "platforms"] else None
    if legacy is not None:
        segs = segs[1:]
    if len(segs) == 3 and segs[0] == "platforms" and segs[2] in DISPLAY_KEYS:
        segs = ["display", "platforms", segs[1], segs[2]]
    return segs, legacy


class EnvSetting(NamedTuple):
    """One environment setting Hermes enumerates (`data/env_settings.json`)."""

    name: str
    category: str
    secret: bool
    advanced: bool
    tools: tuple[str, ...]


@cache
def _env_data() -> dict[str, Any]:
    from importlib.resources import files

    return json.loads(files("hermes.cli").joinpath("data", "env_settings.json").read_text(encoding="utf-8"))


def env_settings() -> tuple[EnvSetting, ...]:
    """The settings `config check` lists, in its order."""
    return tuple(EnvSetting(n, c, s, a, tuple(t)) for n, c, s, a, t in _env_data()["optional"])


def is_registered_env_name(name: str) -> bool:
    data = _env_data()
    return (
        any(row[0] == name for row in data["optional"])
        or name in data["extra"]
        or name.endswith(tuple(data["self_configuring"]))
    )


def is_env_setting_key(key: str) -> bool:
    """A bare key `config` keeps in `.env`: any UPPER_SNAKE name, and a registered name in any case
    (`discord_home_channel`)."""
    return "." not in key and (bool(ENV_SHAPE.match(key)) or is_registered_env_name(key.upper()))
