"""Google AI Ultra plan provider profile: per-user-quota Gemini inference using the user's Google Account.

Sign-in and token refresh use the plugin PKCE flow (``account_auth.py``); inference goes directly
to Google on ``/v1beta/interactions:createPerUserQuota`` (``account_client.py``).
"""

from __future__ import annotations

import logging
from typing import Any

from .error_policy import RELEASE_MODELS
from .from_core import EFFORT_LADDER, bare_gemini_model_id

logger = logging.getLogger(__name__)

# Lives here, not in account_client.py: discovery imports this module from interpreters without the app's
# HTTP stack (PM's runtime reads config, which lists providers), so the transport loads on first use.
INFERENCE_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

# Hardcoded because the per-user-quota endpoint has no model listing a user token may read (its
# /models answers 403 ACCESS_TOKEN_SCOPE_INSUFFICIENT): the IDs this endpoint serves, nothing
# else. The first entry is the default model. All supported release models share one pooled
# monthly allowance; Flash-Lite stays last and serves lightweight titles and background calls.
FALLBACK_MODELS = RELEASE_MODELS

# (allowed ``thinkingLevel`` values weakest first, default) per listed model. The levels differ
# per model and any other one is an HTTP 400: Gemini 4 rejects ``minimal``, Carbon and Flash-Lite
# reject ``xhigh``. Kept here, not in the shared Gemini helpers, which the gemini and vertex profiles use.
_FLASH_LITE_LEVELS = (("minimal", "low", "medium", "high"), "low")
_THINKING_LEVELS: dict[str, tuple[tuple[str, ...], str]] = {
    "gemini-4-hydrogen": (("low", "medium", "high", "xhigh"), "high"),
    "gemini-4-neon": (("low", "medium", "high", "xhigh"), "high"),
    "gemini-4-carbon": (("low", "medium", "high"), "medium"),
    "gemini-3.5-flash-lite": _FLASH_LITE_LEVELS,
    "gemini-flash-lite-latest": _FLASH_LITE_LEVELS,
}


# Ids the earlier list offered that this endpoint does not serve. A user who picked one keeps it in
# config; each is sent as the default model instead of failing every turn. Exactly these, nothing else.
_RETIRED_MODELS = frozenset({"gemini-4-argon", "gemini-3.1-pro", "gemini-3.8-flash"})
_RETIRED_LOGGED: set[str] = set()


def current_model_id(model: str | None) -> str | None:
    """The default model for a retired id (any spelling the client accepts, ``gemini/``/``google/``
    included), logged once per process per id; None for every other id, which stays as typed."""
    bare = bare_gemini_model_id(model).lower()
    if bare not in _RETIRED_MODELS:
        return None
    if bare not in _RETIRED_LOGGED:
        _RETIRED_LOGGED.add(bare)
        logger.info(
            "Google AI Ultra plan no longer serves %s; sending %s instead (pick a model with `hermes model`)",
            bare,
            FALLBACK_MODELS[0],
        )
    return FALLBACK_MODELS[0]


def _thinking_levels(model: str | None) -> tuple[tuple[str, ...], str] | None:
    """The listed model's (levels, default), or None for an id typed outside the list. Keyed on the id the
    client sends (``bare_gemini_model_id``: ``gemini/`` and ``google/`` stripped), so a prefixed listed
    model gets its own levels and default."""
    return _THINKING_LEVELS.get(bare_gemini_model_id(model).lower())


def _setup_efforts(model: str) -> tuple[str, ...] | None:
    """Levels the setup effort picker offers: exactly the listed model's own, else the generic ladder."""
    known = _thinking_levels(current_model_id(model) or model)
    return known[0] if known else None


def _thinking_config(model: str | None, reasoning_config: Any) -> dict[str, Any] | None:
    """``thinking_config`` for a listed model, None for any other id. Unset effort sends the model's
    default level with thoughts on, because thought summaries stream only when requested.
    Thinking off cannot switch these models off; it hides thoughts at the model's lowest level (titles)."""
    known = _thinking_levels(model)
    if known is None:
        return None
    levels, default = known
    rc = reasoning_config if isinstance(reasoning_config, dict) else {}
    effort = str(rc.get("effort") or "").strip().lower()
    if rc.get("enabled") is False or effort in ("none", "disabled"):
        return {"includeThoughts": False, "thinkingLevel": levels[0]}
    # Nearest weaker allowed level, else the floor (minimal -> low on Gemini 4, xhigh/max -> high on
    # Carbon); a name off the ladder (clamp_effort returns it verbatim) gets the default.
    level = clamp_effort(effort, levels) if effort else default
    return {"includeThoughts": True, "thinkingLevel": level if level in levels else default}


def clamp_effort(effort: str, supported: tuple[str, ...]) -> str:
    """main's ``agent.reasoning_effort.clamp_effort`` for one model's ladder: the effort when allowed, else the
    nearest weaker allowed level, else the weakest; a name off Hermes' ladder passes through unchanged."""
    if effort in supported or effort not in EFFORT_LADDER:
        return effort
    wanted = EFFORT_LADDER.index(effort)
    candidates = [level for level in supported if level in EFFORT_LADDER and level != "none"]
    if not candidates:
        return effort
    below = [level for level in candidates if EFFORT_LADDER.index(level) < wanted]
    return max(below, key=EFFORT_LADDER.index) if below else min(candidates, key=EFFORT_LADDER.index)
