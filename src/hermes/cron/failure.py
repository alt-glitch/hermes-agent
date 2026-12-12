"""When a run fails: what the user is told, whether it runs again soon, and when it stays quiet.

What `main` promises (its history is the requirement; `_refs/tmp/cron/r2/survey-failures.md`):

- a run that never reached the model (a transport error with zero model calls) is re-run after
  5, 15 and 30 minutes, silently, and only while the re-run comes before the schedule's own next
  occurrence; never for one-shots, jobs with a pre-run script or a monitor, or a run-now
  (ec58e08a35, a31e3a6b94, 0c05be59f7, 3996bf7b3c). Re-runs do not spend `repeat` (c84ef16384);
- a provider that says its usage window is closed for N seconds holds the job until then and says
  so once (b680dcd5d4);
- every other failure opens (or refreshes) an incident keyed by the job and its normalised error:
  the first one is told; a repeat is withheld while the incident was told within
  `cron.failure_repeat_alert_hours` (6 h; one reminder per window, 454f9c1421); an acknowledged one
  is silent for good; a good run resolves them so the same error later is told again (498abb677e);
- a recurring job failing `cron.failure_nudge_threshold` (3) runs in a row gets a review nudge
  (07a5179158).

So every failure ends in exactly one `Verdict`: `Retry` (a recorded next attempt), `Alert` (a
notice to deliver), or `Withheld` (an incident the user was already told about, or acknowledged).
The functions here are pure: the caller reads the job, the clock and the incident, and records
what is decided.
"""

import enum
import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass

from hermes.core.clock import Instant
from hermes.core.ids import JobId
from hermes.core.units import Seconds, seconds
from hermes.cron.record import Job, Rung
from hermes.store.cron import Incident, IncidentId, IncidentState
from hermes.tools.scheduling.schedule import Once

LADDER = (300.0, 900.0, 1800.0)
HOLD_SLACK = 60.0
DEFAULT_REPEAT_HOURS = 6.0
DEFAULT_NUDGE = 3
_DURATION = re.compile(r"\b\d+(?:\.\d+)?\s*(?:ms|s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?)\b")
_TYPES = (("rate_limit", (r"\b429\b", "rate limit", "usage limit", "quota")), ("timeout", ("timeout", "timed out")),
          ("auth", (r"\b401\b", "unauthorized", "authentication", "auth")),
          ("delivery", ("delivery", "deliver", "delivering")), ("config", ("config", "configuration", "validation")),
          ("script", ("script", "no_agent")), ("agent", ("agent", "model", "provider", "inference")))
TRANSIENT = frozenset({"timeout", "rate_limit", "upstream_rate_limit", "overloaded", "server_error"})
GLOSS = {   # `main`'s `FAILURE_CAUSE_GLOSS` (agent/turn_failure_copy.py), as cron words it
    "timeout": "the AI model service did not respond in time",
    "rate_limit": "the AI model service was rate-limited (too many requests)",
    "upstream_rate_limit": "the AI model service was rate-limited (too many requests)",
    "overloaded": "the AI model service is overloaded right now",
    "server_error": "the AI model service returned an internal error",
    "billing": "the AI model service says the account's usage or credit limit is reached",
    "auth": "the AI model service rejected the sign-in",
    "auth_permanent": "the AI model service rejected the sign-in",
    "upstream_blocked": "a firewall/CDN in front of the AI model service blocked the request",
    "region_blocked": "the AI model service does not serve requests from this region",
    "model_not_found": "the model this job uses was not found at the AI model service",
    "content_policy_blocked": "the AI model service's safety filter rejected the request",
    "context_overflow": "the job's request grew too large for the model",
    "payload_too_large": "the job's request grew too large for the model",
}
ACTION = {
    "billing": ("Top up or wait for the limit to reset, or pin another provider with "
                "`hermes cron edit {job_id} --provider <name>`."),
    "auth": ("Sign in again with /login (or `hermes auth` in a terminal), or pin a working provider with "
             "`hermes cron edit {job_id} --provider <name>`, then `hermes cron run {job_id}` to retry."),
    "model_not_found": "Pick another model with `hermes cron edit {job_id} --model <name>`.",
    "context_overflow": "Shorten the job's prompt with `hermes cron edit {job_id} --prompt <text>`.",
    "content_policy_blocked": ("Reword the job's prompt with `hermes cron edit {job_id} --prompt <text>`, or pick "
                               "another model with `hermes cron edit {job_id} --model <name>`."),
}
ACTION["auth_permanent"] = ACTION["auth"]
ACTION["payload_too_large"] = ACTION["context_overflow"]
DEFAULT_ACTION = "Run it again with `hermes cron run {job_id}`, or edit it with `hermes cron edit {job_id}`."


class Cause(enum.StrEnum):
    UNREACHABLE = "model_unreachable"   # no model call completed: a transport error before any answer
    QUOTA = "quota"                     # the provider's usage window is closed until a known time
    SOURCE = "source"                   # the script or monitor source failed before any model
    DECLARED = "declared"               # the run itself said `[CRON_FAILURE]`
    PROVIDER = "provider"               # the provider answered with an error
    ERROR = "error"                     # anything else (a crash, an interrupted turn)


@dataclass(frozen=True, slots=True)
class Failure:
    """Why one run failed, typed where the run learnt it."""

    cause: Cause
    error: str                          # the one-line error (recorded; masked before it is told)
    reason: str = ""                    # PROVIDER: the classified reason (`hermes.model.errors.Reason` value)
    notice: str = ""                    # SOURCE: the vetted notice the script runner composed
    hold: float = 0.0                   # QUOTA: seconds until the window opens


@dataclass(frozen=True, slots=True)
class Retry:
    rung: Rung


@dataclass(frozen=True, slots=True)
class Alert:
    text: str
    incident: IncidentId | None         # the incident to mark `alerted` once the notice left
    hold_until: Instant | None = None


@dataclass(frozen=True, slots=True)
class Withheld:
    incident: IncidentId


type Verdict = Retry | Alert | Withheld


@dataclass(frozen=True, slots=True)
class Settings:
    retry_unreachable: bool = True
    repeat_alert_hours: float = DEFAULT_REPEAT_HOURS
    nudge_threshold: int = DEFAULT_NUDGE

    @classmethod
    def of(cls, cron: Mapping[str, object]) -> Settings:
        hours = cron.get("failure_repeat_alert_hours", DEFAULT_REPEAT_HOURS)
        nudge = cron.get("failure_nudge_threshold", DEFAULT_NUDGE)
        numeric = isinstance(hours, (int, float)) and not isinstance(hours, bool)
        return cls(cron.get("retry_unreachable") is not False, float(hours) if numeric else DEFAULT_REPEAT_HOURS,
                   int(nudge) if isinstance(nudge, int) and not isinstance(nudge, bool) else DEFAULT_NUDGE)


# --- the ladder -------------------------------------------------------------------------------------------


def next_rung(job: Job, failure: Failure, now: Instant, natural: Instant | None, manual: bool,
              settings: Settings) -> Rung | None:
    """The next silent re-run, or None when the failure is told now."""
    if (not settings.retry_unreachable or failure.cause is not Cause.UNREACHABLE or isinstance(job.schedule, Once)
            or job.script or job.monitor is not None or manual):
        return None
    attempt = (job.rung.attempt if job.rung is not None else 0) + 1
    if attempt > len(LADDER):
        return None
    at = now + seconds(LADDER[attempt - 1])
    if natural is not None and natural <= at:   # the schedule's own next occurrence is the retry
        return None
    return Rung(attempt, at)


# --- incidents --------------------------------------------------------------------------------------------


def _normal(error: str) -> str:
    return re.sub(r"\s+", " ", error).strip().lower()


def signature(job: JobId, error: str) -> str:
    """`main`'s dedup key: the job and its error, lowercased, durations masked (164a697d0c), 200 chars."""
    text = _DURATION.sub("#s", _normal(error))[:200]
    return hashlib.sha256(job.encode() + text.encode()).hexdigest()[:12]


def incident_key(job: JobId, sig: str) -> IncidentId:
    return IncidentId(f"{job[:6]}_{sig}")


def failure_type(failure: Failure) -> str:
    if failure.cause is Cause.DECLARED:
        return "agent"
    text = _normal(failure.error)
    for kind, patterns in _TYPES:
        if any(re.search(p, text) if p.startswith("\\b") else p in text for p in patterns):
            return kind
    return "unknown"


def withheld(incident: Incident, now: Instant, hours: float) -> bool:
    """An acknowledged incident is silent; a told one is silent until its reminder window ends."""
    if incident.state is IncidentState.CLOSED:
        return True
    if incident.state is not IncidentState.ALERTED or incident.alerted is None or hours <= 0:
        return False
    return now - incident.alerted < hours * 3600


# --- what the user is told --------------------------------------------------------------------------------


def _cleaned(error: str) -> str:
    """`main`'s: the exception wrapper dropped, whitespace collapsed, no closing period (the notice adds
    one), at most 180 characters with `...` (`cron/scheduler.py:297-301`)."""
    text = re.sub(r"^(RuntimeError|Exception|ValueError|HTTPStatusError):\s*", "", error[:2000])
    text = " ".join(text.split()).rstrip(".")
    return text[:177].rstrip() + "..." if len(text) > 180 else text


def notice(job: Job, failure: Failure, shown_folder: str, *, backup_phrase: str) -> str:
    """`main`'s failure notice for the cause (`cron/scheduler.py:260-325`)."""
    if failure.cause is Cause.SOURCE and failure.notice:
        return failure.notice
    if failure.cause in (Cause.PROVIDER, Cause.QUOTA, Cause.UNREACHABLE) and failure.reason in GLOSS:
        if failure.reason in TRANSIENT:
            action = (f"{backup_phrase} It will run again at its next scheduled time; `hermes cron run {job.id}` "
                      "tries now.")
        else:
            action = ACTION.get(failure.reason, DEFAULT_ACTION).format(job_id=job.id)
        return f"⚠️ Cron '{job.name}' failed: {GLOSS[failure.reason]}. {action} Run log: `hermes cron runs {job.id}`."
    cleaned = failure.error.strip().rstrip(".") if failure.cause is Cause.DECLARED else _cleaned(failure.error)
    return (f"⚠️ Cron '{job.name}' failed: {cleaned}. See the full run with `hermes cron runs {job.id}` (output saved "
            f"under {shown_folder}); run it again with `hermes cron run {job.id}`, edit it with "
            f"`hermes cron edit {job.id}`, or pause it with `hermes cron pause {job.id}`.")


def nudge(job: Job, threshold: int) -> str:
    """The review nudge for a recurring job failing run after run (this run included)."""
    if isinstance(job.schedule, Once) or threshold <= 0 or job.failure_streak + 1 < threshold:
        return ""
    return (f"\nThis job has failed {job.failure_streak + 1} runs in a row — worth a review. Fix its prompt/config, "
            f"or pause it with `hermes cron pause {job.name or job.id}` (resume/remove also available) to stop the "
            "noise.")


def hold_line(until: Instant, window: Seconds, job: Job) -> str:
    end = until.at(job.zone)
    return (f"\nThe provider's usage window is closed for about {window / 3600:.1f}h. This job is held through "
            f"{end:%Y-%m-%d %H:%M %Z} and resumes at the first safe opportunity afterwards; no further alerts are "
            "sent while the provider is unavailable.")


def hold_until(failure: Failure, now: Instant, job: Job) -> Instant | None:
    """A recurring job's hold through a closed usage window; one-shots are not held."""
    if failure.cause is not Cause.QUOTA or failure.hold <= 0 or isinstance(job.schedule, Once):
        return None
    return now + seconds(failure.hold + HOLD_SLACK)


def decide(job: Job, failure: Failure, now: Instant, natural: Instant | None, manual: bool, settings: Settings,
           incident: Incident | None, shown_folder: str, backup_phrase: str) -> Verdict:
    """The one verdict for a failed run. *incident* is the job's incident for this failure after it
    was recorded (None when the incident store could not be used: the notice is then told)."""
    if (rung := next_rung(job, failure, now, natural, manual, settings)) is not None:
        return Retry(rung)
    if incident is not None and withheld(incident, now, settings.repeat_alert_hours):
        return Withheld(incident.id)
    held = hold_until(failure, now, job)
    text = notice(job, failure, shown_folder, backup_phrase=backup_phrase) + nudge(job, settings.nudge_threshold)
    if held is not None:
        text += hold_line(held, seconds(failure.hold), job)
    return Alert(text, incident.id if incident is not None else None, held)

