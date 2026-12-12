"""First-run CLI welcome trial. Looking at the chooser never contacts the account service."""

import sys
import time
from collections.abc import Mapping
from pathlib import Path

from hermes.core import fs, platform, units
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.home import Home, account_home
from hermes.model.credentials import AuthStore
from hermes.model.credentials.login import free_tier, nous, transport
from hermes.model.credentials.oauth import Places
from hermes.services.setup import first_run, install
from hermes.store import StoreError

UNAVAILABLE = "The free tier is not available on this machine."


def _interactive(environ: Mapping[str, str]) -> bool:
    disabled = environ.get("HERMES_NONINTERACTIVE", "").strip().lower() in {"1", "yes", "on", "true"}
    return bool(not disabled and not environ.get("CI") and sys.stdin and sys.stdin.isatty()
                and not platform.is_container())


def eligible(path: Path, environ: Mapping[str, str]) -> bool:
    """An interactive first install with neither a provider nor an existing account."""
    try:
        home = Home.at(path)
        if not _interactive(environ) or not home.profile.is_default:
            return False
        shared = nous.shared_path(Places(path, account_home(environ), environ))
        if install.used(home.root, shared, environ):
            return False
        if not free_tier.guest_allowed(ConfigStore(path).user()) or first_run.provider_configured(home, environ):
            return False
        auth = AuthStore.at(path).read()
        return not auth.corrupt and auth.provider_state("nous") is None and not shared.exists()
    except (OSError, Unreadable, StoreError, ValueError):
        return False


def claim(path: Path, environ: Mapping[str, str]) -> str | None:
    """Return a public reason for refusal, or None on success. Only the chosen row reaches here."""
    if not eligible(path, environ):
        return UNAVAILABLE
    marker = install.markers(environ)[0]
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        with fs.FileLock.beside(marker, timeout=30):
            path.mkdir(parents=True, exist_ok=True)
            store = AuthStore.at(path)
            with store.lock():
                if not eligible(path, environ):
                    return UNAVAILABLE
                places = Places(path, account_home(environ), environ)
                client = free_tier.Client.installed("cli")
                state = free_tier.claim(store, places, transport(), client, now=units.epoch_seconds(time.time()))
                if not free_tier.free_inference_active(state, {}):
                    return UNAVAILABLE
                fs.write_secret(marker, "{}")
    except free_tier.Refused as exc:
        return free_tier.words(exc.code, exc.retry_after)
    except (OSError, ValueError):
        return "Could not save free tier setup. Check your installation and try again."
    return None
