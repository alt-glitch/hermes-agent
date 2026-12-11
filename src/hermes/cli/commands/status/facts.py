"""The facts `hermes status` prints besides the route, each read without writing, locking or
refreshing anything. Where this build cannot state a fact the way `main` would for some home, the
function raises `NotBuilt` naming what is missing rather than print a line that could be wrong.

Providers come from the model package's read-only `inventory(home, config, environ)` and
`borrowed(config, environ)`; platforms from the gateway's own `platform_settings`, so the row names
what this build's gateway would start.
"""

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt
from hermes.core import fs, paths, proc
from hermes.core.config import yaml
from hermes.core.config.views import ModelCatalogSection
from hermes.core.home import ProfileId
from hermes.core.scalars import parse_bool
from hermes.gateway.config import platform_settings
from hermes.gateway.platforms import SPECS
from hermes.model import borrowed, inventory, providers

if TYPE_CHECKING:
    from hermes.core.config.store import Config
    from hermes.core.home import Home

# Logins main borrows from other tools' files and lists as connected providers.
_BORROWED = ((".codex", "auth.json"), (".aws", "credentials"), (".aws", "config"),
             (".config", "gcloud", "application_default_credentials.json"))
_CLOUD_ENV = ("AWS_ACCESS_KEY_ID", "AWS_PROFILE", "AWS_BEARER_TOKEN_BEDROCK", "GOOGLE_APPLICATION_CREDENTIALS",
              "CODEX_HOME")
# What `main`'s platforms without a token need before they count as connected (their `is_connected`);
# any other platform needs a token or an API key.
_NEEDS = {"email": ("EMAIL_ADDRESS", "EMAIL_PASSWORD", "EMAIL_IMAP_HOST", "EMAIL_SMTP_HOST")}
_UNIT_DIRS = ("~/.config/systemd/user", "/etc/systemd/user", "/etc/systemd/system", "/usr/lib/systemd/user",
              "/usr/lib/systemd/system", "/lib/systemd/system", "~/Library/LaunchAgents", "/Library/LaunchAgents",
              "/Library/LaunchDaemons")
_UNIT_WORDS = ("hermes-serve", "hermes-dashboard", "hermes-backend")


# main's `provider_label` where it differs from the provider's picker name (the catalog's `display`).
STATUS_LABELS = {"openai-codex": "ChatGPT or Codex Subscription", "qwen-oauth": "Qwen OAuth (Portal)",
                 "kimi-coding": "Kimi / Kimi Coding Plan", "minimax-oauth": "MiniMax (OAuth)",
                 "meta-ai": "Meta Model API", "gemini": "gemini", "custom": "custom", "auto": "Auto"}


def provider_label(provider: str) -> str:
    """main's name for a provider id on the Provider line."""
    if provider in STATUS_LABELS:
        return STATUS_LABELS[provider]
    row = next((row for row in providers() if row.id == provider), None)
    return (row.display or row.id) if row is not None else provider


def connected_providers(home: Home, config: Config, environ: Mapping[str, str], current: str) -> list[str]:
    """The providers `/model` would offer: every provider the model package's read-only inventory
    finds a credential for (keys, pool rows, sign-ins), logins borrowed from other programs, the
    user's `providers:` and `custom_providers` entries, and a bare custom endpoint. *current* (the
    provider id a turn resolves to) leads; the rest keep the catalog's order (`main` sorts by the size
    of each provider's model catalog, which it fetches; see REASONS.md)."""
    refuse_cloud(environ)
    user = config.user
    hidden = {str(p).strip().lower() for p in config.view(ModelCatalogSection).excluded_providers}
    own_raw = user.get("providers")
    own = own_raw if isinstance(own_raw, Mapping) else {}
    hidden |= {str(name).strip().lower() for name, entry in own.items()
               if isinstance(entry, Mapping) and entry.get("enabled") is False}
    found = inventory(home.path, config.data, environ)
    ids = [view.id for view in found.configured]
    ids += [pid for pid in borrowed(config.data, environ) if pid not in ids]
    if current in ids:
        ids.remove(current)
        ids.insert(0, current)
    names = [provider_label(pid) for pid in ids if pid not in hidden]
    for name, entry in own.items():
        if isinstance(entry, Mapping) and entry.get("enabled") is not False and str(name).lower() not in ids:
            names.append(str(entry.get("name") or name).strip())
    for entry in user.get("custom_providers") or ():
        if isinstance(entry, Mapping) and entry.get("name") and (entry.get("base_url") or entry.get("api_url")):
            names.append(str(entry["name"]).strip())
    section = config.get("model")
    if isinstance(section, Mapping) and str(section.get("provider") or "").strip().lower() == "custom" \
            and str(section.get("base_url") or "").strip():
        names.append("Custom endpoint")
    return list(dict.fromkeys(name for name in names if name))


def refuse_cloud(environ: Mapping[str, str]) -> None:
    """Cloud credentials in the environment, or the AWS, gcloud or Codex CLI files under the account
    home: main counts what they sign in to, which the model package does not read yet."""
    account = paths.user_home(environ)
    if any(environ.get(name, "").strip() for name in _CLOUD_ENV) or (
            account and any(Path(account, *parts).exists() for parts in _BORROWED)):
        raise NotBuilt("hermes status (providers signed in through other tools' credential files)")


def gateway(home: Home) -> tuple[bool, str]:
    """Whether this profile's gateway runs, from the record its holder published in `gateway.lock`
    and that process's identity (pid and start time): no lock is taken to ask."""
    if _live(home.path / "gateway.lock"):
        return True, "running"
    if not home.profile.is_default and _live(home.store.home(ProfileId.DEFAULT).path / "gateway.lock"):
        raise NotBuilt("hermes status (a profile the default profile's gateway may serve)")
    return False, "stopped"


def _live(lock: Path) -> bool:
    record = fs.read_state(lock, proc.LeaseRecord.parse)
    if not isinstance(record, proc.LeaseRecord):
        return False
    verdict = proc.verdict(record.owner)
    if verdict is proc.Verdict.UNKNOWN:
        raise NotBuilt("hermes status (a gateway this process cannot identify)")
    return verdict is proc.Verdict.SAME


def platforms(config: Config, environ: Mapping[str, str]) -> list[str]:
    """The platforms this build's gateway would start for the profile, by the gateway's own reading
    of the settings (`platform_settings`), in `main`'s order (by platform id), connected as `main`
    judges it (`gateway/config.py` `_is_platform_connected`): a token or API key; the webhook
    platform once enabled; Graph webhooks with a client state; email with its four settings."""
    labels = []
    for spec in sorted(SPECS, key=lambda spec: spec.name):
        found = platform_settings(config.data, config.user, environ, spec.name, spec.env, spec.env_prefix,
                                  requires=spec.requires)
        if found is not None and _connected(found, spec.name, environ):
            labels.append(spec.label if spec.name in _LABELLED else spec.name)
    served = {spec.name for spec in SPECS}
    others = sorted(name for name in _configured_platforms(config.data, config.user) if name not in served)
    return labels + [f"{name} (not served by this build)" for name in others]


# The platforms `main` ships as bundled platform plugins (`plugins/platforms/`): its registry knows their
# labels; a core one (webhook, api_server, ...) is shown by its id there.
_LABELLED = frozenset({"a2a", "bluebubbles", "buzz", "discord", "email", "google_chat", "irc", "line", "matrix",
                       "mattermost", "ntfy", "photon", "raft", "signal", "simplex", "slack", "sms", "teams",
                       "telegram", "whatsapp", "whatsapp_cloud"})


def _connected(found: Any, name: str, environ: Mapping[str, str]) -> bool:
    if (needs := _NEEDS.get(name)) is not None:
        return all(environ.get(variable, "").strip() for variable in needs)
    if found.token or found.api_key or name == "webhook":
        return True
    if name == "msgraph_webhook":
        return bool(str(found.extra.get("client_state") or "").strip())
    return False


def _configured_platforms(tree: Mapping[str, Any], user: Mapping[str, Any]) -> set[str]:
    """The names under the user's `platforms:` blocks (top level and `gateway.`) not turned off."""
    gateway_raw = user.get("gateway")

    gateway = gateway_raw if isinstance(gateway_raw, Mapping) else {}
    named: set[str] = set()
    for block in (user.get("platforms"), gateway.get("platforms")):
        if isinstance(block, Mapping):
            named |= {str(name) for name in block}
    merged_raw = tree.get("platforms")
    merged = merged_raw if isinstance(merged_raw, Mapping) else {}
    off = {name for name, block in merged.items()
           if isinstance(block, Mapping) and not parse_bool(block.get("enabled"), default=True)}
    return named - off


def web_row(home: Home, config: Config, environ: Mapping[str, str]) -> str | None:
    """main's `Web:` row on who owns this home's sessions, said only where there is something to
    say. A Webapp turned on (`webapp.enabled`, the profile's own or else the root's) is named with
    the fact that this build's gateway does not serve one yet. A standalone serve/dashboard or
    `dashboard.sessions` set to legacy is not stated (this build has neither)."""
    if environ.get("HERMES_HOSTING", "").strip().lower() == "nous-cloud":
        return None
    dashboard = config.user.get("dashboard")
    sessions = dashboard.get("sessions") if isinstance(dashboard, Mapping) else None
    if (sessions is not None and sessions != "gateway") or _backend_units(environ):
        raise NotBuilt("hermes status (the Web row: standalone serve/dashboard)")
    webapp = config.user.get("webapp")
    if not isinstance(webapp, Mapping) and not home.profile.is_default:
        root = _yaml_mapping(home.store.home(ProfileId.DEFAULT).path / "config.yaml")
        webapp = root.get("webapp")
    enabled = webapp.get("enabled") if isinstance(webapp, Mapping) else None
    if not parse_bool(enabled, default=False):
        return None
    return "gateway Webapp on (not served by this build's gateway yet)"


def _yaml_mapping(config_file: Path) -> Mapping[str, Any]:
    try:
        found = yaml.parse(config_file.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError, yaml.NotAMapping):
        return {}
    return found if isinstance(found, Mapping) else {}


def _backend_units(environ: Mapping[str, str]) -> bool:
    account = paths.user_home(environ) or ""
    for folder in _UNIT_DIRS:
        place = account + folder[1:] if folder.startswith("~") else folder
        try:
            names = os.listdir(place)
        except OSError:
            continue
        if any(word in name for name in names for word in _UNIT_WORDS):
            return True
    return False


def jobs(home: Home) -> str:
    """`N active, M total` from `cron/jobs.json`, `0` without one."""
    path = home.path / "cron" / "jobs.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return "0"
    except (OSError, ValueError):
        return "(error reading jobs file)"
    listed = data.get("jobs", []) if isinstance(data, dict) else None
    if not isinstance(listed, list) or not all(isinstance(job, dict) for job in listed):
        return "(error reading jobs file)"
    return f"{sum(1 for job in listed if job.get('enabled', True))} active, {len(listed)} total"


def paused(home: Home) -> str | None:
    """The emergency-stop line while `ESTOP` is in this profile's home or the root's."""
    for folder in dict.fromkeys((home.path, home.root)):
        sentinel = Path(folder) / "ESTOP"
        try:
            if not sentinel.exists():
                continue
        except OSError:
            return "⏸️  PAUSED (global emergency stop; `hermes resume` to lift)"
        try:
            raw = json.loads(sentinel.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            raw = None
        reason = raw.get("reason") if isinstance(raw, dict) else None
        return f"⏸️  PAUSED (global emergency stop{f' — reason: {reason}' if reason else ''}; `hermes resume` to lift)"
    return None


def refuse_run_elsewhere(home: Home) -> None:
    """main notes under the header why a profile a plugin runs elsewhere shows no keys; this build
    has no such plugins."""
    try:
        marked = os.listdir(Path(home.root) / "profiles_run_elsewhere")
    except FileNotFoundError:
        return
    except OSError:
        marked = ["?"]
    if marked:
        raise NotBuilt("hermes status (a profile a plugin runs elsewhere)")
