"""The doctor's configuration sections: MCP Server Security, Configuration Files (`.env`, the
credential a turn finds, config.yaml, its routed side tasks, version and drift, the install-wide
update channel records), Retired Model, the xAI retirement, Session Reset and Dashboard Sign-in.
main's words; the tables are main's data.

Where main's row rests on something this build does not serve (a provider main loaded from a
plugin) the row states that fact instead of main's
claim; contracts/intended/REASONS.md lists each such row.
"""

import datetime
import os
import zoneinfo
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes.cli.commands.config.check import toolset_warnings
from hermes.cli.commands.config.read import install_root
from hermes.cli.commands.doctor.facts import Facts, credential_route, unserved
from hermes.cli.commands.doctor.report import Report
from hermes.cli.context import NotBuilt
from hermes.core.config import migrations, schema, upgrade
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.yaml import Document
from hermes.core.endpoint import Endpoint, ProviderId
from hermes.core.fs import write_secret
from hermes.model import CredentialState, RouteError, RouteRequest, auxiliary_request, providers, resolve
from hermes.model.custom_endpoints import aliases, find, slug
from hermes.model.routing import NO_KEY
from hermes.plugins import Plugins, State
from hermes.services import config_upgrade
from hermes.services.install import install_id
from hermes.services.setup.files import seed_config
from hermes.tools.mcp.config import SAFE_MODE_VAR, Context, parse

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
# main's camelCase spellings in a legacy `custom_providers` entry, read as their snake_case keys.
CAMEL = {"apiKey": "api_key", "baseUrl": "base_url", "apiMode": "api_mode", "keyEnv": "key_env",
         "apiKeyEnv": "key_env"}
FALSE_WORDS = frozenset({"false", "0", "no", "off"})
CP_HINT = "Change to:\n  custom_providers:\n    - name: my-provider\n      base_url: https://...\n      api_key: ..."
CP_FIELDS = (("name", "Add a name, e.g.: name: my-provider"),
             ("base_url", "Add the API endpoint URL, e.g.: base_url: https://api.example.com/v1"))
FB_FIELDS = (("provider", "Add: provider: openrouter (or another provider)"), ("model", "Add: model: <model-name>"))
FB_SINGLE_FIELDS = (("provider", "Add: provider: openrouter (or another provider)"),
                    ("model", "Add: model: anthropic/claude-sonnet-4 (or another model)"))


def refuse_unbuilt(f: Facts) -> None:
    """The config shapes whose rows need parts this build does not have; checked before any output."""
    written = f.written
    if f.managed_dir is not None:
        raise NotBuilt("hermes doctor (with a managed scope: its key counts)")
    oidc = f.section("dashboard", "oauth", "self_hosted")
    if (f.env_value("HERMES_DASHBOARD_OIDC_ISSUER") or str(oidc.get("issuer") or "").strip()) and (
            f.env_value("HERMES_DASHBOARD_OIDC_CLIENT_ID") or str(oidc.get("client_id") or "").strip()):
        raise NotBuilt("hermes doctor (with self-hosted dashboard sign-in configured)")
    if _quoted_container(written, schema.defaults()):
        raise NotBuilt("hermes doctor (with a quoted list or mapping in config.yaml)")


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
    """Every `mcp_servers` entry through the screen it passes before it may start (hermes.tools.mcp),
    so a hand-edited or planted entry is named here, not only skipped at spawn time."""
    r.section("MCP Server Security")
    flagged = _suspicious_servers(f)
    for name, why in flagged:
        r.warn(f"MCP server '{name}' has suspicious stdio command", why)
        r.manual.append(f"Review/remove mcp_servers.{name} in config.yaml; rotate any credentials that may have been "
                        "exposed.")
    if not flagged:
        r.ok("No suspicious MCP stdio commands")


def _suspicious_servers(f: Facts) -> list[tuple[str, str]]:
    if not isinstance(f.config.get("mcp_servers"), Mapping):
        return []
    # Safe mode keeps every server from starting; the screen still answers for the entries as written.
    environ = {k: v for k, v in f.env.items() if k != SAFE_MODE_VAR}
    settings = parse(f.config, Context(environ, os.getcwd(), str(f.account), str(f.path)))
    return sorted(settings.rejected.items())


def configuration(r: Report, f: Facts) -> None:
    r.section("Configuration Files")
    if f.dotenv_exists:
        r.ok(f"{f.shown}/.env file exists")
        if provider := unserved(f):
            # main found this provider's credential through its plugin; no turn of this build reaches it.
            r.warn("API key or custom endpoint not checked", f"(provider '{provider}' is not served by this build)")
        elif source := credential_source(f):
            r.ok("API key or custom endpoint configured", f"({source})")
        else:
            r.warn(f"No API key found in {f.shown}/.env, config.yaml or the credential pool")
            r.issues.append("Run 'hermes setup' to configure API keys")
    else:
        r.fail(f"{f.shown}/.env file missing")
        if f.fix:
            write_secret(f.path / ".env", "")   # it will hold keys: owner-only from the start
            r.repaired(f"Created empty {f.shown}/.env")
            r.info("Run 'hermes setup' to configure API keys")
        else:
            r.info("Run 'hermes setup' to create one")
            r.issues.append("Run 'hermes setup' to create .env")
    if f.config_exists:
        r.ok(f"{f.shown}/config.yaml exists")
        _validate_model(r, f)
        _auxiliary_routes(r, f)
        _drift(r, f)
    elif f.fixes_config:
        copied = seed_config(f.path / "config.yaml", install_root() / "cli-config.yaml.example")
        r.repaired(f"Created {f.shown}/config.yaml from {'cli-config.yaml.example' if copied else 'defaults'}")
        _drift(r, f.reread())
    else:
        r.warn("config.yaml not found", "(using defaults)")
        _deprecations(r, f)
    _channel_records(r, f)


def _drift(r: Report, f: Facts) -> None:
    """main's drift steps over an existing config.yaml, in its order. Each step reads the files as the step before
    left them: after a `--fix` repair (a migration that already moved the root keys, say) the home is read again."""
    for step in (_version, _stale_root_keys, _max_iterations_ghost, _deprecations, _structure,
                 _legacy_custom_providers):
        repairs = r.fixed
        step(r, f)
        if r.fixed != repairs:
            f = f.reread()


def credential_source(f: Facts) -> str:
    """Where a turn of the configured provider finds its credential, in main's words; `""` for none.
    A custom endpoint is a working setup without a key (a local server)."""

    model = f.section("model")
    provider_raw = str(model.get("provider") or "").strip()
    key_env = str(model.get("key_env") or "").strip()
    if str(model.get("api_key") or "").strip() or (key_env and f.env_value(key_env)):
        return "from model in config.yaml"
    base_url = str(model.get("base_url") or "").strip()
    remote = False
    if provider_raw.lower() in ("", "auto", "custom") and base_url:
        if provider_raw.lower() == "custom" or _loopback(base_url):
            return f"custom endpoint {base_url}"
        # A remote base URL under `auto` is no custom endpoint (main #14676, #119105): the provider `auto`
        # picks from the keys, pool and logins answers, or nothing does.
        remote = True
    elif _local_alias(f, provider_raw):
        # A local-server alias (ollama, vllm, llamacpp, local) runs keyless on whatever URL it names (main #14676);
        # with no URL there is no endpoint to run on.
        return f"custom endpoint {base_url}" if base_url else ""
    route = credential_route(f, without_base_url=remote)
    if route is None or not route.provider:
        return ""
    key = route.api_key.reveal()
    if route.provider == "custom":
        if key and key != NO_KEY:
            return f"from provider '{provider_raw}' in config.yaml"
        return f"custom endpoint '{provider_raw}', no key"
    if (key and key != NO_KEY) or (route.quirks.auth not in ("api_key", "none") and _signed_in(f, route.provider)):
        return f"for provider '{route.provider}'"
    return ""


def _local_alias(f: Facts, provider_raw: str) -> bool:
    """A provider name that only means "a custom endpoint" (ollama, vllm, llamacpp, local) and names no
    `providers:` entry: main's catalog has no row for it."""
    provider = provider_raw.strip().lower()
    if provider in ("", "auto", "custom") or _canonical(provider) != "custom":
        return False
    return find(f.config, provider_raw, frozenset(p.id for p in providers())) is None


def _signed_in(f: Facts, provider: str) -> bool:
    """A login a turn can use: as stored, due for the refresh the next turn makes, or benched for a
    while (still signed in). A spent or revoked one is not (main asks the same of its login status)."""

    view = f.inventory.get(provider)
    return view is not None and view.state in (CredentialState.READY, CredentialState.REFRESH_DUE,
                                               CredentialState.COOLING)


def _loopback(url: str) -> bool:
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
    user = _user_provider_names(f.written)
    # A local-server alias resolves to `custom` at run time but has no catalog row: main calls it unrecognised.
    accepted = {provider} if _local_alias(f, provider_raw) else {runtime, provider}
    if provider and provider != "auto" and not accepted & {*KNOWN_PROVIDERS, *user}:
        known = ", ".join(sorted({*KNOWN_PROVIDERS, *user}))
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
    if _named_endpoint(r, f, provider_raw):
        return
    if runtime and runtime not in ("auto", "custom") and not _has_key(f, runtime):
        r.fail(f"model.provider '{runtime}' is set but no API key is configured",
               f"(add it to {f.shown}/.env or run 'hermes setup')",
               issue=f"No credentials found for provider '{runtime}'. Run 'hermes setup' or set the provider's "
                     f"API key in {f.shown}/.env, or switch providers with 'hermes config set model.provider <name>'")


def _canonical(provider: str) -> str:
    try:
        return str(ProviderId.parse(provider))
    except ValueError:
        return provider


def _host_is(url: str, host: str) -> bool:
    try:
        found = Endpoint.parse(url).host
    except ValueError:
        return False
    return found == host or found.endswith("." + host)


def _has_key(f: Facts, provider: str) -> bool:
    """main checks only API-key providers (and OpenRouter): an env key, or a pooled one."""

    row = next((p for p in providers() if p.id == provider), None)
    if provider == "openrouter":
        return bool(f.env_value("OPENROUTER_API_KEY") or f.env_value("OPENAI_API_KEY").startswith("sk-or-")
                    or f.auth.rows("openrouter"))
    if row is None or row.auth != "api_key":
        return True
    return any(f.env_value(name) for name in row.keys) or bool(f.auth.rows(provider))


# --- named providers: `providers:` (keyed) and the legacy `custom_providers:` list ----------------

def _enabled(entry: Any) -> bool:
    """`providers.<name>.enabled`: on unless explicitly off (a quoted "false" counts as off)."""
    flag = entry.get("enabled", True) if isinstance(entry, Mapping) else True
    return flag.strip().lower() not in FALSE_WORDS if isinstance(flag, str) else bool(flag)


def _url(entry: Mapping[str, Any]) -> str:
    return str(entry.get("api") or entry.get("url") or entry.get("base_url") or entry.get("baseUrl") or "").strip()


def _endpoints(written: Mapping[str, Any]) -> list[tuple[str, str, Mapping[str, Any]]]:
    """`(name, key, entry)` for each configured endpoint main lists: the legacy list's entries, then
    the enabled `providers:` entries that declare a URL."""
    found: list[tuple[str, str, Mapping[str, Any]]] = []
    listed, keyed = written.get("custom_providers"), written.get("providers")
    for entry in listed if isinstance(listed, list) else ():
        if isinstance(entry, Mapping) and _url(entry) and str(entry.get("name") or "").strip():
            found.append((str(entry["name"]).strip(), str(entry.get("provider_key") or "").strip(),
                          {**entry, **{snake: entry[camel] for camel, snake in CAMEL.items()
                                       if camel in entry and snake not in entry}}))
    for key, entry in keyed.items() if isinstance(keyed, Mapping) else ():
        if isinstance(entry, Mapping) and _enabled(entry) and _url(entry):
            found.append((str(entry.get("name") or key).strip(), str(key).strip(), entry))
    return found


def _user_provider_names(written: Mapping[str, Any]) -> set[str]:
    """The names main's `model.provider` check accepts besides its own providers: each enabled
    `providers:` key, and every alias of each configured endpoint."""

    keyed = written.get("providers")
    names = {str(k).strip().lower() for k, v in keyed.items() if str(k).strip() and _enabled(v)} \
        if isinstance(keyed, Mapping) else set()
    for name, key, _entry in _endpoints(written):
        names |= aliases(name, key)
    return names


def _named_endpoint(r: Report, f: Facts, provider_raw: str) -> bool:
    """Validate the selected entry's key. A built-in account's credential cannot validate a relay."""

    builtins = frozenset(p.id for p in providers())
    entry = find(f.config, provider_raw, builtins)
    if entry is None:
        return False
    route = credential_route(f)
    if route is None or route.provider != "custom":
        return False
    if entry.key_env and route.api_key.reveal() in ("", NO_KEY):
        r.fail(f"model.provider '{provider_raw}' reads its API key from {entry.key_env}, which is not set",
               f"(set {entry.key_env} in {f.shown}/.env)",
               issue=f"Set {entry.key_env} in {f.shown}/.env or add api_key to the provider entry.")
    wanted = slug(provider_raw)
    keyed = f.written.get("providers")
    if wanted not in builtins or not isinstance(keyed, Mapping):
        return True
    owner = next((key for key in keyed if slug(str(key)) == wanted), None)
    if owner is None:
        return True
    # The resolved endpoint excludes credentials in the authority. Omit the query as well.
    url = route.endpoint.url.partition("?")[0]
    r.warn(f"model.provider '{provider_raw}' runs on your providers.{owner} endpoint, not the built-in",
           f"({url})")
    r.issues.append(f"model.provider '{provider_raw}' names a built-in, but providers.{owner} declares its own "
                    f"base_url, so requests go to {url} (with that entry's credential when it declares one). "
                    f"Run 'hermes config set model.provider custom:{wanted}' to say so explicitly, or remove "
                    f"providers.{owner}.base_url to use the built-in provider.")
    return True


def _legacy_custom_providers(r: Report, f: Facts) -> None:
    """Legacy list entries with no `providers:` twin: main's v12 migration moved the list once; an
    entry written after it lives on in the retired list only."""
    legacy, keyed = f.written.get("custom_providers"), f.written.get("providers")
    if not isinstance(legacy, list):
        return

    def endpoint(entry: Mapping[str, Any]) -> str:
        return str(entry.get("api") or entry.get("base_url") or entry.get("url") or "").strip().rstrip("/").lower()

    twins = {endpoint(e) for e in keyed.values() if isinstance(e, Mapping)} if isinstance(keyed, Mapping) else set()
    for entry in legacy:
        if not isinstance(entry, Mapping) or not (url := endpoint(entry)) or url in twins:
            continue
        label = str(entry.get("name") or "").strip() or url
        r.warn(f"Legacy custom_providers entry '{label}' has no providers: twin",
               "(still read from the retired list store; every other surface edits providers:)")
        r.manual.append(f"Move custom_providers entry '{label}' into config.yaml providers: as `providers.<key>.api: "
                        f"{url}` and delete it from the list — the v12 list migration ran once and does not re-fire")


# --- routed side tasks ------------------------------------------------------------------------------

def _auxiliary_routes(r: Report, f: Facts) -> None:
    """Each `auxiliary.<task>` block that names a provider, resolved as the task resolves it. Offline
    by design: the stored credential is read, never exchanged, so the row says what the next call
    would be sent with; whether the endpoint answers is API Connectivity's row."""

    aux = f.written.get("auxiliary")
    routed = sorted((str(task), block) for task, block in (aux.items() if isinstance(aux, Mapping) else ())
                    if isinstance(block, Mapping) and str(block.get("provider") or "").strip().lower()
                    not in ("", "auto"))
    if not routed:
        return
    main = RouteRequest.from_section(f.config.get("model"), dict(f.section("agent")), config=f.config)
    resolved: list[str] = []
    for task, block in routed:
        provider = str(block.get("provider") or "").strip()
        try:
            route = resolve(auxiliary_request(f.config, task, main), f.env, auth=f.auth)
        except (RouteError, ValueError) as error:
            reason = (str(error).splitlines() or [type(error).__name__])[0]
            r.fail(f"auxiliary.{task}.provider '{provider}' does not resolve", f"({reason})",
                   issue=f"auxiliary.{task}.provider '{provider}' cannot be resolved ({reason}). "
                         f"Fix the provider name/credentials in auxiliary.{task}.")
            continue
        if not route.api_key.reveal() and route.credential is None:
            r.warn(f"auxiliary.{task}.provider '{provider}' resolved without credentials",
                   f"({route.provider} @ {route.endpoint.url})")
            continue
        resolved.append(f"{task}→{route.provider or 'custom'}@{route.endpoint.host or '?'}")
    if resolved:
        r.ok("auxiliary task routing resolves: " + ", ".join(resolved))


def _version(r: Report, f: Facts) -> None:
    stamp = f.written.get("_config_version")
    current = stamp if isinstance(stamp, int) and not isinstance(stamp, bool) else 0
    latest = schema.CONFIG_VERSION
    if current > latest:
        r.warn(f"Config version v{current} is newer than this build (v{latest})", "(read as is)")
        r.manual.append(f"config.yaml is at version {current}, written by a newer Hermes (this build knows up to "
                        f"{latest}). No migration runs on it, so this build does not rewrite settings the newer one "
                        "wrote. Update Hermes to migrate it.")
        return
    if current < latest:
        # Every start upgrades the file before the doctor looks, so this row is a start whose upgrade did not
        # run or stopped (the upgrade said why on stderr).
        r.warn(f"Config version outdated (v{current} → v{latest})", "(new settings available)")
    else:
        text = (f.path / "config.yaml").read_text(encoding="utf-8-sig")
        due = migrations.migrate(dict(f.written), migrations.Context(
            defaults=schema.defaults(), home_label=f.shown, config_text=text)).doc != dict(f.written)
        if r.check(not due, f"Config version up to date (v{current})",
                   (f"Config v{current} still holds keys a migration step retires", "(a migration step is due)")):
            return
    if not f.fixes_config:
        r.issues.append("Run 'hermes doctor --fix' or 'hermes setup' to migrate config")
        return
    try:
        done = upgrade.upgrade(f.path, lambda raw, text: config_upgrade.context(f.home, f.environ, raw, text),
                               environ=f.environ, explicit=True)
    except (OSError, Unreadable, ValueError) as error:   # the file stays as it was
        r.warn(f"Auto-migration failed: {error}")
        r.issues.append("Run 'hermes setup' to migrate config")
        return
    # What main's migration prints as it runs (not quiet), inside this section.
    for line in done.notices if done else ():
        r.raw(line)
    if f.context is not None:
        for warning in toolset_warnings(f.context, ConfigStore(f.path).user()):
            r.raw(f"  ⚠ {warning}")
    if done and done.from_version != done.to_version:
        r.raw(f"Config version: {done.from_version or 0} → {done.to_version}")
    r.repaired("Config migrated to latest version")


def _stale_root_keys(r: Report, f: Facts) -> None:
    """Root-level `provider`/`base_url` belong under `model:`; `--fix` moves them there (a `model:` that is a bare
    model name becomes `{default: name}`; a value `model:` already has wins)."""
    stale = [k for k in ("provider", "base_url") if isinstance(f.written.get(k), str)]
    if not stale:
        return
    r.warn(f"Stale root-level config keys: {', '.join(stale)}", "(should be under 'model:' section)")
    if not f.fixes_config:
        r.issues.append("Stale root-level provider/base_url in config.yaml — run 'hermes doctor --fix'")
        return

    def move(doc: Document) -> None:
        model = doc.get(("model",))
        if not isinstance(model, dict):
            model = {"default": model.strip()} if isinstance(model, str) and model.strip() else {}
        else:
            model = dict(model)
        for key in stale:
            value = doc.get((key,))
            doc.delete((key,))
            if not model.get(key):
                model[key] = value
        doc.set(("model",), model)

    ConfigStore(f.path).update(move)
    r.repaired("Migrated stale root-level keys into model section")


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
    if not f.fix:
        r.issues.append("Stale HERMES_MAX_ITERATIONS in .env shadows config.yaml — run 'hermes doctor --fix'")
    elif ConfigStore(f.path).update_env(lambda env: env.delete("HERMES_MAX_ITERATIONS")):
        r.repaired("Removed stale HERMES_MAX_ITERATIONS from .env (config.yaml agent.max_turns="
                   f"{turns} is now authoritative)")
    else:
        r.warn("Could not remove HERMES_MAX_ITERATIONS from .env")
        r.manual.append(f"Manually delete the HERMES_MAX_ITERATIONS line from {f.shown}/.env — config.yaml "
                        "agent.max_turns is authoritative.")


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
    found += _entry_lists(f.config)
    for key in f.written:
        if isinstance(key, str) and key in MISPLACED_ROOT and key not in schema.defaults():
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


def _entry_lists(config: Mapping[str, Any]) -> list[tuple[bool, str, str]]:
    """`custom_providers` must be a list of entries and `fallback_model` an entry or a list of them:
    any other shape is dropped by the runtime with nothing naming the cause."""
    found: list[tuple[bool, str, str]] = []
    cp, fb = config.get("custom_providers"), config.get("fallback_model")
    if isinstance(cp, dict):
        found.append((True, "custom_providers is a dict — it must be a YAML list (items prefixed with '-')", CP_HINT))
        if odd := sorted(set(cp) & set(MISPLACED_ROOT)):
            found.append((False, f"Root-level keys {odd} look like custom_providers entry fields",
                          "These should be indented under a '- name: ...' list entry, not at root level"))
    elif isinstance(cp, list):
        found += _list_entries(cp, "custom_providers", CP_FIELDS, False,
                               "custom_providers[{i}] is not a dict (got {t})",
                               "Each entry should have at minimum: name, base_url")
    elif cp is not None:
        found.append((True, f"custom_providers is a {type(cp).__name__} — it must be a YAML list (items prefixed with "
                            "'-'); legacy custom_providers entries are ignored until it is", CP_HINT))
    if isinstance(fb, list):
        found += _list_entries(fb, "fallback_model", FB_FIELDS, True, "fallback_model[{i}] should be a dict, got {t}",
                               "Each entry needs provider + model")
    elif isinstance(fb, dict):
        found += _missing_fields(fb, "fallback_model", FB_SINGLE_FIELDS, " — fallback will be disabled") if fb else []
    elif fb is not None:
        found.append((True, f"fallback_model should be a dict with 'provider' and 'model', got {type(fb).__name__}",
                      "Change to:\n  fallback_model:\n    provider: openrouter\n    model: anthropic/claude-sonnet-4"))
    if isinstance(cp, dict) and "fallback_model" not in config and "fallback_model" in cp:
        found.append((True, "fallback_model appears inside custom_providers instead of at root level",
                      "Move fallback_model to the top level of config.yaml (no indentation)"))
    if cp and not config.get("model"):
        found.append((False,
                      "custom_providers defined but no 'model' section — Hermes won't know which provider to use",
                      "Add a model section:\n  model:\n    provider: custom\n    default: your-model-name\n"
                      "    base_url: https://..."))
    return found


def _list_entries(entries: list[Any], label: str, fields: tuple[tuple[str, str], ...], error: bool, odd: str,
                  hint: str) -> list[tuple[bool, str, str]]:
    found: list[tuple[bool, str, str]] = []
    for i, entry in enumerate(entries):
        if isinstance(entry, dict):
            found += _missing_fields(entry, f"{label}[{i}]", fields)
        else:
            found.append((error, odd.format(i=i, t=type(entry).__name__), hint))
    return found


def _missing_fields(entry: Mapping[str, Any], label: str, fields: tuple[tuple[str, str], ...],
                    suffix: str = "") -> list[tuple[bool, str, str]]:
    return [(False, f"{label} is missing '{name}' field{suffix}", hint) for name, hint in fields if not entry.get(name)]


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
    try:
        zoneinfo.ZoneInfo("UTC")
    except (OSError, ValueError, zoneinfo.ZoneInfoNotFoundError):
        return []
    try:
        zoneinfo.ZoneInfo(tz.strip())
    except (OSError, ValueError, zoneinfo.ZoneInfoNotFoundError):
        return [(True, f"timezone {tz.strip()!r} is not a valid IANA zone name", hint)]
    return []


def _channel_records(r: Report, f: Facts) -> None:
    """`update.installs.<id>` records in the root's config.yaml that name no live install, and
    records a named profile carries that nothing reads (channels are install-wide). Reported, never
    removed: a record can hold the only copy of a chosen channel."""
    root_config = f.home.root / "config.yaml"
    try:
        records = _records(ConfigStore(f.home.root).user())
    except Unreadable as error:
        r.warn("Channel-record hygiene unreadable", f"({error})")
        records = {}
    for sha16, record in records.items():
        recorded = record.get("path") or "<no path>"
        match _staleness(f.home.root, sha16, record):
            case "missing":
                r.warn(f"Stale channel record: {sha16}",
                       f"(nothing at {recorded} — safe to remove update.installs.{sha16})")
            case "replaced":
                r.warn(f"Stale channel record: {sha16}",
                       f"(the install at {recorded} is a different install now — stale channel entry)")
            case "unclaimed":
                r.warn(f"Stale channel record: {sha16}",
                       f"(no live install claims {sha16} — removing update.installs.{sha16} also drops its recorded "
                       "channel; the install then follows the default channel)")
    _ignored_profile_records(r, f, root_config)


def _records(config: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    update = config.get("update")
    installs = update.get("installs") if isinstance(update, Mapping) else None
    return {str(k): v for k, v in installs.items() if isinstance(v, Mapping)} if isinstance(installs, Mapping) else {}


def _staleness(root: Any, sha16: str, record: Mapping[str, Any]) -> str:
    """`missing` (nothing at the recorded path), `replaced` (another install lives there now),
    `unclaimed` (no install state under `<root>/installs/<id>`), else `""`."""
    path = record.get("path")
    if isinstance(path, str) and path:
        if not Path(path).exists():
            return "missing"
        if install_id(path) != sha16:
            return "replaced"
    state = Path(root) / "installs" / sha16
    # main's installs record `facts.json`; this build's pm records `state.json` in the same folder.
    return "" if (state / "facts.json").is_file() or (state / "state.json").is_file() else "unclaimed"


def _ignored_profile_records(r: Report, f: Facts, root_config: Any) -> None:
    profile_config = f.path / "config.yaml"
    try:
        if profile_config.resolve() == root_config.resolve():
            return  # the root itself, or a profile config linked to it: its records are the root's
    except (OSError, RuntimeError):
        return
    here = install_id(str(install_root()))
    for sha16, record in _records(f.written).items():
        channel = record.get("channel")
        named = isinstance(channel, str) and channel.strip()
        if sha16 != here:  # --set-channel sets the checkout it runs from: a bare command would retarget this one
            reapply = f"It names the checkout at {record.get('path') or '<no path>'}" + (
                f" on channel {channel}; set it there with that checkout's own `hermes update --set-channel` "
                "if intended, and " if named else "; ")
        elif named:
            reapply = f"Run `hermes update --set-channel {channel}` to apply it at the root if intended, and "
        else:
            reapply = ""
        r.warn(f"Ignored profile channel record: {sha16}",
               f"(update.installs.{sha16} in {profile_config} is ignored; update channels are install-wide in "
               f"{root_config}. {reapply}Remove `update.installs` (or `update:`) from {profile_config} to clear "
               "this warning.)")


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
    if _reset_plugin_on(f):
        raise NotBuilt("hermes doctor (with the session reset plugin installed and enabled)")
    path, mode = found
    move = "" if path == "session_reset" else " (move the block to top-level session_reset first)"
    notice = (f"{path}.mode: {mode} is no longer applied: gateway conversations reset only on /new or /reset. "
              f"To keep idle/daily resets, run `hermes plugins install {RESET_PLUGIN}`{move}.")
    r.warn(notice)
    r.manual.append(notice)


def _reset_plugin_on(f: Facts) -> bool:
    """`main`'s `reset_plugin_enabled`: the restoring plugin is installed and on, not merely named in
    `plugins.enabled` (a name with nothing installed leaves the policy unapplied, and doctor says so)."""
    enabled = f.section("plugins").get("enabled")
    if not (isinstance(enabled, list) and RESET_PLUGIN in enabled):
        return False
    plugins = Plugins.open(f.home, f.env)
    try:
        entry = plugins.entry(RESET_PLUGIN)
    finally:
        plugins.close()
    return entry is not None and entry.state is State.ENABLED


def dashboard_sign_in(r: Report, f: Facts) -> None:
    r.section("Dashboard Sign-in")
    r.ok("Dashboard sign-in admits one account at most", "(or none is configured)")
