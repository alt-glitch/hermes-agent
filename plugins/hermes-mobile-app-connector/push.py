"""Push notifications to the paired phones, through the push relay, as main's plugin sent them: a finished turn's
reply, an approval the agent waits on, and a question or secret prompt of a desktop session.

Every notification is POSTed to `<relay>/notify` with the install key as the bearer token, from one background
thread (a slow relay never holds up a turn), its preview sealed with the profile's preview key (privacy.protect:
the relay sees counts and keyed ids, never text). Nothing is sent while the profile is not paired.

Which turns notify (main's rules): the app's, the desktop's, the terminal's and subagents' own turns, and gateway
turns on platforms whose apps do not notify natively (`HERMES_MOBILE_PUSH_HOOK_PLATFORMS`, when set, names exactly
the gateway platforms that do); never a one-shot or a kanban worker's turn, nor a turn that did not complete or that
ended in a silence marker.
"""

import json
import logging
import math
import queue
import re
import threading
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from hermes_plugin import Plugin
from hermes_plugin.hooks import (
    ApprovalRequest,
    Client,
    ModelRequest,
    QuestionClose,
    QuestionOpen,
    SessionEnd,
    StreamStart,
    ToolAfter,
    ToolStart,
    TurnEnd,
    TurnStart,
)

from . import activity, bridge, continuation, pairing, privacy
from .profile import Profile

log = logging.getLogger(__name__)
REQUEST_TIMEOUT_SECONDS = 15
USER_AGENT = f"hermes-mobile-app-connector/{bridge.VERSION}"
MAX_MESSAGE_LENGTH = 1500
NATIVELY_NOTIFYING = frozenset({
    "telegram", "discord", "slack", "whatsapp", "signal", "matrix", "mattermost", "teams", "sms", "email", "dingtalk",
    "feishu", "wecom", "weixin", "bluebubbles", "qqbot", "line", "ntfy"})
OWN_SURFACES = frozenset({"", "ios", "android", "gui", "web", "desktop", "cli", "tui", "local"})
UNATTENDED_SOURCES = frozenset({"kanban", "oneshot", "cron", "batch"})
WEBHOOK_SURFACES = frozenset({"webhook", "msgraph_webhook"})
SURFACE_NAMES = {"whatsapp": "WhatsApp", "imessage": "iMessage", "bluebubbles": "iMessage", "ios": "iOS"}
SILENCE_MARKERS = frozenset({"[SILENT]", "SILENT", "NO_REPLY", "NO REPLY"})
PROSE_KINDS = frozenset({"reply", "delivery"})
# Clients a person reads at a computer (main's _COMPUTER_CLIENT_KINDS), and how recently their input counts as
# someone being there unless `platforms.push` sets `active_seconds`.
COMPUTER_KINDS = frozenset({"desktop", "webapp"})
DEFAULT_ACTIVE_SECONDS = 300.0
# The turns Hermes starts itself whose reply may read as a Desktop reply (main's _RELABELLED_TURN_ORIGINS): any
# other origin, a value a newer Hermes adds included, keeps the push as it is.
RELABELLED_ORIGINS = frozenset({"delegation_result", "process_notification"})

_MD_FENCE = re.compile(r"^\s*(```|~~~)")
_MD_RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_MD_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+")
_MD_QUOTE = re.compile(r"^\s{0,3}>\s?")
_MD_BULLET = re.compile(r"^(\s*)[-*+]\s+")
_MD_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_MD_STRONG = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_MD_EMPHASIS = re.compile(
    r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])|(?<![\w_])_(?=\S)([^_\n]+?)(?<=\S)_(?![\w_])")
_MD_STRIKE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")
_MD_CODE = re.compile(r"`([^`\n]+)`")


def plain_text(text: str) -> str:
    """*text* without markdown syntax, keeping its words and line structure (main's `_plain_notification_text`)."""
    lines: list[str] = []
    for raw in str(text or "").splitlines():
        if _MD_FENCE.match(raw) or _MD_RULE.match(raw):
            continue
        line = _MD_HEADING.sub("", raw)
        line = _MD_QUOTE.sub("", line)
        line = _MD_BULLET.sub(lambda m: m.group(1) + "• ", line)
        line = _MD_IMAGE.sub(lambda m: m.group(1), line)
        line = _MD_LINK.sub(lambda m: m.group(1), line)
        line = _MD_CODE.sub(lambda m: m.group(1), line)
        line = _MD_STRONG.sub(lambda m: m.group(2), line)
        line = _MD_STRIKE.sub(lambda m: m.group(1), line)
        line = _MD_EMPHASIS.sub(lambda m: m.group(1) or m.group(2), line)
        if line.strip() or (lines and lines[-1]):
            lines.append(line.rstrip())
    return "\n".join(lines).strip()


# --- delivery ----------------------------------------------------------------------------------------


class Deliveries:
    """One daemon thread POSTing queued notifications (at most 64 waiting; the oldest is dropped)."""

    def __init__(self) -> None:
        self._queue: queue.Queue[tuple[str, str, Path, dict] | None] = queue.Queue(maxsize=64)   # None: stop
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None

    def put(self, profile: Profile, payload: dict) -> None:
        relay_url, install_key = pairing.relay_settings(profile, extra=pairing.configured_extra(profile))
        if not relay_url or not install_key:
            return
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._drain, daemon=True, name="hermes-push-delivery")
                self._worker.start()
            if self._queue.full():
                try:
                    self._queue.get_nowait()
                    self._queue.task_done()
                    log.warning("Push delivery queue full; dropped oldest notification")
                except queue.Empty:
                    pass
            self._queue.put_nowait((relay_url, install_key, profile.path, payload))

    def flush(self, timeout: float) -> None:
        """Wait up to *timeout* seconds for the queued notifications to go out (a process that ends right after a
        turn, a one-shot or the server stopping, would otherwise drop its last one with the daemon thread)."""
        done = threading.Event()
        waiter = threading.Thread(target=lambda: (self._queue.join(), done.set()), daemon=True)
        waiter.start()
        done.wait(timeout)

    def close(self, timeout: float) -> None:
        """Send what is queued (up to *timeout* seconds), then stop the worker; a later notification starts one."""
        self.flush(timeout)
        with self._lock:
            worker, self._worker = self._worker, None
            if worker is None or not worker.is_alive():
                return
            try:
                self._queue.put_nowait(None)
            except queue.Full:   # still sending after *timeout*: the daemon worker ends with the process
                return
        worker.join(timeout)

    def _drain(self) -> None:
        while (item := self._queue.get()) is not None:
            relay_url, install_key, home, payload = item
            kind = payload.get("kind") or "delivery"
            try:
                status, response = post(relay_url, install_key, home, payload)
                if failure(status, response):
                    log.warning("Push relay could not deliver a %s notification: HTTP %s %s", kind, status,
                                response[:200])
                else:
                    log.info("Push relay accepted a %s notification: HTTP %s", kind, status)
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    log.info("Push relay has no device paired with this install; dropped a %s notification", kind)
                else:
                    log.warning("Push relay rejected a %s notification: HTTP %s", kind, error.code)
            except (OSError, ValueError):
                log.exception("Push relay delivery failed")
            finally:
                self._queue.task_done()
        self._queue.task_done()


def sealed(payload: dict, install_key: str, home: Path) -> dict:
    if payload.get("kind") in PROSE_KINDS and isinstance(payload.get("body"), str):
        payload = {**payload, "body": plain_text(payload["body"])}
    try:
        return privacy.protect(payload, install_key, home)
    except (OSError, ValueError, TypeError):
        return {"title": "Hermes Agent", "body": "New activity. Open Hermes Agent to view.", "kind": "delivery",
                "hermes": {"private_preview_unavailable": True}}


def post(relay_url: str, install_key: str, home: Path, payload: dict) -> tuple[int, str]:
    request = urllib.request.Request(
        f"{relay_url}/notify", data=json.dumps(sealed(payload, install_key, home)).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {install_key}", "Content-Type": "application/json",
                 "User-Agent": USER_AGENT})
    with pairing.open_relay_request(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        return response.status, response.read().decode("utf-8", "replace")[:500]


def failure(status: int, response: str) -> str:
    """Why a /notify answer is a failed send; "" when it went out or the relay held it back on purpose."""
    if status != 200:
        return f"HTTP {status}: {response}"
    try:
        result = json.loads(response)
    except ValueError:
        return ""
    return f"delivery failed: {response}" if isinstance(result, dict) and result.get("status") == "failed" else ""


DELIVERIES = Deliveries()


@dataclass(frozen=True, slots=True)
class Activation:
    """What the plugin keeps in one process (`plugin.state`): its follow-up replies and its Live Activity reporter."""

    followups: continuation.Followups
    tracker: activity.Tracker
    warned: threading.Event = field(default_factory=threading.Event)   # an unusable `active_seconds`, said once


def setup(plugin: Plugin) -> Activation:
    """The activation's state; at close the reporter says idle, timers stop, queued notifications get 5 s."""
    state = Activation(continuation.Followups(plugin), activity.Tracker(user_agent=USER_AGENT))
    plugin.on_close(state.followups.close)
    plugin.on_close(state.tracker.unload)
    plugin.on_close(lambda: DELIVERIES.close(5.0))
    return state


def activation(plugin: Plugin) -> Activation | None:
    """What `setup` made in this process (None before it ran)."""
    state = plugin.state
    return state if isinstance(state, Activation) else None


def followups(plugin: Plugin) -> continuation.Followups | None:
    state = activation(plugin)
    return state.followups if state is not None else None


def can_deliver_followup(plugin: Plugin) -> bool:
    """main's rule: a follow-up is promised only when a push could carry it (the relay settings resolve)."""
    profile = Profile(plugin)
    relay_url, install_key = pairing.relay_settings(profile, extra=pairing.configured_extra(profile))
    return bool(relay_url and install_key)


# --- what notifies -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Turn:
    """A running turn as turn.start saw it: its surface, the session's creation label, what its person asked (main's
    `user_task`) and an id of its own (main's turn id: a later turn in the session is another)."""

    platform: str
    source: str
    task: str
    id: str


class Turns:
    """The running turns by session (turn.start), read back later in the turn: the reply's notification, a device
    request's follow-up, the Live Activity."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._turns: dict[str, Turn] = {}

    def started(self, session_id: str, turn: Turn) -> None:
        with self._lock:
            self._turns.pop(session_id, None)
            self._turns[session_id] = turn
            while len(self._turns) > 256:
                self._turns.pop(next(iter(self._turns)))

    def get(self, session_id: str) -> Turn | None:
        with self._lock:
            return self._turns.get(session_id)

    def platform(self, session_id: str) -> str:
        turn = self.get(session_id)
        return turn.platform if turn else ""

    def task(self, session_id: str) -> str:
        turn = self.get(session_id)
        return turn.task if turn else ""


TURNS = Turns()


def surface_label(platform: str) -> str:
    key = platform.strip().lower()
    return "" if key in OWN_SURFACES else SURFACE_NAMES.get(key) or key.replace("_", " ").title()


def notifies(plugin: Plugin, platform: str) -> bool:
    if platform in OWN_SURFACES or platform == "subagent":
        return True
    allowed = plugin.secret("HERMES_MOBILE_PUSH_HOOK_PLATFORMS") or ""
    if allowed:
        return platform in {p.strip().lower() for p in allowed.split(",") if p.strip()}
    return platform not in NATIVELY_NOTIFYING


def deliverable(body: str) -> str:
    """*body* as a chat reply is delivered: "" when it is only a silence marker, else without a marker closing it
    on its own line."""
    text = body.strip()
    if " ".join(text.upper().split()) in SILENCE_MARKERS:
        return ""
    lines = text.splitlines()
    if len(lines) > 1 and " ".join(lines[-1].strip().upper().split()) in SILENCE_MARKERS:
        return "\n".join(lines[:-1]).strip()
    return text


def origin(plugin: Plugin, session_id: str, source: str) -> dict:
    out: dict = {"profile": plugin.profile}
    if source and source != "local":
        out["source"] = source
    if session_id:
        out["session_id"] = session_id
    if source == "subagent" or session_id.startswith("subagent_"):
        out["is_subagent"] = True
    return out


def turn_started(event: TurnStart, plugin: Plugin) -> None:
    facts = plugin.sessions.get(event.session_id)
    TURNS.started(event.session_id, Turn((event.platform or "").strip().lower(), (facts.source if facts else "") or "",
                                         event.message, uuid.uuid4().hex))


def turn_ended(event: TurnEnd, plugin: Plugin) -> None:
    """The turn leaves the Live Activity; a completed turn's reply notifies, on a surface that notifies."""
    if (state := activation(plugin)) is not None:
        turn = TURNS.get(event.session_id)
        state.tracker.end(event.session_id, turn.id if turn else "")
    if event.reason != "answer" or not event.reply.strip():
        return
    platform = TURNS.platform(event.session_id)
    facts = plugin.sessions.get(event.session_id)
    source = (facts.source if facts else "") or platform
    if platform in UNATTENDED_SOURCES or source in UNATTENDED_SOURCES or event.session_id.startswith("kanban_"):
        return
    if not notifies(plugin, platform):
        return
    body = deliverable(event.reply)
    if not body:
        return
    surface = surface_label(platform)
    hermes = {**origin(plugin, event.session_id, platform), "kind": "agent_end", "session_id": event.session_id,
              "platform": platform, "turn_id": str(event.turn)}
    present = event.present
    settings = Profile(plugin).push_config() if present is not None else {}

    def someone_at_a_computer() -> bool:
        seconds = _active_seconds(settings, plugin)
        return any(_at_computer(client, seconds) for client in present or ())

    # main's _present_for_unattributed_turn: the reply to a turn Hermes started itself (a background delegation's
    # result, a background process's notice) on one of Hermes' own surfaces reads as a Desktop reply while the
    # person is at a computer, so each device's choice for Desktop replies applies to it too.
    unattributed = (present is not None and not event.client and bool(platform) and platform in OWN_SURFACES
                    and event.origin in RELABELLED_ORIGINS and someone_at_a_computer())
    if event.client in COMPUTER_KINDS or unattributed:
        hermes["source"] = "desktop"   # main labels a reply by the client that sent its turn first
    if unattributed:
        hermes["desktop_active"] = True
    elif present is not None and hermes.get("source") == "desktop":
        # The relay reads it on a Desktop reply only; a host that cannot say who is where adds nothing.
        anyone = someone_at_a_computer()
        hermes["desktop_active"] = event.client in COMPUTER_KINDS and anyone
    if hermes.get("desktop_active") is True and _quiet_while_active(settings):
        return   # the person is at the computer: the reply is not pushed at all
    DELIVERIES.put(Profile(plugin), {
        "title": "Hermes", **({"subtitle": surface} if surface else {}), "body": body[:MAX_MESSAGE_LENGTH],
        "kind": "reply", "thread_id": event.session_id, "hermes": hermes})


def _at_computer(client: Client, active_seconds: float) -> bool:
    """main's _active_at_computer: a Desktop or Webapp whose person gave input less than *active_seconds* ago and
    that can get their attention itself (or never said it cannot)."""
    idle = client.idle_seconds
    return (client.kind in COMPUTER_KINDS and idle is not None and 0 <= idle < active_seconds
            and client.can_alert is not False)


def _active_seconds(settings: dict, plugin: Plugin) -> float:
    """`platforms.push` `active_seconds`: a positive number of seconds, else 300 (an unusable value is said once per
    profile, never the value itself: whatever was typed there could be anything)."""
    value = settings.get("active_seconds")
    if value is None:
        return DEFAULT_ACTIVE_SECONDS
    seconds = _number(value)
    if seconds is not None and math.isfinite(seconds) and seconds > 0:
        return seconds
    state = activation(plugin)
    if state is not None and not state.warned.is_set():
        state.warned.set()
        plugin.log.warning("The push platform's active_seconds for Hermes home %s is not a positive number of "
                           "seconds; using %d", plugin.home, DEFAULT_ACTIVE_SECONDS)
    return DEFAULT_ACTIVE_SECONDS


def _number(value: object) -> float | None:
    """*value* as a float, None when it is a boolean or no number (an integer too big for a float included)."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        return float(value)
    except (ValueError, OverflowError):
        return None


def _quiet_while_active(settings: dict) -> bool:
    """`platforms.push` `quiet_while_active`: a reply the person is at the computer to see is not pushed at all."""
    value = settings.get("quiet_while_active")
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "on", "1"}
    return value is True or (type(value) is int and value == 1)


def _excerpt(value: str, limit: int) -> str:
    text = value.strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def approval_requested(event: ApprovalRequest, plugin: Plugin) -> None:
    """The agent stopped to ask a person to approve a command."""
    description = plugin.redact(event.description.strip())
    command = plugin.redact(event.command.strip())
    if description and command and description != command:
        body = "Reason: " + _excerpt(description, 170) + "\nCommand: " + _excerpt(command, 370)
    else:
        body = _excerpt(command or description or "The agent is waiting for approval.", 580)
    platform = TURNS.platform(event.session_id)
    payload = {"title": "Approval needed", "subtitle": "Waiting on you", "body": body, "kind": "approval",
               "hermes": {**origin(plugin, event.session_id, platform), "kind": "approval", "session_key": "",
                          "request_id": event.request_id}}
    if event.session_id:
        payload["thread_id"] = event.session_id
    DELIVERIES.put(Profile(plugin), payload)


# What a prompt is called on the lock screen and the `kind` the app reads (main's _HUMAN_REQUESTS): by the
# question's kind, and a secret's by what it asks for. A browser login's password is asked right after its sign-in
# name, where main's one save-login card asked both: the person was pinged for the name, so not again.
QUESTION_TITLES = {"clarify": ("clarify", "Question"), "credential": ("secret", "Secret needed"),
                   "sudo": ("sudo", "Password needed"), "one_time_code": ("input", "Input needed"),
                   "save_login": ("input", "Input needed")}
# main's "local" sessions: the terminal's, the terminal UI's and the desktop's, which its gateway serves and whose
# prompts it reports (`on_session_prompt`). A messaging platform's question is asked where the person already is.
ASKS_THE_PHONE = frozenset({"cli", "tui", "desktop"})


def question_opened(event: QuestionOpen, plugin: Plugin) -> None:
    """A question or a secret prompt in one of Hermes' own sessions (main: `on_session_prompt` for a `local` session,
    sent as `_server_request_payload`). An approval notifies from `approval.request`. Text is redacted as main's
    gateway redacts a prompt's params."""
    if (state := activation(plugin)) is not None:
        state.tracker.attention(event.session_id, True)
    named = QUESTION_TITLES.get(event.purpose if event.kind == "secret" else event.kind)
    platform = TURNS.platform(event.session_id)
    if named is None or platform not in ASKS_THE_PHONE:
        return
    kind, title = named
    answer: dict[str, str] = {}
    site = event.site.strip()
    match event.kind, event.purpose:
        case "clarify", _:
            body, answer = _question_body(event, plugin)
        case _, "one_time_code":
            body = f"Hermes needs a one-time code for {site}." if site else "Hermes needs a one-time code."
        case _, "save_login":
            body = f"Save a login for {site}?" if site else "Save a login?"
        case _, "sudo":
            body = "Hermes needs your administrator password to continue."
            if command := event.command.strip():
                body += "\nCommand: " + _excerpt(plugin.redact(command), 400)
        case _:
            body = plugin.redact(event.prompt.strip()) or event.name.strip() or "Hermes needs a secret to continue."
    payload = {"title": title, "subtitle": "Waiting on you", "body": _excerpt(body, 600), "kind": kind,
               "hermes": {**origin(plugin, event.session_id, platform), "kind": kind, **answer,
                          "request_id": event.question_id}}
    if event.session_id:
        payload["thread_id"] = event.session_id
    DELIVERIES.put(Profile(plugin), payload)


def _question_body(event: QuestionOpen, plugin: Plugin) -> tuple[str, dict[str, str]]:
    """main's `_question_preview` of a clarify batch: the first question with its options and whether several may be
    chosen, and the metadata that lets the app answer that question by typing."""
    if not event.questions:
        return "Open Hermes Agent to review the question.", {}
    first = event.questions[0]
    if not first.id.strip():
        return "Open Hermes Agent to review these questions.", {}
    text = plugin.redact(first.question.strip())
    if not text:
        return "Open Hermes Agent to review the question.", {}
    body = _excerpt(text, 400)
    if first.choices:
        body += "\nOptions: " + _excerpt(", ".join(plugin.redact(c) for c in first.choices), 140)
    if first.multi_select:
        body += "\nYou can choose more than one."
    return body, {"question_id": first.id, "answer_mode": "text"}


# --- the Live Activity (activity.py): which turn is where, from the conversation's own hooks -------------------


def model_requested(event: ModelRequest, plugin: Plugin) -> None:
    """A model call of a watched turn starts (main's pre_api_request): the turn is on the activity, thinking."""
    turn, state = TURNS.get(event.session_id), activation(plugin)
    if event.purpose != "main" or turn is None or state is None:
        return
    if not turn.source and (facts := plugin.sessions.get(event.session_id)) is not None and facts.source:
        # The conversation is stored by its first model call, not always by turn.start (a one-shot run).
        turn = replace(turn, source=facts.source)
        TURNS.started(event.session_id, turn)
    if not activity.counts(event.session_id, turn.platform, turn.source, natively_notifying=NATIVELY_NOTIFYING):
        return
    profile = Profile(plugin)
    relay = pairing.relay_settings(profile, extra=pairing.configured_extra(profile))
    state.tracker.begin(event.session_id, profile=plugin.profile, relay=relay, turn_id=turn.id)


def tool_started(event: ToolStart, plugin: Plugin) -> None:
    """The turn uses a tool (main's observer on_tool_start)."""
    if (state := activation(plugin)) is not None and (turn := TURNS.get(event.session_id)) is not None:
        state.tracker.tool_started(event.session_id, turn.id)


def tool_finished(event: ToolAfter, plugin: Plugin) -> None:
    """Observes only: the result is kept as it is."""
    if (state := activation(plugin)) is not None and (turn := TURNS.get(event.session_id)) is not None:
        state.tracker.tool_finished(event.session_id, turn.id)


def stream_started(event: StreamStart, plugin: Plugin) -> None:
    """The shown reply starts streaming (main's on_stream_start): the agent is writing."""
    if (state := activation(plugin)) is not None and (turn := TURNS.get(event.session_id)) is not None:
        state.tracker.writing(event.session_id, turn.id)


def question_closed(event: QuestionClose, plugin: Plugin) -> None:
    if (state := activation(plugin)) is not None:
        state.tracker.attention(event.session_id, False)


def session_ended(event: SessionEnd, plugin: Plugin) -> None:
    if (state := activation(plugin)) is not None:
        state.tracker.end(event.session_id)
