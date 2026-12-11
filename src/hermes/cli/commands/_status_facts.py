"""The facts `hermes status` prints besides the route, each read without writing, locking or
refreshing anything. Where this build cannot state a fact the way `main` would for some home, the
function raises `NotBuilt` naming what is missing rather than print a line that could be wrong.

`connected_providers` stands in for the model package's read-only `inventory(home, config,
environ)` (plans/model.md), which is not on this branch yet: it is built on the provider table and
`AuthStore.at(home).read()`, and covers the homes whose answer does not depend on provider model
catalogs, borrowed logins or the credential pool. `inventory(...).configured` replaces it.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.core.config.store import Config
    from hermes.core.home import Home

# Logins main borrows from other tools' files and lists as connected providers.
_BORROWED = ((".claude", ".credentials.json"), (".codex", "auth.json"), (".qwen", "oauth_creds.json"),
             (".aws", "credentials"), (".aws", "config"), (".config", "gcloud", "application_default_credentials.json"))
_CLOUD_ENV = ("AWS_ACCESS_KEY_ID", "AWS_PROFILE", "AWS_BEARER_TOKEN_BEDROCK", "GOOGLE_APPLICATION_CREDENTIALS",
              "CODEX_HOME")
# Every messaging platform main's gateway reads (built in and bundled plugins), by config name, and
# the prefixes of the variables that configure them.
_PLATFORMS = frozenset((
    "telegram", "discord", "whatsapp", "whatsapp_cloud", "slack", "signal", "mattermost", "matrix", "email", "sms",
    "api_server", "webhook", "msgraph_webhook", "bluebubbles", "relay", "a2a", "buzz", "google_chat", "irc", "line",
    "ntfy", "photon", "raft", "simplex", "teams"))
_PLATFORM_ENV = ("TELEGRAM_", "DISCORD_", "WHATSAPP_", "SLACK_", "SIGNAL_", "MATTERMOST_", "MATRIX_", "EMAIL_",
                 "SMS_", "TWILIO_", "API_SERVER_", "WEBHOOK_", "MSGRAPH_WEBHOOK_", "BLUEBUBBLES_", "GATEWAY_RELAY_",
                 "A2A_", "BUZZ_", "GOOGLE_CHAT_", "IRC_", "LINE_", "NTFY_", "PHOTON_", "RAFT_", "SIMPLEX_", "TEAMS_",
                 "HERMES_SIMPLEX_")
_UNIT_DIRS = ("~/.config/systemd/user", "/etc/systemd/user", "/etc/systemd/system", "/usr/lib/systemd/user",
              "/usr/lib/systemd/system", "/lib/systemd/system", "~/Library/LaunchAgents", "/Library/LaunchAgents",
              "/Library/LaunchDaemons")
_UNIT_WORDS = ("hermes-serve", "hermes-dashboard", "hermes-backend")


def connected_providers(home: Home, config: Config, environ: Mapping[str, str]) -> list[str]:
    """The providers `/model` would offer (main's picker names), in main's order: those with a
    key set, then a custom endpoint from `model.base_url`."""
    from hermes.model import AuthStore, providers

    refuse_borrowed(environ)
    snapshot = AuthStore.at(home.path).read()
    if snapshot.pools or snapshot.data.get("providers") or snapshot.corrupt:
        raise NotBuilt("hermes status (providers in the credential pool)")
    user = config.user
    if any(user.get(key) for key in ("providers", "custom_providers")) \
            or config.get("model_catalog.excluded_providers"):
        raise NotBuilt("hermes status (providers defined in config.yaml)")
    keyed = [row.display or row.id for row in providers()
             if row.id != "custom" and any(environ.get(key, "").strip() for key in row.keys)]
    if len(keyed) > 1:
        raise NotBuilt("hermes status (the order of several providers: their model catalogs)")
    section = config.get("model")
    if isinstance(section, Mapping) and str(section.get("provider") or "").strip().lower() == "custom" \
            and str(section.get("base_url") or "").strip():
        if (home.path / "provider_models_cache.json").exists():
            raise NotBuilt("hermes status (a custom endpoint with a cached model list)")
        keyed.append("Custom endpoint")
    return keyed


def refuse_borrowed(environ: Mapping[str, str]) -> None:
    """Cloud credentials in the environment, or another tool's login files under the account home:
    main counts what they sign in to, which this build does not read yet."""
    from hermes.core import paths

    account = paths.user_home(environ)
    if any(environ.get(name, "").strip() for name in _CLOUD_ENV) or (
            account and any(Path(account, *parts).exists() for parts in _BORROWED)):
        raise NotBuilt("hermes status (providers signed in through other tools' credential files)")


def gateway(home: Home) -> tuple[bool, str]:
    """Whether this profile's gateway runs, from the record its holder published in `gateway.lock`
    and that process's identity (pid and start time): no lock is taken to ask."""
    if _live(home.path / "gateway.lock"):
        return True, "running"
    if not home.profile.is_default:
        from hermes.core.home import ProfileId

        if _live(home.store.home(ProfileId.DEFAULT).path / "gateway.lock"):
            raise NotBuilt("hermes status (a profile the default profile's gateway may serve)")
    return False, "stopped"


def _live(lock: Path) -> bool:
    from hermes.core import fs, proc

    record = fs.read_state(lock, proc.LeaseRecord.parse)
    if not isinstance(record, proc.LeaseRecord):
        return False
    verdict = proc.verdict(record.owner)
    if verdict is proc.Verdict.UNKNOWN:
        raise NotBuilt("hermes status (a gateway this process cannot identify)")
    return verdict is proc.Verdict.SAME


def platforms(config: Config, environ: Mapping[str, str]) -> list[str]:
    """The platforms the gateway would connect. This build's gateway serves Telegram; a profile that
    configures any other platform main knows is not stated."""
    named = _configured_platforms(config.user, environ)
    if named - {"telegram"}:
        raise NotBuilt("hermes status (platforms this build's gateway does not serve yet)")
    if not named:
        return []
    from hermes.gateway.config import platform_settings
    from hermes.gateway.platforms import BY_NAME

    spec = BY_NAME["telegram"]
    found = platform_settings(config.data, config.user, environ, spec.name, spec.env, spec.env_prefix)
    return [spec.label] if found is not None and (found.token or found.api_key) else []


def _configured_platforms(user: Mapping[str, Any], environ: Mapping[str, str]) -> set[str]:
    named = {name for name in _PLATFORMS if name in user}
    found = user.get("gateway")
    gateway: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
    for block in (user.get("platforms"), gateway.get("platforms")):
        if isinstance(block, Mapping):
            named |= {str(name) for name in block}
    named |= {name for name in _PLATFORMS if name in gateway}
    if gateway.get("relay_url"):
        named.add("relay")
    for key, value in environ.items():
        if value and key.startswith(_PLATFORM_ENV):
            named.add("telegram" if key.startswith("TELEGRAM_") else key)
    return named


def refuse_web_row(home: Home, config: Config, environ: Mapping[str, str]) -> None:
    """main prints a `Web:` row only for a Webapp, a standalone serve/dashboard or
    `dashboard.sessions` set to legacy; this build has none of those, so a home that asks for one
    is not stated."""
    if environ.get("HERMES_HOSTING", "").strip().lower() == "nous-cloud":
        return
    dashboard = config.user.get("dashboard")
    sessions = dashboard.get("sessions") if isinstance(dashboard, Mapping) else None
    asks = "webapp" in config.user or (sessions is not None and sessions != "gateway")
    if not home.profile.is_default:
        from hermes.core.home import ProfileId

        asks = asks or _has_key(home.store.home(ProfileId.DEFAULT).path / "config.yaml", "webapp")
    if asks or _backend_units(environ):
        raise NotBuilt("hermes status (the Web row: Webapp and standalone serve/dashboard)")


def _has_key(config_file: Path, key: str) -> bool:
    try:
        text = config_file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return False
    return any(line.startswith(f"{key}:") for line in text.splitlines())


def _backend_units(environ: Mapping[str, str]) -> bool:
    from hermes.core import paths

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
