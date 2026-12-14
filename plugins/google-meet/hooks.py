"""Leave a still-running call when the conversation that joined it ends (`main`'s `on_session_finalize`), so no
headless Chromium is orphaned. `session.end` fires once at a real end (exit, `/new`, delete, server stop), never
after a turn: the bot outlives the turn that started it.

A one-shot run (`hermes -z`) and a cron run hand the call over instead: `main` finalized neither when the run
ended (`-z` ran in its gateway, which kept the conversation; the cron scheduler finalizes nothing), so the bot
stayed for its own `duration` and lobby limits and a later `meet_status`/`meet_transcript`/`meet_leave` found it.
"""

from hermes_plugin import Plugin
from hermes_plugin.hooks import SessionEnd

from .meetings import Meetings

HANDED_OVER = ("oneshot", "cron")


def owns_meeting(plugin: Plugin, owner: str, session_id: str) -> bool:
    """Whether the conversation ending now is the one that joined. Compaction gives a conversation a new session
    id, so the id recorded at join may be another link of the same lineage. Unknown on either side (a CLI
    `hermes meet join`, an old record) stops it, as before. A failing lookup raises: the caller then leaves the
    bot to its `duration` and lobby limits."""
    if not owner or not session_id or owner == session_id:
        return True
    return owner in plugin.sessions.lineage(session_id)


def session_ended(event: SessionEnd, plugin: Plugin) -> None:
    meetings = Meetings(plugin)
    try:
        facts = plugin.sessions.get(event.session_id)
        if facts is not None and facts.source in HANDED_OVER:
            return
        status = meetings.status()
        if status.get("ok") and status.get("alive") and owns_meeting(plugin, status.get("sessionId") or "",
                                                                     event.session_id):
            meetings.stop(reason="session ended")
    except Exception as failed:  # never raise into Hermes: the bot keeps its own limits
        plugin.log.debug("google-meet: leaving the call at session end failed: %s", failed)
