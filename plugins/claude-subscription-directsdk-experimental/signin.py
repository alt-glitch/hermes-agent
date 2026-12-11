"""`hermes auth add claude-subscription-directsdk-experimental`: one more Claude login for this profile's pool
(plugin API 1.1 `[[provider]] sign_in`). Was `login_pool.add_login`.

A login is a Claude config directory (signed in with `CLAUDE_CONFIG_DIR=<dir> claude auth login`) or a
long-lived `claude setup-token` token. Hermes stores what this returns as a row of the provider's pool, the same
row `main` stored (`claude-config-dir:<path>` or the token), and hands the row it is on to every request
(`ProviderCall.credential`); `directsdk_setup.pool_login` reads it back. The plugin never reads, copies or
refreshes a config directory's own token: a directory row only points at a login Claude Code keeps.
"""

from __future__ import annotations

import os

from hermes_plugin.provider import Credential

from . import _hermes
from .directsdk_setup import (
    CONFIG_DIR_KEY_PREFIX,
    CONSOLE_API_KEY_PREFIX,
    CONSOLE_KEY_HINT,
    METERED_HINT,
    TOKEN_KEY_PREFIX,
    _resolve,
    apply_pool_login,
    apply_traffic_policy,
    drop_api_credentials,
    pool_login,
    read_auth_status,
    subscription_verdict,
)

SOURCES = {"config_dir": "manual:claude_config_dir", "token": "manual:claude_setup_token"}
PROMPT = "Claude config directory (e.g. ~/.claude-work) or a `claude setup-token` token: "


def sign_in(ui):
    key = parse_login(ui.ask(PROMPT, secret=True))
    login = pool_login(key)
    status = login_status(login)
    if login[0] == "config_dir" and not status["known"]:
        raise SystemExit(f"Not added: could not verify Claude login billing ({status['detail']}). "
                         "Check that `claude auth status` succeeds and try again.")
    if status["metered"]:
        raise SystemExit(f"Not added: {status['detail']}")
    label = os.path.basename(login[1].rstrip(os.sep)) if login[0] == "config_dir" else "setup-token"
    return Credential(kind="oauth", secret=key, label=label, extra={"source": SOURCES[login[0]]})


def parse_login(value):
    """A typed value as a pool row key: a token stays as typed, a directory becomes its absolute path."""
    value = (value or "").strip()
    if not value:
        raise SystemExit("No Claude login given.")
    if value.startswith(CONSOLE_API_KEY_PREFIX):
        # A Console key would ride as CLAUDE_CODE_OAUTH_TOKEN and fail every request: it bills the API, not a plan.
        raise SystemExit(CONSOLE_KEY_HINT)
    if value.startswith(TOKEN_KEY_PREFIX):
        return value
    path = os.path.abspath(os.path.expanduser(value))
    if not os.path.isdir(path):
        raise SystemExit("That is neither a `claude setup-token` token (sk-ant-oat…) nor an existing directory. "
                         "Check the path; for a new login, sign a Claude account in to that directory first: "
                         "CLAUDE_CONFIG_DIR=<dir> claude auth login")
    return CONFIG_DIR_KEY_PREFIX + path


def login_status(login, command=None, timeout=20):
    """What Claude Code's own offline `auth status` says about one login: `known` (False when it could not answer),
    `logged_in` (a subscription login), `plan`, `metered` (an API-billed login, named) and `detail`."""
    env = _hermes.environ()
    resolved = _resolve(command, env)
    if resolved is None:
        return {"known": False, "logged_in": False, "plan": "", "metered": None,
                "detail": "Claude Code is not installed"}
    child = apply_traffic_policy(apply_pool_login(drop_api_credentials(env), login))
    auth = read_auth_status(resolved, child, timeout)
    if auth is None:
        return {"known": False, "logged_in": False, "plan": "", "metered": None,
                "detail": "`claude auth status` gave no answer"}
    logged_in, plan, metered = subscription_verdict(auth)
    return {"known": True, "logged_in": logged_in, "plan": plan, "metered": metered,
            "detail": METERED_HINT.format(metered) if metered else ""}
