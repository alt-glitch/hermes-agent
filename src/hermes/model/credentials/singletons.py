"""The pool rows a provider's own sign-in and borrowed logins seed (`seed.SingletonReader` per provider).

- `nous`, `openai-codex`, `xai-oauth`, `minimax-oauth`: the login in `providers.<id>` appears as one
  row (`device_code`; MiniMax's `oauth`) that carries the login's tokens.
- `anthropic`: Hermes' own PKCE login (`<home>/.anthropic_oauth.json`, row `hermes_pkce`) and, when
  external logins are adopted, Claude Code's (`~/.claude/.credentials.json`, row `claude_code`); both
  only once the user chose Anthropic, and neither when an API key without an OAuth token is set.
- `qwen-oauth`: the Qwen CLI's login (`~/.qwen/oauth_creds.json`, row `qwen-cli`).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

from hermes.model.credentials.oauth import label_from_token
from hermes.model.credentials.seed import Seed, SingletonReader, Sources, read_file_json

NOUS_KEYS = (
    "expires_at",
    "token_type",
    "scope",
    "client_id",
    "portal_base_url",
    "inference_base_url",
    "agent_key",
    "agent_key_expires_at",
    "obtained_at",
    "expires_in",
    "agent_key_id",
    "agent_key_expires_in",
    "agent_key_reused",
    "agent_key_obtained_at",
    "auth_method",
    "account_tier",
    "anon_token",
    "user_id",
    "org_id",
)
CODEX_BASE_URL = "https://chatgpt.com/backend-api/codex"
XAI_BASE_URL = "https://cli-chat-proxy.grok.com/v1"
PLACEHOLDERS = frozenset(
    {
        "*",
        "**",
        "***",
        "changeme",
        "your_api_key",
        "your_api_key_here",
        "your-api-key",
        "placeholder",
        "example",
        "dummy",
        "null",
        "none",
    }
)


def login(document: Mapping[str, Any], provider: str) -> Mapping[str, Any] | None:
    section = document.get("providers")
    state = section.get(provider) if isinstance(section, Mapping) else None
    return state if isinstance(state, Mapping) else None


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def usable_secret(value: Any) -> bool:
    """A key that is not empty or one of the placeholders users copy from examples."""
    text = _text(value)
    lowered = text.lower()
    if len(text) < 4 or lowered in PLACEHOLDERS or (lowered.startswith("your_") and lowered.endswith("_here")):
        return False
    for prefix in ("sk-", "ghp_", "hf_"):
        tail = lowered[len(prefix) :] if lowered.startswith(prefix) else ""
        if tail and set(tail) == {"x"}:
            return False
    squeezed = lowered.replace(" ", "").replace("-", "").replace("_", "")
    return not (squeezed and set(squeezed) == {"x"})


def is_guest(state: Any) -> bool:
    return isinstance(state, Mapping) and state.get("auth_method") == "anonymous"


def _nous(document: Mapping[str, Any], sources: Sources) -> tuple[list[Seed], set[str]]:
    state = login(document, "nous")
    guest_only = is_guest(state) and (state or {}).get("welcome_claim") is not True
    material = (
        state is not None and not guest_only and bool(_text(state.get("access_token")) or _text(state.get("agent_key")))
    )
    if state is None or not material:
        return [], ({"device_code", "manual:device_code"} if state is not None else set())
    access = str(state.get("access_token") or "")
    fields: dict[str, Any] = {
        "auth_type": "oauth",
        "access_token": access,
        "refresh_token": state.get("refresh_token"),
        **{k: state.get(k) for k in NOUS_KEYS},
    }
    tls = state.get("tls")
    fields["tls"] = dict(tls) if isinstance(tls, Mapping) else None
    fields["label"] = _text(state.get("label")) or label_from_token(access, "device_code")
    return [Seed("device_code", fields)], set()


def _tokens(provider: str, base_url: str, own_label: bool) -> SingletonReader:
    def read(document: Mapping[str, Any], sources: Sources) -> tuple[list[Seed], set[str]]:
        state = login(document, provider)
        tokens = state.get("tokens") if state else None
        access = tokens.get("access_token") if isinstance(tokens, Mapping) else None
        if not access or not isinstance(tokens, Mapping) or state is None:
            return [], set()
        label = _text(state.get("label")) if own_label else ""
        return [
            Seed(
                "device_code",
                {
                    "auth_type": "oauth",
                    "access_token": access,
                    "refresh_token": tokens.get("refresh_token"),
                    "base_url": base_url,
                    "last_refresh": state.get("last_refresh"),
                    "label": label or label_from_token(str(access), "device_code"),
                },
            )
        ], set()

    return read


def _minimax(document: Mapping[str, Any], sources: Sources) -> tuple[list[Seed], set[str]]:
    state = login(document, "minimax-oauth")
    if not state or not state.get("access_token"):
        return [], set()
    expires_ms = None
    try:
        raw = state.get("expires_at", "")
        if raw:
            expires_ms = int(datetime.fromisoformat(raw).timestamp() * 1000)
    except TypeError, ValueError:
        expires_ms = None
    access = str(state["access_token"])
    return [
        Seed(
            "oauth",
            {
                "auth_type": "oauth",
                "access_token": access,
                "refresh_token": state.get("refresh_token"),
                "expires_at_ms": expires_ms,
                "base_url": str(state.get("inference_base_url", "") or "").rstrip("/"),
                "label": state.get("label", "") or label_from_token(access, "oauth"),
            },
        )
    ], set()


# Anthropic ------------------------------------------------------------------------------------


def _selects(slot: Any, provider: str) -> bool:
    return isinstance(slot, Mapping) and str(slot.get("provider") or "").strip().lower() == provider


def config_selects(config: Mapping[str, Any], provider: str) -> bool:
    """`model.provider`, an `auxiliary.<task>.provider` or a MoA slot names *provider*."""
    if _selects(config.get("model"), provider):
        return True
    aux = config.get("auxiliary")
    if isinstance(aux, Mapping) and any(_selects(s, provider) for s in aux.values()):
        return True
    moa = config.get("moa")
    if not isinstance(moa, Mapping):
        return False

    def block(b: Any) -> bool:
        refs = b.get("reference_models") if isinstance(b, Mapping) else None
        return isinstance(b, Mapping) and (
            any(_selects(s, provider) for s in refs or ()) or _selects(b.get("aggregator"), provider)
        )

    presets = moa.get("presets")
    return block(moa) or any(block(p) for p in (presets.values() if isinstance(presets, Mapping) else ()))


def anthropic_chosen(document: Mapping[str, Any], sources: Sources) -> bool:
    """The user chose Anthropic: active provider, config, a key they set, or a row from a Hermes flow."""
    if str(document.get("active_provider") or "").strip().lower() == "anthropic":
        return True
    if config_selects(sources.config, "anthropic"):
        return True
    if any(usable_secret(sources.env(name)) for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN")):
        return True
    pool = document.get("credential_pool")
    rows = pool.get("anthropic") if isinstance(pool, Mapping) else None
    for row in rows if isinstance(rows, list | tuple) else ():
        source = _text(row.get("source")).lower() if isinstance(row, Mapping) else ""
        if source.startswith("env:") and usable_secret(sources.env(source[4:])):
            return True
        if source in ("device_code", "loopback_pkce", "hermes_pkce", "manual") or source.startswith("manual:"):
            return True
    return False


def claude_code_path(sources: Sources) -> Path | None:
    override = sources.env("CLAUDE_CONFIG_DIR")
    if override:
        return Path(override).expanduser() / ".credentials.json"
    return sources.user_home / ".claude" / ".credentials.json" if sources.user_home else None


def claude_code_login(sources: Sources) -> Mapping[str, Any] | None:
    """Claude Code's OAuth record (`claudeAiOauth`), when external logins are adopted: from its file, or
    from the macOS Keychain item when that is the fresher copy."""
    if not sources.adopt_external or sources.user_home is None:
        return None
    from hermes.model.credentials.login.anthropic import claude_code_document
    from hermes.model.credentials.oauth import Places

    data = claude_code_document(Places(sources.home or sources.user_home, sources.user_home, dict(sources.environ),
                                       sources.keychain))
    record = data.get("claudeAiOauth") if data else None
    return record if isinstance(record, Mapping) and record.get("accessToken") else None


def hermes_pkce_login(sources: Sources) -> Mapping[str, Any] | None:
    data = read_file_json(sources.home / ".anthropic_oauth.json") if sources.home else None
    return data if data and data.get("accessToken") else None


def _anthropic(document: Mapping[str, Any], sources: Sources) -> tuple[list[Seed], set[str]]:
    if not anthropic_chosen(document, sources):
        return [], set()
    if sources.env("ANTHROPIC_API_KEY") and not (
        sources.env("ANTHROPIC_TOKEN") or sources.env("CLAUDE_CODE_OAUTH_TOKEN")
    ):
        return [], {"hermes_pkce", "claude_code"}
    found = [("hermes_pkce", hermes_pkce_login(sources))]
    dropped = set()
    if sources.adopt_external:
        found.append(("claude_code", claude_code_login(sources)))
    else:
        dropped.add("claude_code")
    seeds = [
        Seed(
            name,
            {
                "auth_type": "oauth",
                "access_token": creds.get("accessToken", ""),
                "refresh_token": creds.get("refreshToken"),
                "expires_at_ms": creds.get("expiresAt"),
                "label": label_from_token(str(creds.get("accessToken", "")), name),
            },
        )
        for name, creds in found
        if creds
    ]
    return seeds, dropped


# Qwen -----------------------------------------------------------------------------------------


def qwen_path(sources: Sources) -> Path | None:
    return sources.user_home / ".qwen" / "oauth_creds.json" if sources.user_home else None


def _qwen(document: Mapping[str, Any], sources: Sources) -> tuple[list[Seed], set[str]]:
    from hermes.model.credentials.login.qwen import base_url

    path = qwen_path(sources)
    data = read_file_json(path) if path else None
    token = _text(data.get("access_token")) if data else ""
    if not token or data is None or path is None:
        return [], set()
    expiry = data.get("expiry_date")
    return [
        Seed(
            "qwen-cli",
            {
                "auth_type": "oauth",
                "access_token": token,
                "expires_at_ms": expiry if isinstance(expiry, int) else None,
                "base_url": base_url(data),
                "label": str(path),
            },
        )
    ], set()


READERS: Mapping[str, SingletonReader] = MappingProxyType(
    {
        "nous": _nous,
        "openai-codex": _tokens("openai-codex", CODEX_BASE_URL, True),
        "xai-oauth": _tokens("xai-oauth", XAI_BASE_URL, False),
        "minimax-oauth": _minimax,
        "anthropic": _anthropic,
        "qwen-oauth": _qwen,
    }
)
