"""What the model reads back: a job's summary, and the notes a create or update carries (mode
guidance, a delivery that reaches nobody, a scheduler that is not running)."""
from __future__ import annotations

import os
import time
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from hermes.core import fs, proc
from hermes.core.home import Home
from hermes.core.json import JsonMapping
from hermes.core.redact import Mode, Redactor, RedactPolicy
from hermes.cron import jobs as _store

# Shown only when set, in this order.
_OPTIONAL = ("script", "reasoning_effort", "monitor_script", "monitor_url", "monitor_state", "no_agent",
             "enabled_toolsets", "workdir", "interpreter", "timezone")
# The `<PLATFORM>_HOME_CHANNEL` a bare platform or `all` delivers to.
HOME_CHANNELS = {
    "matrix": "MATRIX_HOME_ROOM", "telegram": "TELEGRAM_HOME_CHANNEL", "discord": "DISCORD_HOME_CHANNEL",
    "slack": "SLACK_HOME_CHANNEL", "signal": "SIGNAL_HOME_CHANNEL", "mattermost": "MATTERMOST_HOME_CHANNEL",
    "sms": "SMS_HOME_CHANNEL", "email": "EMAIL_HOME_ADDRESS", "bluebubbles": "BLUEBUBBLES_HOME_CHANNEL",
    "whatsapp": "WHATSAPP_HOME_CHANNEL", "whatsapp_cloud": "WHATSAPP_CLOUD_HOME_CHANNEL",
    "google_chat": "GOOGLE_CHAT_HOME_CHANNEL", "irc": "IRC_HOME_CHANNEL", "line": "LINE_HOME_CHANNEL",
    "teams": "TEAMS_HOME_CHANNEL", "ntfy": "NTFY_HOME_CHANNEL",
}
_TICK_SECONDS = 60
LOCAL_ONLY = (
    "This is a local-only cron job: its output is saved (view it with cronjob(action='list')) but will NOT be "
    "delivered back into this session — CLI/TUI and stateless HTTP API sessions have no live-delivery channel. To "
    "be notified when it runs, recreate or update the job with deliver set to a gateway-connected platform, e.g. "
    "deliver='telegram' or deliver='all'.")


def repeat_text(record: JsonMapping) -> str:
    rep = _store.repeat(dict(record))
    times, done = rep.get("times"), rep.get("completed", 0)
    if times is None:
        return "forever"
    if times == 1:
        return "once" if done == 0 else "1/1"
    return f"{done}/{times}" if done else f"{times} times"


def summary(record: JsonMapping, redact_errors: bool = True) -> dict[str, Any]:
    """The job as `list`, `create` and `update` show it."""
    prompt = _store.text(record.get("prompt"))
    names = _store.skills(record.get("skill"), record.get("skills"))
    job_id = _store.text(record.get("id")) or "unknown"
    error = record.get("last_error")
    if error and redact_errors:
        error = str(Redactor(RedactPolicy()).redact(str(error), Mode(force=True, urls=True)))
    out: dict[str, Any] = {
        "job_id": job_id,
        "name": _store.text(record.get("name")) or prompt[:50] or (names[0] if names else "") or job_id,
        "skill": names[0] if names else None, "skills": names,
        "prompt_preview": prompt[:100] + "..." if len(prompt) > 100 else prompt,
        "model": record.get("model"), "provider": record.get("provider"),
        "pinned": bool(_store.text(record.get("model")).strip()), "base_url": record.get("base_url"),
        "schedule": record.get("schedule_display") or "?", "repeat": repeat_text(record),
        "deliver": record.get("deliver", "local"), "next_run_at": record.get("next_run_at"),
        "last_run_at": record.get("last_run_at"), "last_status": record.get("last_status"),
        "last_delivery_error": record.get("last_delivery_error"),
        "last_delivery_unverified": record.get("last_delivery_unverified"),
        "last_fire_error": record.get("last_fire_error"), "last_error": error,
        "enabled": record.get("enabled", True), "state": _store.effective_state(dict(record)),
        "paused_at": record.get("paused_at"), "paused_reason": record.get("paused_reason"),
    }
    out.update({k: True if k == "no_agent" else record[k] for k in _OPTIONAL if record.get(k)})
    refs = record.get("context_from") or []
    refs = [refs] if isinstance(refs, str) else refs if isinstance(refs, list) else []
    own = [r for r in refs if str(r).strip().lower() == "self" or r == record.get("id")]
    if own:
        out["continuity"] = True
    if external := [r for r in refs if r not in own]:
        out["context_from"] = external
    if isinstance(record.get("attach_to_session"), bool):
        out["attach_to_session"] = record["attach_to_session"]
    return out


def guidance(record: JsonMapping, deliver: str | None) -> list[str]:
    notes = []
    if record.get("monitor_script") or record.get("monitor_url"):
        notes.append("Monitor mode: the source runs first each tick and its output is hashed as exact bytes — "
                     "unchanged output suppresses the agent run (silent no_change tick), changed output injects a "
                     "MONITOR CHANGE DETECTED diff into the prompt. The first tick always runs as baseline. The "
                     "source must emit STABLE output (no timestamps, no random ordering) or every tick will look "
                     "changed.")
    if record.get("no_agent"):
        notes.append("no_agent mode: stdout is delivered verbatim; EMPTY stdout sends nothing at all (watchdog "
                     "pattern — script should stay quiet when there is nothing to report). Non-zero exit or timeout "
                     "sends an error alert. prompt/skills are ignored.")
    wanted = (deliver or "").strip().lower()
    if "all" in wanted.split(","):
        notes.append("deliver='all' resolves at fire time and never includes bot-chat targets — channels connected "
                     "later are picked up automatically.")
    if wanted.startswith("bot-chat:"):
        notes.append("Targeting another profile's Bot Chat costs that bot an agent turn per run.")
    for target in wanted.split(",") if wanted else ():
        parts = target.strip().split(":")
        if len(parts) == 2 and parts[0] not in ("bot-chat", "room", "sms") and parts[1] and parts[1][0] != "#":
            notes.append(f"deliver target '{target.strip()}' has no :thread_id segment — on thread/topic platforms "
                         "the delivery lands in the main chat, not a topic.")
            break
    return notes


def _home_channel(platform: str, environ: Mapping[str, str]) -> bool:
    return bool(environ.get(HOME_CHANNELS.get(platform.lower(), ""), "").strip())


def reaches_someone(record: JsonMapping, environ: Mapping[str, str]) -> bool:
    """Whether some delivery target resolves now. A rough stand-in for the gateway's resolver:
    explicit chats, bot-chat, rooms and the inbox resolve; a bare platform, `all`, and `origin`
    without an origin need a home channel."""
    origin = record.get("origin") if isinstance(record.get("origin"), dict) else None
    for part in str(record.get("deliver") or "local").split(","):
        token = part.strip().lower()
        if token in ("", "local"):
            continue
        if token == "origin":
            found = origin is not None or any(_home_channel(p, environ) for p in HOME_CHANNELS)
        elif token == "all":
            found = any(_home_channel(p, environ) for p in HOME_CHANNELS)
        elif ":" in token or token in ("inbox", "bot-chat"):
            found = True
        else:
            found = _home_channel(token, environ) or (isinstance(origin, dict) and origin.get("platform") == token)
        if found:
            return True
    return False


def local_notice(record: JsonMapping, deliver: str | None, environ: Mapping[str, str]) -> str | None:
    if (deliver or "").strip().lower() == "local" or reaches_someone(record, environ):
        return None
    return LOCAL_ONLY


def scheduler_alive(home: Home) -> bool:
    """A scheduler serves this home: its gateway holds `gateway.lock`, or a ticker wrote a fresh
    heartbeat (`cron/ticker_heartbeat`: `<epoch> <pid>`) and its writer still runs."""
    lock = home.path / "gateway.lock"
    if lock.exists():
        try:
            fd = os.open(lock, os.O_RDWR)
        except PermissionError:
            return True
        except OSError:
            fd = -1
        if fd >= 0:
            try:
                if not fs.try_lock(fd):
                    return True
                fs.unlock(fd)
            finally:
                os.close(fd)
    try:
        stamp, pid = (home.path / "cron" / "ticker_heartbeat").read_text(encoding="utf-8-sig").split()[:2]
        fresh = time.time() - float(stamp) <= _TICK_SECONDS * 3 + 20
        return fresh and proc.ProcessId.read(int(pid)) is not None
    except (OSError, ValueError):
        return False


def liveness(home: Home, *, plural: bool = False) -> dict[str, Any]:
    if scheduler_alive(home):
        return {"gateway_running": True}
    subject = "these jobs are saved" if plural else "this job is saved"
    return {"gateway_running": False, "warning": (
        f"The Hermes gateway is not running — {subject} but will NOT fire until the gateway is started (hermes "
        "gateway install / hermes gateway start). Tell the user the task is scheduled but not active yet.")}


def origin(environ: Mapping[str, str], async_delivery: bool, first_run: str | None, now: datetime) -> dict | None:
    """Where the creating chat is, so `deliver=origin` can answer there. A surface that cannot be
    pushed to (a request/response API) has no origin."""
    platform, chat = environ.get("HERMES_SESSION_PLATFORM"), environ.get("HERMES_SESSION_CHAT_ID")
    if not (platform and chat) or not async_delivery:
        return None
    thread = environ.get("HERMES_SESSION_THREAD_ID") or None
    # Slack keys each top-level message's thread by the message's own id: a location only for a
    # one-shot that fires while that conversation is still going.
    if thread and platform == "slack" and thread == environ.get("HERMES_SESSION_MESSAGE_ID"):
        at = datetime.fromisoformat(first_run) if first_run else None
        if at is None or not timedelta(0) <= at - now <= timedelta(minutes=60):
            thread = None
    return {"platform": platform, "chat_id": chat, "chat_name": environ.get("HERMES_SESSION_CHAT_NAME") or None,
            "thread_id": thread, "user_id": environ.get("HERMES_SESSION_USER_ID") or None,
            "scope_id": environ.get("HERMES_SESSION_SCOPE_ID") or None}
