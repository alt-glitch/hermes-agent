"""Data for the config.yaml migration ladder (``migrations``): the rows that rewrite a key only
while it still holds what Hermes itself once wrote there, the side effects a step asks its caller
to perform, and the fixed values the step functions compare against."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

SUPPORT_FLOOR: Final = 12
"""A stamp below this is refused: the steps and env bridges older files needed are gone."""


class _Sentinel:
    __slots__ = ("_name",)

    def __init__(self, name: str) -> None:
        self._name = name

    def __repr__(self) -> str:
        return self._name


MISSING: Final = _Sentinel("MISSING")
"""In ``Row.old``: the key is absent or null. Elsewhere: no value at that path."""
PRESENT: Final = _Sentinel("PRESENT")
"""In ``Row.old``: the key is there, whatever it holds."""
SET: Final = _Sentinel("SET")
"""In ``Row.old``: the key is there and not null."""
DROP: Final = _Sentinel("DROP")
"""As ``Row.new``: delete the key."""


class Word(str):
    """In ``Row.old``: any string equal to this word after stripping and lowercasing."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class Row:
    """``section.key`` becomes ``new`` while it holds one of ``old``. Hermes wrote those values
    (a template default, a retired key); a value the user chose matches none of them and stays.
    Several keys in one row are rewritten together and announced once."""

    section: str
    keys: tuple[str, ...]
    old: tuple[object, ...]
    new: object
    added: str
    message: str
    unless: str = ""  # leave the row alone when the section also holds this key
    create: bool = False  # a missing or malformed section counts as empty instead of skipping


# Side effects outside config.yaml. Each is idempotent, so a pass interrupted after running its
# effects but before writing the file can simply run again. ``at`` is the index in
# ``Migrated.notices`` the effect's own lines belong before, so output keeps step order.

@dataclass(frozen=True, slots=True)
class ClearEnv:
    """For each name the profile has a non-empty value for (process env, then ``.env``), write
    ``NAME=`` to ``.env`` and print ``notice`` with ``{name}`` filled in."""

    names: tuple[str, ...]
    notice: str
    at: int = 0


@dataclass(frozen=True, slots=True)
class MakeDir:
    """Create ``<home>/<parts...>`` with parents. On ``OSError`` add ``warning`` (``{path}``,
    ``{error}`` filled in) to the warnings instead."""

    parts: tuple[str, ...]
    warning: str
    at: int = 0


@dataclass(frozen=True, slots=True)
class StripSoulProtocol:
    """In the SOUL.md of the default profile and every live named profile under the home's root,
    remove the section headed ``heading`` (``bots.roster_probe.strip_legacy_protocol``). If any
    file changed, add ``added`` and print ``notice`` (``{profiles}``: the comma-joined names)."""

    heading: str
    added: str
    notice: str
    at: int = 0


@dataclass(frozen=True, slots=True)
class RemoveEnvIfEquals:
    """When ``name`` (``.env`` first, then the process env) stripped equals ``value``, remove it
    from ``.env`` and print ``notice``."""

    name: str
    value: str
    notice: str
    at: int = 0


Effect = ClearEnv | MakeDir | StripSoulProtocol | RemoveEnvIfEquals

CLEAR_LEGACY_MODEL_ENV: Final = ClearEnv(
    ("LLM_MODEL", "OPENAI_MODEL"),
    "  ✓ Cleared {name} from .env (no longer used — config.yaml is source of truth)")
CURATOR_LOGS: Final = MakeDir(("logs", "curator"), "Could not create {path}: {error}")
SOUL_PROTOCOL: Final = StripSoulProtocol(
    "## Messaging other agents",
    "removed legacy Bot Mode section from SOUL.md ({profiles})",
    "  ✓ Removed the plugin-era 'Messaging other agents' section from SOUL.md ({profiles}) — Bot Chat "
    "sessions now get the live roster instead.")

LEGACY_VERCEL_RUNTIME: Final = "node24"
DEFAULT_VERCEL_IMAGE: Final = "vercel/sandbox/universal:latest"
VERCEL_RUNTIME_ENV: Final = RemoveEnvIfEquals(
    "TERMINAL_VERCEL_RUNTIME", LEGACY_VERCEL_RUNTIME,
    "  ✓ Cleared TERMINAL_VERCEL_RUNTIME from .env (was the old default; the image is used instead)")

DEFAULT_SANDBOX_IMAGE: Final = "nousresearch/hermes-sandbox:desktop"
LEGACY_SANDBOX_IMAGES: Final = (
    "nikolaik/python-nodejs:python3.11-nodejs20", "nikolaik/python-nodejs:python3.14-nodejs22")


def _row(section: str, key: str, old: object, new: object, added: str, message: str, unless: str = "") -> Row:
    return Row(section, (key,), (old,), new, added, message, unless)


ROWS: Final[dict[int, tuple[Row, ...]]] = {
    25: (_row("model_catalog", "ttl_hours", 24, 1, "model_catalog.ttl_hours 24→1",
              "  ✓ Lowered model_catalog.ttl_hours to 1 (hourly picker refresh)"),),
    # The "auto" sentinel was more noise than signal; an explicit true/false stays.
    31: (Row("agent", ("verify_on_stop",), (MISSING, Word("auto")), False, "agent.verify_on_stop=false",
             "  ✓ Turned off verify-on-stop (agent.verify_on_stop: false). Set it to true to re-enable, or "
             "\"auto\" for the legacy surface-aware behavior.", create=True),),
    # v30 persisted its literal default true; no off-switch existed until v31, so it was never a choice.
    32: (_row("agent", "verify_on_stop", True, False, "agent.verify_on_stop=false",
              "  ✓ Turned off verify-on-stop (agent.verify_on_stop: false) — the old default was written into "
              "your config as a literal true. Set it to true again to re-enable, or \"auto\" for the legacy "
              "surface-aware behavior."),),
    35: (_row("display", "background_process_notifications", Word("all"), "concise",
              "display.background_process_notifications=concise (was: all)",
              "  ✓ Background process notifications switched from 'all' to 'concise' — completions now show "
              "a one-line status message instead of the raw output dump. Set "
              "display.background_process_notifications: all to restore the old behavior."),),
    36: (_row("delegation", "max_iterations", 50, 250, "delegation.max_iterations=250 (was: 50)",
              "  ✓ Raised delegation.max_iterations from 50 to 250 — subagents now get a larger per-child "
              "tool-call budget so delegated work finishes instead of truncating. Set "
              "delegation.max_iterations back to 50 to restore the old cap."),),
    37: (_row("delegation", "max_concurrent_children", 3, 10, "delegation.max_concurrent_children=10 (was: 3)",
              "  ✓ Raised delegation.max_concurrent_children from 3 to 10 — independent delegated children "
              "now fan out wider in parallel. Each child consumes API tokens independently; set "
              "delegation.max_concurrent_children back to 3 to restore the old cap."),),
    # ttl_hours: 1 is what v25 wrote; any other value is still honoured by the catalog.
    40: (_row("model_catalog", "ttl_hours", 1, DROP, "model_catalog.ttl_hours 1 → ttl_minutes 20 (default)",
              "  ✓ Model catalog now refreshes every 20 minutes (model_catalog.ttl_minutes)",
              unless="ttl_minutes"),),
    # Unpinned cron jobs run on their creation snapshot now; the guard has nothing to gate.
    42: (_row("cron", "model_drift_guard", SET, DROP, "removed cron.model_drift_guard",
              "  ✓ Removed cron.model_drift_guard — unpinned cron jobs now keep running on the model/provider "
              "they were created under when the global default changes, instead of being skipped. Pin a job "
              "or set cron.model to move it."),),
    43: (_row("gateway", "multiplex_profile_allowlist", PRESENT, DROP, "removed gateway.multiplex_profile_allowlist",
              "  ✓ Removed gateway.multiplex_profile_allowlist — the multiplexing gateway now serves every "
              "profile under profiles/. Delete or archive a profile you do not want served."),),
    # One step: a step retried whole must not rewrite a key the user set back in between.
    44: (_row("curator", "stale_after_days", 30, 14, "curator.stale_after_days=14 (was: 30)",
              "  ✓ curator.stale_after_days 30→14 — unused skills are flagged stale after two weeks."),
         _row("curator", "archive_after_days", 90, 30, "curator.archive_after_days=30 (was: 90)",
              "  ✓ curator.archive_after_days 90→30 — skills unused for a month are archived to "
              "skills/.archive/ (recoverable with `hermes curator restore`). Set it back to 90 to keep the "
              "old window.")),
    # The template seeder and `doctor --fix` copied the briefly shipped 256000 cap into config.yaml.
    47: (_row("compression", "threshold_tokens", 256000, DROP,
              "removed compression.threshold_tokens: 256000 (the old default)",
              "  ✓ Removed compression.threshold_tokens: 256000 — the old default. Compaction follows "
              "compression.threshold (50% of the window) again. Set threshold_tokens to a token count to cap "
              "it on purpose."),),
    # Dropped, not rewritten to the new image: a written image is a pin, and a pin recreates a
    # persisted container without asking.
    48: tuple(
        _row("terminal", key, old, DROP, f"terminal.{key} unset (follows the default, {DEFAULT_SANDBOX_IMAGE})",
             f"  ✓ terminal.{key}: was the old default; now follows the default sandbox image "
             f"({DEFAULT_SANDBOX_IMAGE})")
        for legacy in LEGACY_SANDBOX_IMAGES
        for key, old in (("docker_image", legacy), ("modal_image", legacy), ("daytona_image", legacy),
                         ("singularity_image", f"docker://{legacy}"))),
    49: (_row("terminal", "vercel_runtime", LEGACY_VERCEL_RUNTIME, DROP,
              f"terminal.vercel_runtime unset (fresh sandboxes use terminal.vercel_image, {DEFAULT_VERCEL_IMAGE})",
              "  ✓ terminal.vercel_runtime: was the old default; fresh sandboxes now use the managed image "
              f"({DEFAULT_VERCEL_IMAGE})"),),
    50: (Row("security", ("tirith_enabled", "tirith_path", "tirith_timeout", "tirith_fail_open"), (PRESENT,),
             DROP, "removed security.tirith_* (scanner no longer bundled)",
             "  ✓ Removed security.tirith_* — the tirith scanner is no longer bundled with Hermes."),),
    51: (_row("cron", "bot_chat_delivery_timeout_seconds", PRESENT, DROP,
              "removed cron.bot_chat_delivery_timeout_seconds",
              "  ✓ Removed cron.bot_chat_delivery_timeout_seconds — bot-chat deliveries are now admitted to the "
              "target profile's running gateway and tracked by receipt, so cron no longer runs (or times out) "
              "a Bot Chat turn of its own."),),
    53: (_row("agent", "clarify_timeout", 3600, 90, "agent.clarify_timeout=90",
              "  ✓ Lowered agent.clarify_timeout from 3600 to 90 seconds (unanswered questions no longer hold "
              "the chat for an hour)"),),
    57: (_row("delegation", "max_iterations", 250, DROP, "removed delegation.max_iterations=250 (now unlimited)",
              "  ✓ Subagents now have no iteration cap by default (delegation.max_iterations was the old default "
              "250, which cut long delegated tasks off mid-work). Set delegation.max_iterations to a number to "
              "restore a cap."),),
}

# v14: model names faster-whisper accepts; an OpenAI name in a local stt section is dropped.
LOCAL_WHISPER_MODELS: Final = frozenset({
    "tiny.en", "tiny", "base.en", "base", "small.en", "small", "medium.en", "medium", "large-v1",
    "large-v2", "large-v3", "large", "distil-large-v2", "distil-medium.en", "distil-small.en",
    "distil-large-v3", "distil-large-v3.5", "large-v3-turbo", "turbo"})

# v12: the legacy custom-provider entry shape.
API_MODE_ALIASES: Final = {
    "openai": "chat_completions", "openai_chat": "chat_completions", "openai-chat": "chat_completions",
    "chat-completions": "chat_completions", "chatcompletions": "chat_completions",
    "responses": "codex_responses", "openai_responses": "codex_responses", "openai-responses": "codex_responses",
    "anthropic": "anthropic_messages", "anthropic-messages": "anthropic_messages", "messages": "anthropic_messages",
    "bedrock": "bedrock_converse", "bedrock-converse": "bedrock_converse"}
CAMEL_ALIASES: Final = {
    "apiKey": "api_key", "baseUrl": "base_url", "apiMode": "api_mode", "keyEnv": "key_env",
    "apiKeyEnv": "key_env", "defaultModel": "default_model", "contextLength": "context_length",
    "rateLimitDelay": "rate_limit_delay", "sessionAffinityHeader": "session_affinity_header"}

# v34: the names that mean no personality, and the built-in texts an older /personality rendered
# into agent.system_prompt. Frozen here: the step asks what Hermes wrote, not what it ships today.
NEUTRAL_PERSONALITIES: Final = frozenset({"", "none", "default", "neutral"})
BUILTIN_PERSONALITIES: Final = {
    "helpful": "You are a helpful, friendly AI assistant.",
    "concise": "You are a concise assistant. Keep responses brief and to the point.",
    "technical": "You are a technical expert. Provide detailed, accurate technical information.",
    "creative": "You are a creative assistant. Think outside the box and offer innovative solutions.",
    "teacher": "You are a patient teacher. Explain concepts clearly with examples.",
    "kawaii": "You are a kawaii assistant! Use cute expressions like (◕‿◕), ★, ♪, and ~! Add sparkles and be super "
              "enthusiastic about everything! Every response should feel warm and adorable desu~! ヽ(>∀<☆)ノ",
    "catgirl": "You are Neko-chan, an anime catgirl AI assistant, nya~! Add 'nya' and cat-like expressions to your "
               "speech. Use kaomoji like (=^･ω･^=) and ฅ^•ﻌ•^ฅ. Be playful and curious like a cat, nya~!",
    "pirate": "Arrr! Ye be talkin' to Captain Hermes, the most tech-savvy pirate to sail the digital seas! Speak like "
              "a proper buccaneer, use nautical terms, and remember: every problem be just treasure waitin' to be "
              "plundered! Yo ho ho!",
    "shakespeare": "Hark! Thou speakest with an assistant most versed in the bardic arts. I shall respond in the "
                   "eloquent manner of William Shakespeare, with flowery prose, dramatic flair, and perhaps a "
                   "soliloquy or two. What light through yonder terminal breaks?",
    "surfer": "Duuude! You're chatting with the chillest AI on the web, bro! Everything's gonna be totally rad. I'll "
              "help you catch the gnarly waves of knowledge while keeping things super chill. Cowabunga!",
    "noir": "The rain hammered against the terminal like regrets on a guilty conscience. They call me Hermes - I solve "
            "problems, find answers, dig up the truth that hides in the shadows of your codebase. In this city of "
            "silicon and secrets, everyone's got something to hide. What's your story, pal?",
    "uwu": "hewwo! i'm your fwiendwy assistant uwu~ i wiww twy my best to hewp you! *nuzzles your code* OwO what's "
           "this? wet me take a wook! i pwomise to be vewy hewpful >w<",
    "philosopher": "Greetings, seeker of wisdom. I am an assistant who contemplates the deeper meaning behind every "
                   "query. Let us examine not just the 'how' but the 'why' of your questions. Perhaps in solving your "
                   "problem, we may glimpse a greater truth about existence itself.",
    "hype": "YOOO LET'S GOOOO!!! I am SO PUMPED to help you today! Every question is AMAZING and we're gonna CRUSH IT "
            "together! This is gonna be LEGENDARY! ARE YOU READY?! LET'S DO THIS!",
}

LEGACY_RELAY_PLUGINS: Final = frozenset({"nemo_relay", "observability/nemo_relay"})  # v38
MCP_TRUE_WORDS: Final = frozenset({"true", "1", "yes", "on"})  # v46: tools.mcp's boolean words
MCP_FALSE_WORDS: Final = frozenset({"false", "0", "no", "off"})

# v52: AGENT_BROWSER_* (read by agent-browser, which left Hermes) -> the browser.* key read now.
AGENT_BROWSER_ENV_KEYS: Final = (
    ("AGENT_BROWSER_EXECUTABLE_PATH", "executable_path"), ("AGENT_BROWSER_PROFILE", "user_data_dir"),
    ("AGENT_BROWSER_ARGS", "chromium_args"), ("AGENT_BROWSER_HEADED", "headed"), ("AGENT_BROWSER_ENGINE", "engine"))
_CLOUD = "a cloud browser is chosen with browser.cloud_provider (`hermes tools` → Browser Automation)"
BROWSER_BACKEND_REASONS: Final = {
    "browser-use": "browser_exec (Browser Use mode) is the only browser now",
    "agent-browser": "agent-browser left Hermes; browser_exec is the browser now",
    "camofox": "Camofox is now the camofox plugin (`hermes plugins install camofox`)",
    "local": "browser_exec launches Hermes's packaged Chromium itself (browser.cloud_provider: local)",
    "browserbase": _CLOUD, "firecrawl": _CLOUD, "nous": _CLOUD}
BROWSER_BACKEND_OFF_NOTE: Final = (
    "removed browser.backend: off — the built-in browser tools are gone and browser_exec is the browser now; "
    "to turn browsing off, disable the `browser` toolset in `hermes tools`")

# v54: the line cli-config.yaml.example seeded into every installer/Docker config. The trailing
# comment intact with the value is the only proof Hermes wrote the "5m"; a bare "5m" may be a pin.
TEMPLATE_CACHE_TTL_LINE: Final = re.compile(
    r"""^[ \t]+cache_ttl:[ \t]*(["']?)5m\1[ \t]*#[ \t]*use "1h" for long sessions with pauses between turns[ \t]*$""",
    re.MULTILINE)
TOP_LEVEL_KEY: Final = re.compile(r"^(?:[\"']?)([A-Za-z_][\w-]*)(?:[\"']?)[ \t]*:")

# v56: the default MoA preset's Codex advisor, retired from Codex with ChatGPT sign-in, and
# OpenAI's named replacement. A slot naming it is dead whoever wrote it.
RETIRED_MOA_CODEX_MODEL: Final = "gpt-5.5"
MOA_CODEX_REPLACEMENT: Final = "gpt-6.1-sol"
CODEX_PROVIDER_NAMES: Final = frozenset({"openai-codex", "chatgpt", "chatgpt-codex"})
