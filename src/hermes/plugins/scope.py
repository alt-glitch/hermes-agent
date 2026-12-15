"""Plugins `main` had that this version of Hermes leaves out, and the names `main`'s core era gave plugins.

A plugin left out (operator, 2026-12-13) keeps its place: a profile that has it installed, enabled or selected
sees it listed with one plain sentence saying it is not available in this version and what happens instead. Its
folder, settings and data are never touched, so the previous Hermes (or a later version) still uses them.

`main` moved some features out of its core into catalog plugins and kept the old keys working
(`left_core_migration/rows.py`: `google_meet` in `plugins.enabled` meant the `google-meet` plugin). The same keys
select the same plugin here.
"""

from collections.abc import Mapping

LEFT_OUT: Mapping[str, str] = {
    # chat platforms
    "feishu": "The Feishu/Lark chat platform",
    "qqbot": "The QQ Bot chat platform",
    "weixin": "The Weixin chat platform",
    "xchat": "The X Chat platform",
    "teams-pipeline": "The Teams meeting pipeline",
    # tools and integrations
    "mcp-serve": "MCP server mode (`hermes mcp-serve`)",
    "agent-importers": "Importing other agents (`hermes import-agent`, `hermes migrate <agent>`)",
    "hermes-security": "The hermes-security plugin",
    "snyk": "The Snyk plugin",
    "langfuse": "Langfuse tracing",
    "blender": "The Blender plugin",
    "meshy": "The Meshy plugin",
    "touchdesigner": "The TouchDesigner plugin",
    "rea": "The rea plugin",
    "accent-picker": "The desktop accent picker",
    "hermes-memory-wiki": "The desktop Memory Wiki",
}
"""Official plugins `main` offered that this version leaves out: id -> what the user had."""

LEFT_OUT_MEMORY: Mapping[str, str] = {
    name: f"The {label} memory provider" for name, label in (
        ("honcho", "Honcho"), ("mem0", "Mem0"), ("hindsight", "Hindsight"), ("supermemory", "Supermemory"),
        ("openviking", "OpenViking"), ("retaindb", "RetainDB"), ("holographic", "Holographic"))}
"""External memory providers left out: `memory.provider` name (and plugin id) -> what the user had."""

CORE_ERA: Mapping[str, str] = {
    "google_meet": "google-meet",
    "model-providers/google": "google",
    "observability/langfuse": "langfuse",
    "teams_pipeline": "teams-pipeline",
    "platforms/qqbot": "qqbot", "qqbot-platform": "qqbot",
    "platforms/weixin": "weixin", "weixin-platform": "weixin",
    "platforms/feishu": "feishu", "feishu-platform": "feishu",
}
"""`main`'s keys for a feature that left its core, as written in `plugins.enabled`/`disabled` -> the plugin id."""


LEFT_OUT_COMMANDS: Mapping[str, str] = {"mcp-serve": "mcp-serve", "import-agent": "agent-importers",
                                        "claw": "agent-importers"}
"""`hermes <word>` commands a left-out plugin provided -> the plugin."""


def plugin_id(name: str) -> str:
    """The plugin *name* selects: itself, or the plugin a core-era key became."""
    return CORE_ERA.get(name, name)


def left_out(plugin: str) -> str | None:
    """The plain sentence for a left-out plugin (by id or core-era key), else None."""
    plugin = plugin_id(plugin)
    what = LEFT_OUT.get(plugin) or LEFT_OUT_MEMORY.get(plugin)
    if what is None:
        return None
    instead = ("built-in memory is used instead" if plugin in LEFT_OUT_MEMORY else
               "the plugin stays off")
    return (f"{what} is not available in this version of Hermes: {instead}. Its folder, settings and data are "
            "kept as they are.")


def left_out_command(word: str) -> str | None:
    """What `hermes <word>` says when *word* was a left-out plugin's command (and no plugin for this API provides it
    now), else None."""
    plugin = LEFT_OUT_COMMANDS.get(word)
    what = LEFT_OUT.get(plugin) if plugin else None
    if what is None:
        return None
    return f"{what} is not available in this version of Hermes, so nothing was done."

LEFT_CORE_PROVIDERS: Mapping[str, tuple[str, str]] = {
    **dict.fromkeys(
        (
            "copilot",
            "github-copilot",
            "github-models",
            "github-model",
            "github",
            "copilot-acp",
            "github-copilot-acp",
            "copilot-acp-agent",
        ),
        ("GitHub Copilot", "github-copilot"),
    ),
    **dict.fromkeys(
        (
            "gemini",
            "google",
            "google-gemini",
            "google-ai-studio",
            "google-ai-ultra",
            "google-account",
            "solstice",
            "solstice-oauth",
        ),
        ("Google (Gemini & Google AI Ultra)", "google"),
    ),
}
"""Model providers that left `main`'s core for a plugin, by every name `main` read them under: (label, plugin)."""


def left_core_sentence(provider: str) -> tuple[str, str] | None:
    """(label, plugin) of a provider that left `main`'s core, by any name `main` read it under, else None."""
    return LEFT_CORE_PROVIDERS.get(provider.strip().lower())
