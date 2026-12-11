"""The doctor's configuration sections: MCP Server Security, Configuration Files (`.env`, the
credential a turn finds, config.yaml, its version and drift), Retired Model, the xAI retirement,
Session Reset and Dashboard Sign-in. main's words; the tables are main's data.

A config shape whose check needs a part this build does not have (named providers, routed side
tasks, MCP servers, update channel records) raises `NotBuilt` for the whole run.
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any

from hermes.cli.commands._doctor_facts import Facts, credential_route
from hermes.cli.commands._doctor_report import Report
from hermes.cli.context import NotBuilt

# Every name main's `model.provider` check accepts (its provider registry, aliases included), as it
# lists them in the "known:" detail.
KNOWN_PROVIDERS = (
    "actual", "ai-gateway", "alibaba", "alibaba-cloud-cn", "alibaba-cn", "alibaba-coding-cn", "alibaba-coding-plan",
    "alibaba-coding-plan-cn", "alibaba-token-plan", "alibaba-token-plan-cn", "anthropic", "arcee", "auto",
    "azure-foundry", "bedrock", "commandcode", "commandcode-anthropic", "commandcode-chat", "commandcode-claude",
    "custom", "dashscope-cn", "dashscope-coding-cn", "dashscope-token-plan", "dashscope-token-plan-cn",
    "deep-infra", "deepinfra", "deepinfra-ai", "deepseek", "fireworks", "fireworks-ai", "fw", "gmi", "huggingface",
    "kilocode", "kimi-coding", "kimi-coding-cn", "lmstudio", "meta", "meta-ai", "minimax", "minimax-cn",
    "minimax-oauth", "moa", "model-api", "msl", "muse", "muse-spark", "nebius", "nebius-tf", "nebius-token-factory",
    "nebius-tokenfactory", "nous", "novita", "novita-ai", "novitaai", "nvidia", "ollama-cloud", "openai-api",
    "openai-codex", "opencode-go", "opencode-zen", "openrouter", "qwen-oauth", "ramp", "ramp-router", "router",
    "router.com", "solar", "stepfun", "tencent-tokenhub", "tencent-tokenplan", "token-factory", "tokenfactory",
    "upstage", "vertex", "xai", "xai-oauth", "xiaomi", "zai",
)
# Providers whose catalogs use vendor/model slugs (aggregators, and the vendors whose own ids look so).
VENDOR_SLUG = frozenset({"openrouter", "auto", "ai-gateway", "kilocode", "opencode-zen", "huggingface", "lmstudio",
                         "nous", "nvidia", "fireworks", "deepinfra"})
DEPRECATED_KEYS = (
    ("display", "tool_progress_overrides", "display.platforms"),
    ("delegation", "max_async_children", "delegation.max_concurrent_children"),
    ("compression", "summary_model", "auxiliary.compression"),
    ("compression", "summary_provider", "auxiliary.compression"),
    ("compression", "summary_base_url", "auxiliary.compression"),
)
DEPRECATED_ENV = (
    ("HERMES_TOOL_PROGRESS", "display.tool_progress in config.yaml — ignored/unsupported since config floor v12"),
    ("HERMES_TOOL_PROGRESS_MODE", "display.tool_progress in config.yaml"),
    ("TERMINAL_CWD", "terminal.cwd in config.yaml"), ("MESSAGING_CWD", "terminal.cwd in config.yaml"),
    ("QQ_HOME_CHANNEL", "QQBOT_HOME_CHANNEL"), ("QQ_HOME_CHANNEL_NAME", "QQBOT_HOME_CHANNEL_NAME"),
)
RELAY_TOML_ENV = "HERMES_NEMO_RELAY_PLUGINS_TOML"
RELAY_PLUGIN_KEYS = frozenset({"nemo_relay", "observability/nemo_relay"})
RELAY_ENV = frozenset(f"HERMES_NEMO_RELAY_{name}" for name in (
    "ATOF_ENABLED", "ATOF_OUTPUT_DIRECTORY", "ATOF_FILENAME", "ATOF_MODE", "ATIF_ENABLED", "ATIF_OUTPUT_DIRECTORY",
    "ATIF_FILENAME_TEMPLATE", "ATIF_AGENT_NAME", "ATIF_AGENT_VERSION", "ATIF_EXPORT_TIMEOUT_S", "ATIF_MODEL_NAME",
    "ATIF_SUBAGENT_EXPORT_MODE"))
CODEX_DOC = "https://learn.chatgpt.com/docs/models#gpt-55-retirement"
CODEX_SCOPE = "Codex with ChatGPT sign-in; OpenAI API keys are not affected"
CODEX_RETIRED = {  # model -> (retired on, suggested replacement)
    "gpt-5.5": (datetime.date(2026, 10, 14), "gpt-6.1-sol, or gpt-6-luna on Free/Go plans"),
    "gpt-5.3-codex-spark": (datetime.date(2026, 9, 14), ""),
    "gpt-5.4": (datetime.date(2026, 8, 31), "gpt-6-sol"),
    "gpt-5.4-mini": (datetime.date(2026, 8, 31), "gpt-6-luna"),
}
XAI_GUIDE = "https://docs.x.ai/developers/migration/may-15-retirement"
XAI_RETIRED = {  # model -> (replacement, reasoning_effort to keep its behaviour)
    "grok-4-0709": ("grok-4.3", None), "grok-4-fast-reasoning": ("grok-4.3", None),
    "grok-4-fast-non-reasoning": ("grok-4.3", "none"), "grok-4-1-fast-reasoning": ("grok-4.3", None),
    "grok-4-1-fast-non-reasoning": ("grok-4.3", "none"), "grok-code-fast-1": ("grok-4.3", None),
    "grok-3": ("grok-4.3", None), "grok-imagine-image-pro": ("grok-imagine-image-quality", None),
}
RESET_PLUGIN = "hermes-session-reset-policy"
MISPLACED_ROOT = ("base_url", "api_key", "rate_limit_delay", "api_mode")


def refuse_unbuilt(f: Facts) -> None:
    """The config shapes whose rows need parts this build does not have; checked before any output."""
    written = f.written
    if _dicts(f.config.get("mcp_servers")):
        raise NotBuilt("hermes doctor (with mcp_servers: their security check)")
    if written.get("providers") or written.get("custom_providers"):
        raise NotBuilt("hermes doctor (with named providers in config.yaml)")
    if written.get("fallback_model") is not None or written.get("fallback_providers"):
        raise NotBuilt("hermes doctor (with a fallback model: its structure check)")
    aux = written.get("auxiliary")
    if isinstance(aux, dict) and any(isinstance(b, dict) and str(b.get("provider") or "").strip().lower()
                                     not in ("", "auto") for b in aux.values()):
        raise NotBuilt("hermes doctor (with routed auxiliary tasks: their resolution check)")
    update = written.get("update")
    if isinstance(update, dict) and update.get("installs"):
        raise NotBuilt("hermes doctor (with update channel records in config.yaml)")
    if f.managed_dir is not None:
        raise NotBuilt("hermes doctor (with a managed scope: its key counts)")
    oidc = f.section("dashboard", "oauth", "self_hosted")
    if (f.env_value("HERMES_DASHBOARD_OIDC_ISSUER") or str(oidc.get("issuer") or "").strip()) and (
            f.env_value("HERMES_DASHBOARD_OIDC_CLIENT_ID") or str(oidc.get("client_id") or "").strip()):
        raise NotBuilt("hermes doctor (with self-hosted dashboard sign-in configured)")
    if _quoted_container(written, _defaults()):
        raise NotBuilt("hermes doctor (with a quoted list or mapping in config.yaml)")


def _dicts(value: Any) -> list[Any]:
    return [v for v in value.values() if isinstance(v, dict)] if isinstance(value, dict) else []


def _defaults() -> Mapping[str, Any]:
    from hermes.core.config import schema

    return schema.defaults()


def _quoted_container(node: Any, defaults: Any) -> bool:
    """A slot the schema fixes to a list or mapping holding a string that reads as one."""
    if not isinstance(node, Mapping) or not isinstance(defaults, Mapping):
        return False
    for key, default in defaults.items():
        value = node.get(key)
        if isinstance(default, dict | list) and isinstance(value, str) and value.strip()[:1] in ("[", "{"):
            return True
        if isinstance(default, dict) and _quoted_container(value, default):
            return True
    return False


def mcp_security(r: Report, f: Facts) -> None:
    r.section("MCP Server Security")
    r.ok("No suspicious MCP stdio commands")


def configuration(r: Report, f: Facts) -> None:
    r.section("Configuration Files")
    if f.dotenv_exists:
        r.ok(f"{f.shown}/.env file exists")
        if source := credential_source(f):
            r.ok("API key or custom endpoint configured", f"({source})")
        else:
            r.warn(f"No API key found in {f.shown}/.env, config.yaml or the credential pool")
            r.issues.append("Run 'hermes setup' to configure API keys")
    else:
        r.fail(f"{f.shown}/.env file missing")
        r.info("Run 'hermes setup' to create one")
        r.issues.append("Run 'hermes setup' to create .env")
    if f.config_exists:
        r.ok(f"{f.shown}/config.yaml exists")
        _validate_model(r, f)
        _version(r, f)
        _stale_root_keys(r, f)
        _max_iterations_ghost(r, f)
        _deprecations(r, f)
        _structure(r, f)
    else:
        r.warn("config.yaml not found", "(using defaults)")
        _deprecations(r, f)


def credential_source(f: Facts) -> str:
    """Where a turn of the configured provider finds its credential, in main's words; `""` for none.
    A custom endpoint is a working setup without a key (a local server)."""
    from hermes.model.resolve import NO_KEY

    model = f.section("model")
    provider_raw = str(model.get("provider") or "").strip()
    key_env = str(model.get("key_env") or "").strip()
    if str(model.get("api_key") or "").strip() or (key_env and f.env_value(key_env)):
        return "from model in config.yaml"
    base_url = str(model.get("base_url") or "").strip()
    if provider_raw.lower() in ("", "auto", "custom") and base_url:
        if provider_raw.lower() == "custom" or _loopback(base_url):
            return f"custom endpoint {base_url}"
        raise NotBuilt("hermes doctor (a remote model.base_url with no provider named)")
    route = credential_route(f)
    if route is None or route.provider in ("", "custom"):
        return ""
    if route.quirks.auth not in ("api_key", "none") and route.provider in f.auth.data.get("providers", {}):
        raise NotBuilt("hermes doctor (with a stored sign-in: its login state)")
    key = route.api_key.value
    return f"for provider '{route.provider}'" if key and key != NO_KEY else ""


def _loopback(url: str) -> bool:
    from hermes.core.endpoint import Endpoint

    try:
        endpoint = Endpoint.parse(url)
    except ValueError:
        return False
    return (endpoint.is_loopback or endpoint.host == "localhost") and not endpoint.host.endswith("openrouter.ai")


def _validate_model(r: Report, f: Facts) -> None:
    """model.provider against main's provider names, a vendor/ slug on a provider that does not take
    one, and a named API-key provider with no key."""
    try:
        section = f.written.get("model") or {}
        provider_raw = (section.get("provider") or "").strip()
        default_model = (section.get("default") or section.get("model") or "").strip()
        base_url = str(section.get("base_url") or "").strip()
    except AttributeError as error:
        r.warn("Could not validate model/provider config", f"({error})")
        return
    provider = provider_raw.lower()
    runtime = _canonical(provider) if provider not in ("", "auto", "custom") else provider
    if provider and provider != "auto" and runtime not in KNOWN_PROVIDERS and provider not in KNOWN_PROVIDERS:
        known = ", ".join(sorted(KNOWN_PROVIDERS))
        r.fail(f"model.provider '{provider_raw}' is not a recognised provider", f"(known: {known})",
               issue=f"model.provider '{provider_raw}' is unknown. Valid providers: {known}. "
                     "Fix: run 'hermes config set model.provider <valid_provider>'")
    slugs = runtime in VENDOR_SLUG or runtime == "custom" or runtime.startswith("custom:")
    if runtime == "openai-api" and base_url:
        slugs = slugs or not _host_is(base_url, "api.openai.com")
    if default_model and "/" in default_model and runtime and not slugs:
        r.warn(f"model.default '{default_model}' uses a vendor/model slug but provider is '{provider_raw}'",
               "(vendor-prefixed slugs belong to aggregators like openrouter)")
        r.issues.append(f"model.default '{default_model}' is vendor-prefixed but model.provider is '{provider_raw}'. "
                        "Either set model.provider to 'openrouter', or drop the vendor prefix.")
    if runtime and runtime not in ("auto", "custom") and not _has_key(f, runtime):
        r.fail(f"model.provider '{runtime}' is set but no API key is configured",
               f"(add it to {f.shown}/.env or run 'hermes setup')",
               issue=f"No credentials found for provider '{runtime}'. Run 'hermes setup' or set the provider's "
                     f"API key in {f.shown}/.env, or switch providers with 'hermes config set model.provider <name>'")


def _canonical(provider: str) -> str:
    from hermes.core.endpoint import ProviderId

    try:
        return str(ProviderId.parse(provider))
    except ValueError:
        return provider


def _host_is(url: str, host: str) -> bool:
    from hermes.core.endpoint import Endpoint

    try:
        found = Endpoint.parse(url).host
    except ValueError:
        return False
    return found == host or found.endswith("." + host)


def _has_key(f: Facts, provider: str) -> bool:
    """main checks only API-key providers (and OpenRouter): an env key, or a pooled one."""
    from hermes.model import providers

    row = next((p for p in providers() if p.id == provider), None)
    if provider == "openrouter":
        return bool(f.env_value("OPENROUTER_API_KEY") or f.env_value("OPENAI_API_KEY").startswith("sk-or-")
                    or f.auth.rows("openrouter"))
    if row is None or row.auth != "api_key":
        return True
    return any(f.env_value(name) for name in row.keys) or bool(f.auth.rows(provider))


def _version(r: Report, f: Facts) -> None:
    from hermes.core.config import migrations, schema

    stamp = f.written.get("_config_version")
    current = stamp if isinstance(stamp, int) and not isinstance(stamp, bool) else 0
    latest = schema.CONFIG_VERSION
    if current > latest:
        raise NotBuilt("hermes doctor (a config written by a newer version)")
    if current < latest:
        r.warn(f"Config version outdated (v{current} → v{latest})", "(new settings available)")
        r.issues.append("Run 'hermes doctor --fix' or 'hermes setup' to migrate config")
        return
    text = (f.path / "config.yaml").read_text(encoding="utf-8-sig")
    due = migrations.migrate(dict(f.written), migrations.Context(
        defaults=schema.defaults(), home_label=f.shown, config_text=text)).doc != dict(f.written)
    if r.check(not due, f"Config version up to date (v{current})",
               (f"Config v{current} still holds keys a migration step retires", "(a migration step is due)")):
        return
    r.issues.append("Run 'hermes doctor --fix' or 'hermes setup' to migrate config")


def _stale_root_keys(r: Report, f: Facts) -> None:
    stale = [k for k in ("provider", "base_url") if isinstance(f.written.get(k), str)]
    if stale:
        r.warn(f"Stale root-level config keys: {', '.join(stale)}", "(should be under 'model:' section)")
        r.issues.append("Stale root-level provider/base_url in config.yaml — run 'hermes doctor --fix'")


def _max_iterations_ghost(r: Report, f: Facts) -> None:
    agent = f.written.get("agent")
    turns = agent.get("max_turns") if isinstance(agent, dict) else None
    if turns is None:
        turns = f.written.get("max_turns")
    ghost = f.dotenv.get("HERMES_MAX_ITERATIONS")
    if turns is None or ghost is None or str(turns).strip() == str(ghost).strip():
        return
    r.warn(f"HERMES_MAX_ITERATIONS={ghost} in .env shadows agent.max_turns={turns} in config.yaml",
           "(stale ghost from an earlier `hermes setup` run)")
    r.issues.append("Stale HERMES_MAX_ITERATIONS in .env shadows config.yaml — run 'hermes doctor --fix'")


def _deprecations(r: Report, f: Facts) -> None:
    raw, env = f.written, f.dotenv
    old = [(f"{s}.{k}", new) for s, k, new in DEPRECATED_KEYS if isinstance(raw.get(s), dict) and k in raw[s]]
    old += [(name, new) for name, new in DEPRECATED_ENV if str(env.get(name) or "").strip()]
    relay: list[tuple[str, str]] = []
    plugins = raw.get("plugins")
    enabled = plugins.get("enabled") if isinstance(plugins, dict) else None
    if isinstance(enabled, list | tuple):
        relay += [(f"plugins.enabled: {key}", "remove it and configure a standard user or system Relay plugins.toml; "
                   f"use {RELAY_TOML_ENV} for an explicit user-file override")
                  for key in sorted({v for v in enabled if isinstance(v, str) and v in RELAY_PLUGIN_KEYS})]
    if not str(env.get(RELAY_TOML_ENV) or "").strip():
        relay += [(name, f"run `hermes migrate relay` to generate relay-plugins.toml and set {RELAY_TOML_ENV}; "
                         "this legacy variable is now ignored and does not configure an exporter")
                  for name in sorted(n for n in RELAY_ENV if str(env.get(n) or "").strip())]
    if not old and not relay:
        r.ok("No deprecated config keys or env vars")
    for legacy, new in old:
        r.warn(f"Deprecated: {legacy}", f"(use {new} instead)")
        r.info(f"Replace {legacy} → {new} (warn-only; not auto-migrated here)")
    for legacy, step in relay:
        r.warn(f"Breaking Relay migration: {legacy}", f"({step})")
        r.info(f"Migrate {legacy}: {step}")


def _structure(r: Report, f: Facts) -> None:
    """main's structure check over the effective config: voice modes, the timezone name, and a
    provider field left at the root."""
    found: list[tuple[bool, str, str]] = []  # (error, message, hint)
    voice = f.config.get("voice")
    for key, allowed, hint in (
            ("auto_tts_mode", ("all", "voice_only"),
             "Set voice.auto_tts_mode to all (audio with every reply) or voice_only (audio only after voice input)"),
            ("submit_mode", ("direct", "draft"),
             "Set voice.submit_mode to direct (submit immediately) or draft (edit before sending)")):
        if isinstance(voice, dict) and key in voice:
            value = voice[key]
            if (value.strip().lower() if isinstance(value, str) else None) not in allowed:
                found.append((True, f"voice.{key} must be '{allowed[0]}' or '{allowed[1]}', got {value!r}", hint))
    found += _timezone(f.config)
    for key in f.written:
        if isinstance(key, str) and key in MISPLACED_ROOT and key not in _defaults():
            found.append((False, f"Root-level key '{key}' looks misplaced — should it be under 'model:' or inside a "
                                 "'custom_providers' entry?", f"Move '{key}' under the appropriate section"))
    if not found:
        return
    r.section("Config Structure")
    for error, message, hint in found:
        (r.fail if error else r.warn)(message)
        for line in hint.splitlines():
            r.info(line)
        r.issues.append(message)


def _timezone(config: Mapping[str, Any]) -> list[tuple[bool, str, str]]:
    if "timezone" not in config:
        return []
    tz = config.get("timezone")
    hint = ("Use an IANA zone name such as America/New_York or Asia/Tokyo (see `timedatectl list-timezones`). "
            "With an invalid value the agent clock and cron schedules silently fall back to server-local time. "
            "HERMES_TIMEZONE overrides this key when set.")
    if tz is not None and not isinstance(tz, str):
        return [(True, f"timezone must be an IANA zone name string, got {tz!r}", hint)]
    if not (isinstance(tz, str) and tz.strip()):
        return []
    import zoneinfo

    try:
        zoneinfo.ZoneInfo("UTC")
    except Exception:
        return []
    try:
        zoneinfo.ZoneInfo(tz.strip())
    except Exception:
        return [(True, f"timezone {tz.strip()!r} is not a valid IANA zone name", hint)]
    return []


def retired_model(r: Report, f: Facts) -> None:
    r.section("Retired Model")
    model = f.config.get("model")
    hit = None
    if isinstance(model, dict):
        key = "default" if model.get("default") else "model"
        configured = str(model.get(key) or "").strip()
        wire = configured.lower()
        for prefix in ("openai/", "openai:"):
            wire = wire.removeprefix(prefix)
        if _canonical(str(model.get("provider") or "").strip().lower()) == "openai-codex":
            hit = CODEX_RETIRED.get(wire.removesuffix("-900k"))
    if hit is None:
        r.ok("Configured model is not a retired model")
        return
    day, replacement = hit
    suggestion = f" (suggested: {replacement})" if replacement else ""
    notice = (f"Your configured model openai-codex/{configured} was retired on {day:%B} {day.day}, {day.year} "
              f"({CODEX_SCOPE}), so every request fails with HTTP 400. Run `hermes model` to pick another "
              f"model{suggestion}. Details: {CODEX_DOC}")
    r.warn(notice)
    r.manual.append(notice)


def xai_retirement(r: Report, f: Facts) -> None:
    r.section("xAI Model Retirement (May 15, 2026)")
    slots = [("principal.model", f.section("principal").get("model"))]
    slots += [(f"auxiliary.{name}.model", block.get("model")) for name, block in f.section("auxiliary").items()
              if isinstance(block, dict)]
    slots += [("delegation.model", f.section("delegation").get("model")),
              ("tts.xai.model", f.section("tts", "xai").get("model")),
              ("plugins.image_gen.xai.model", f.section("plugins", "image_gen", "xai").get("model"))]
    found = []
    for path, model in slots:
        name = model.strip().lower() if isinstance(model, str) else ""
        for prefix in ("x-ai/", "xai/"):
            name = name.removeprefix(prefix) if name.startswith(prefix) else name
        if name.startswith("grok-") and name in XAI_RETIRED:
            replacement, effort = XAI_RETIRED[name]
            text = f"{path}: {model!r} → use {replacement!r}"
            found.append(text + (f' (set reasoning_effort: "{effort}")' if effort else ""))
    if not found:
        r.ok("No retired xAI models in config")
        return
    for text in found:
        r.warn(text)
    r.info(f"Migration guide: {XAI_GUIDE}")
    r.manual.append(f"Update {len(found)} retired xAI model reference(s) in config.yaml — see {XAI_GUIDE}")


def session_reset(r: Report, f: Facts) -> None:
    r.section("Session Reset (timers removed Sep 7, 2026)")
    found = None
    for path, block in (("session_reset", f.config.get("session_reset")),
                        ("gateway.session_reset", f.section("gateway").get("session_reset"))):
        mode = str(block.get("mode") or "").strip().lower() if isinstance(block, dict) else ""
        if mode in ("idle", "daily", "both"):
            found = (path, mode)
            break
    if found is None:
        r.ok("No idle/daily session_reset policy configured")
        return
    enabled = f.section("plugins").get("enabled")
    if isinstance(enabled, list) and RESET_PLUGIN in enabled:
        raise NotBuilt("hermes doctor (with the session reset plugin enabled)")
    path, mode = found
    move = "" if path == "session_reset" else " (move the block to top-level session_reset first)"
    notice = (f"{path}.mode: {mode} is no longer applied: gateway conversations reset only on /new or /reset. "
              f"To keep idle/daily resets, run `hermes plugins install {RESET_PLUGIN}`{move}.")
    r.warn(notice)
    r.manual.append(notice)


def dashboard_sign_in(r: Report, f: Facts) -> None:
    r.section("Dashboard Sign-in")
    r.ok("Dashboard sign-in admits one account at most", "(or none is configured)")
