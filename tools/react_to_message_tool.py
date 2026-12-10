#!/usr/bin/env python3
"""Agent emoji reaction in the Hermes desktop app: the counterpart to the user's tapback
(same store, one-per-author, ``author="agent"``). Lives in the ``desktop_ui`` toolset so it
costs nothing elsewhere; defaults to the triggering message and emits ``message.reaction``
for live painting."""

import contextlib
import json

from gateway.session_context import get_session_env
from tools import desktop_ui
from tools.registry import tool_error


def _open_session_db():
    """Open the store of the profile owning this turn, or ``None``."""
    try:
        from persistence_assembly import open_persistence, profile_scope
        return open_persistence(profile_scope(), eager=True)
    except Exception:
        return None


def _reaction_dict(reaction) -> dict:
    """A stored reaction as the row's metadata holds it: ``seen`` only once it was announced."""
    return {"emoji": reaction.emoji, "author": reaction.author, "at": reaction.at, **({"seen": True} if reaction.seen else {})}


def react_to_message_tool(emoji: str, message_row_id=None, messages_back=None) -> str:
    """Attach (or with an empty ``emoji`` retract) the agent's reaction."""
    emoji = (emoji or "").strip()
    # Routing keys identify a channel; message rows belong to the live durable session.
    session_key = get_session_env("HERMES_SESSION_ID", "") or get_session_env("HERMES_SESSION_KEY", "")
    if not session_key:
        return tool_error("No active session — reactions need a persisted conversation.")
    persistence = _open_session_db()
    if persistence is None:
        return tool_error("Session storage is unavailable.")
    try:
        row_id, target_role = message_row_id, "user"
        if row_id is None:
            # Default: the latest user message; `messages_back` steps to earlier user turns
            # (ids aren't visible to the model; "two messages ago" is how a person thinks).
            back = max(0, int(messages_back or 0))
            row_id = persistence.messages.latest_row_id(session_key, role="user", offset=back)
            if row_id is None:
                return tool_error(f"No user message found {back} back." if back else "No user message to react to yet.")
        else:
            target_role = persistence.messages.message_role(session_key, int(row_id)) or "user"
        try:
            reactions = persistence.messages.set_reaction(session_key, int(row_id), emoji or None, author="agent")
        except Exception as exc:
            return tool_error(f"Failed to set the reaction: {exc}")
        if reactions is None:
            return tool_error(f"Message {row_id} is not part of this conversation.")
        reactions = [_reaction_dict(reaction) for reaction in reactions]
        # Paint it live; a missing bridge (non-desktop) is not an error — the reaction is
        # persisted. `role` lets the renderer match a live message without a durable row id.
        with contextlib.suppress(Exception):
            desktop_ui.emit("message.reaction", {"row_id": int(row_id), "reactions": reactions, "role": target_role})
        return json.dumps({"success": True, "row_id": int(row_id), "reactions": reactions}, ensure_ascii=False)
    finally:
        with contextlib.suppress(Exception):
            persistence.close()


def check_react_requirements() -> bool:
    """Opt-in flag (Settings → Appearance); ``desktop_ui`` already restricts to GUI sessions."""
    return desktop_ui.user_enabled("message_reactions", default=False)
