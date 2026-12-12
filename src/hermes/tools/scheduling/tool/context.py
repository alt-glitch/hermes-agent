"""One call's context (its arguments as `main` reads them, the store, the profile's zone) and the
locked change every write goes through."""

import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, tzinfo

from hermes.core import clock, scalars
from hermes.core.config.views import ConfigRoot, ModelSection
from hermes.core.ids import JobId, stored_session_id
from hermes.core.json import JsonMapping, JsonObject, JsonValue
from hermes.store import bot_chat, lineage
from hermes.store.db import StoreError
from hermes.store.sessions import open_state_reader
from hermes.tools.registry.types import ToolContext
from hermes.tools.scheduling import jobs as _store
from hermes.tools.scheduling.jobs import Store
from hermes.tools.scheduling.tool import arguments
from hermes.tools.scheduling.tool import schedule as _schedule

# Arguments the model may pass. Per-job model, provider and endpoint pins are the user's to set,
# never the model's, so they are not read.
_FORWARDED = ("job_id", "prompt", "schedule", "name", "repeat", "deliver", "failure_deliver", "skill", "skills",
              "reason", "script", "context_from", "continuity", "enabled_toolsets", "workdir", "no_agent",
              "attach_to_session", "paused_reason", "pinned", "timezone", "grace_minutes", "catch_up",
              "wrap_response")
_WRAP = {"on": True, "off": False, "inherit": None}


@dataclass(frozen=True, slots=True)
class Call:
    a: JsonObject
    ctx: ToolContext
    store: Store
    zone: tzinfo
    expected: str | None = None
    resume_on_run: bool = False  # Operator approval belongs to the call, never the tool arguments.

    @classmethod
    def of(cls, args: JsonMapping, ctx: ToolContext, *, expected: str | None = None,
           resume_on_run: bool = False) -> Call:
        a = {key: args.get(key) for key in _FORWARDED}
        a["monitor_script"], a["monitor_url"] = _split_monitor(args)
        a["include_disabled"] = args.get("include_disabled", True)
        a["paused"] = args.get("paused", False)
        configured = ctx.environ.get("HERMES_TIMEZONE") or ctx.config.view(ConfigRoot).timezone
        zone = clock.zone_or_host(configured or None, environ=ctx.environ)[0]
        return cls(a, ctx, Store(ctx.home, lambda: datetime.now(zone)), zone, expected, resume_on_run)

    def now(self) -> datetime:
        return self.store.now()

    def job_zone(self, pinned: JsonValue) -> tzinfo:
        """The zone a job's schedule and offset-less timestamps are read in (CRON-2)."""
        try:
            return clock.named_zone(pinned) if isinstance(pinned, str) and pinned.strip() else self.zone
        except clock.UnknownZone:
            return self.zone

    def wrap_response(self) -> JsonValue:
        """`on`/`off`/`inherit` as true/false/null; anything else is left for the check to refuse."""
        value = self.a["wrap_response"]
        return _WRAP.get(value.strip().lower(), value) if isinstance(value, str) else value

    def main_pin(self) -> tuple[str | None, str | None]:
        """The main agent's `(provider, model)`, which `pinned=true` locks onto a job."""
        section = self.ctx.config.view(ModelSection)
        legacy = section.unknown.get("model")  # `model.model`, an older spelling of `model.default`
        model = section.default or (legacy if isinstance(legacy, str) else "")
        model = arguments.optional_text(model) if model else None
        if not model:
            return None, None
        return section.provider.strip().lower() or None, model

    def session_deliver(self, deliver: str | None) -> str | None:
        """A job created inside a cron run has no live origin when it fires: `origin` (or no deliver)
        becomes the creating run's own target, or `local`."""
        environ = self.ctx.environ
        if not scalars.parse_bool(environ.get("HERMES_CRON_SESSION"), False):
            return deliver
        platform = environ.get("HERMES_CRON_AUTO_DELIVER_PLATFORM", "").strip()
        chat = environ.get("HERMES_CRON_AUTO_DELIVER_CHAT_ID", "").strip()
        thread = environ.get("HERMES_CRON_AUTO_DELIVER_THREAD_ID", "").strip()
        creator = ":".join(filter(None, (platform, chat, thread))) if platform and chat else "local"
        if deliver is None:
            return creator
        parts = [creator if p.lower() == "origin" else p for p in arguments.str_list(deliver.split(","))]
        return ",".join(dict.fromkeys(parts)) or None

    def chat_delivery(self, deliver: str | None, origin: dict | None) -> tuple[str | None, dict | None]:
        """Resolve the default from the actual creating conversation, never the job editor.

        A local origin is useful even on an Inbox job: a setup failure before the
        first stored turn has no result session to file.
        """
        ctx = self.ctx
        if (not ctx.async_delivery or ctx.platform not in ("desktop", "web", "cli", "tui")
                or scalars.parse_bool(ctx.environ.get("HERMES_CRON_SESSION"), False)):
            return deliver, origin

        def lookup(conn: sqlite3.Connection) -> tuple[str | None, bool]:
            with conn:
                conn.execute("BEGIN")
                root = lineage.root_of(conn, stored_session_id(ctx.session_id))
                bot = bot_chat.holder(conn)
                return root, bot is not None and root == bot.root

        try:
            db = open_state_reader(ctx.home.path)
            if db is None:
                return deliver, origin
            with closing(db):
                root, is_bot = db.read(lookup)
        except (OSError, sqlite3.Error, StoreError, LookupError, ValueError):
            logging.getLogger(__name__).warning("Cannot identify the creating chat, keeping delivery",
                                                     exc_info=True)
            return deliver, origin
        if root is None:
            return deliver, origin
        if origin is None:
            origin = {"platform": "local", "chat_id": root}
        if (ctx.platform in ("desktop", "web") and deliver in (None, "origin")
                and not self.a["no_agent"] and not is_bot):
            deliver = "inbox"
        return deliver, origin

    def missing_ref(self, refs: object) -> str | None:
        """Every `context_from` job but `self` must exist now."""
        jobs = self.store.read()
        for ref in refs if isinstance(refs, list) else [refs]:
            if not (isinstance(ref, str) and ref.strip().lower() == "self") and jobs.find(ref) is None:
                return f"context_from job '{ref}' not found. Use cronjob(action='list') to see available jobs."
        return None

    def change(self, job_id: JobId, updates: JsonObject,
               merge: Callable[[JsonObject, JsonObject], JsonObject] | None = None) -> JsonObject:
        """Merge *updates* into the stored record under the lock (`main`'s `update_job`): keys keep
        their place, new keys follow, the skill fields stay aligned, a finished job is not revived,
        and an enabled job never keeps a missing next run."""
        with self.store.editing() as jobs:
            raw = jobs.find(job_id, expected=self.expected)
            if raw is None:
                raise ValueError(f"Job '{job_id}' not found.")
            merged = (merge or _merge)(raw, updates)
            guard_terminal(raw, merged, job_id)
            if {"schedule", "next_run_at", "enabled", "state", "timezone"} & updates.keys():
                merged.pop("pending_slot", None)  # an edit supersedes a slot the dispatcher left unclaimed
            self._fill_next_run(merged)
            guard_terminal(raw, merged, job_id)
            jobs.put(merged)
        return _store.view(merged)

    def _fill_next_run(self, record: JsonObject) -> None:
        if not record.get("enabled", True) or record.get("state") == "paused" or record.get("next_run_at"):
            return
        zone = self.job_zone(record.get("timezone"))
        schedule = _schedule.from_json(record.get("schedule"), zone)
        nxt = _schedule.next_run(schedule, zone, self.now()) if schedule else None
        if nxt is None and isinstance(schedule, _schedule.Once):
            raise ValueError(f"Requested one-shot time {schedule.run_at} is in the past (grace window: "
                             f"{_schedule.ONESHOT_GRACE_SECONDS}s) and cannot be scheduled.")
        record["next_run_at"] = nxt


def _split_monitor(args: JsonMapping) -> tuple[JsonValue, JsonValue]:
    """`monitor` is a URL (http/https) or a script path; setting one clears the other."""
    monitor = args.get("monitor")
    if monitor is None:
        return args.get("monitor_script"), args.get("monitor_url")
    value = str(monitor).strip()
    if not value:
        return "", ""
    return ("", value) if value.lower().startswith(("http://", "https://")) else (value, "")


def _merge(raw: JsonObject, updates: JsonObject) -> JsonObject:
    return align_skills({**raw, **updates})


def align_skills(record: JsonObject) -> JsonObject:
    names = _store.skills(record.get("skill"), record.get("skills"))
    record["skills"] = [*names]
    record["skill"] = names[0] if names else None
    return record


def guard_terminal(before: JsonObject, after: JsonObject, job_id: JobId) -> None:
    """A finished job is revived only by an explicit resume or re-arm, never by an edit."""
    if _store.terminal(before) and not _store.recoverable_error(before) and (
            after.get("state") not in _store.TERMINAL or after.get("enabled") is True
            or after.get("next_run_at") is not None):
        raise ValueError(f"Cannot activate terminal cron job '{before.get('name', job_id)}' through update_job; use "
                         "cron resume --run-now or --at.")
