"""Where a run's result goes: a job's `deliver` text resolved to chat targets, and the text sent.

Resolution is `main`'s (`cron/scheduler_delivery.py:_resolve_single_delivery_target`), as a pure
function of the job and the home channels the host knows:

- `local` (or nothing): no target; the output file is the result;
- `origin`: the chat the job was created from, else the first home channel in `main`'s order;
- `<platform>:<chat>[:<thread>]`: that chat;
- `<platform>`: that platform's home channel, or the origin chat when the origin is on it;
- `all`: every platform with a home channel;
- `bot-chat` / `bot-chat:<profile>`: the canonical Bot Chat of this profile or of a named one on this
  machine (`main`'s `parse_bot_chat_deliver_token`), as a message its agent answers; never part of `all`;
- `inbox`: this run's own session, filed into the profile's Inbox;
- `room:<id>[@<profile>]`: one message in a group chat (`main`'s `scheduler_delivery_room.py`).

The last three are not chats: the courier hands them to their own lanes, with the `Report` (the
run's identity and its unwrapped output) instead of the wrapped chat text.

Sending is the host's (`Courier`: the gateway, which holds the platforms' connections). A run with
no courier has nowhere to send; its outcome says so and the output file keeps the text.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from hermes.cron.ledger import Delivery

# `main`'s `_HOME_TARGET_PRIORITY`; other platforms follow by name.
HOME_ORDER = ("matrix", "telegram", "discord", "slack", "signal", "mattermost", "sms", "email", "dingtalk",
              "feishu", "wecom", "weixin", "bluebubbles", "qqbot", "whatsapp", "whatsapp_cloud")
BOT_CHAT, INBOX, ROOM = "bot-chat", "inbox", "room"
_ROOM_ADDRESS = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*(?:@[A-Za-z0-9_-]+)?")
_SILENT = frozenset({"[silent]", "silent", "no_reply", "no reply"})
_WRAPPING = re.compile(r"^[`*_~\s]+|[`*_~\s]+$")


@dataclass(frozen=True, slots=True)
class Target:
    platform: str
    chat_id: str
    thread_id: str | None = None


@dataclass(frozen=True, slots=True)
class Sent:
    ok: bool
    error: str | None = None


@dataclass(frozen=True, slots=True)
class Report:
    """What a run hands a target that is not a chat (`BOT_CHAT`, `INBOX`, `ROOM`): who it is, and its
    output before the chat wrapper. *execution* and *target* make each delivery's identity, so a
    repeated one is recognised; *session* is the run's own conversation (the Inbox files it)."""

    job_id: str
    job_name: str
    execution: str | None
    session: str | None
    output: str
    failure: bool = False


class Courier(Protocol):
    """What the host that holds the platform connections offers cron."""

    def homes(self) -> Mapping[str, Target]:
        """Each connected platform's home channel."""
        ...

    def send(self, target: Target, text: str, report: Report) -> Sent:
        """Write *text* to the chat (a lane target gets *report*); blocks until it was taken or the
        send gave up."""
        ...


def _origin(record: Mapping[str, Any]) -> Target | None:
    origin = record.get("origin")
    if not isinstance(origin, dict) or not origin.get("platform") or origin.get("chat_id") in (None, ""):
        return None
    if origin["platform"] == "api_server":   # `main`: an API-created origin cannot be pushed to
        return None
    thread = origin.get("thread_id")
    return Target(str(origin["platform"]), str(origin["chat_id"]), None if thread in (None, "") else str(thread))


def _home_order(homes: Mapping[str, Target]) -> list[str]:
    return [p for p in HOME_ORDER if p in homes] + sorted(p for p in homes if p not in HOME_ORDER)


def tokens(deliver: object) -> list[str]:
    """The comma-separated tokens of a `deliver` value (a list is flattened; nothing means `local`)."""
    if isinstance(deliver, list):
        deliver = ",".join(str(d) for d in deliver if d)
    text = str(deliver or "").strip()
    return [t.strip() for t in text.split(",") if t.strip()] or ["local"]


def _one(token: str, origin: Target | None, homes: Mapping[str, Target]) -> list[Target] | str:
    if token == "local":
        return []
    lane = _lane(token)
    if lane is not None:
        return lane
    if token == "origin":
        if origin is not None:
            return [origin]
        order = _home_order(homes)
        return [homes[order[0]]] if order else []
    if token == "all":
        return [homes[p] for p in _home_order(homes)]
    if ":" in token:
        platform, rest = token.split(":", 1)
        chat, _, thread = rest.partition(":")
        if not chat:
            return f"delivery target '{token}' skipped: no chat id"
        if not thread and origin is not None and origin.platform == platform.lower() and origin.chat_id == chat \
                and platform.lower() in ("telegram", "slack"):
            thread = origin.thread_id or ""
        return [Target(platform.lower(), chat, thread or None)]
    platform = token.lower()
    if platform in homes:
        return [homes[platform]]
    if origin is not None and origin.platform == platform:
        return [origin]
    return f"delivery target '{token}' skipped: {platform} has no home channel"


def _lane(token: str) -> list[Target] | str | None:
    """A token naming a target that is not a chat; None for any other token. Matched before the
    `<platform>:<chat>` split, so a profile name is never read as a chat id."""
    lowered = token.lower()
    if lowered == INBOX:
        return [Target(INBOX, "")]
    if lowered == BOT_CHAT or lowered.startswith(BOT_CHAT + ":"):
        name = token[len(BOT_CHAT) + 1:].strip().lower() if ":" in token else ""
        return [Target(BOT_CHAT, name)]
    if lowered.startswith(ROOM + ":"):
        address = token[len(ROOM) + 1:].strip()
        if not _ROOM_ADDRESS.fullmatch(address):
            return f"delivery target '{token}' skipped: malformed room target (expected room:<room_id>[@<profile>])"
        return [Target(ROOM, address)]
    return None


def resolve(record: Mapping[str, Any], homes: Mapping[str, Target], *, for_failure: bool = False
            ) -> tuple[list[Target], list[str]]:
    """The chats the job's result goes to, de-duplicated in order, and why any token was skipped.
    A failure notice goes to `failure_deliver` when the job sets one."""
    value = record.get("failure_deliver") if for_failure and record.get("failure_deliver") else record.get("deliver")
    if not value:
        value = "origin" if _origin(record) is not None else "local"
    origin = _origin(record)
    found: list[Target] = []
    skipped: list[str] = []
    for token in tokens(value):
        got = _one(token, origin, homes)
        if isinstance(got, str):
            skipped.append(got)
            continue
        found += [t for t in got if t not in found]
    return found, skipped


def wants_delivery(record: Mapping[str, Any]) -> bool:
    return tokens(record.get("deliver") or ("origin" if _origin(record) else "local")) != ["local"]


def silent(text: str) -> bool:
    """The run meant to say nothing (CRON-11): the whole reply is a silence marker (`[SILENT]`,
    `SILENT`, `NO_REPLY`, `NO REPLY`, any case, code or emphasis around it), or a one-line reply
    opens with `[SILENT]` (`[SILENT] no changes`). A reply with more lines is a report and is
    delivered: `main` also hid a report whose first or last line was a marker (`ALERT: disk full`
    / `Silent`), the bug class's counterexample."""
    stripped = text.strip()
    if not stripped:
        return False
    if _WRAPPING.sub("", stripped).lower() in _SILENT:
        return True
    return len(stripped.splitlines()) == 1 and _WRAPPING.sub("", stripped).upper().startswith("[SILENT]")


def wrap(record: Mapping[str, Any], text: str, config_wrap: bool) -> str:
    """`main`'s header and footer around a delivered result, unless the job or `cron.wrap_response`
    turns it off."""
    wanted = record.get("wrap_response")
    if not (wanted if isinstance(wanted, bool) else config_wrap):
        return text
    name = record.get("name") or record.get("id")
    return (f"Cronjob Response: {name}\n(job_id: {record.get('id', '')})\n-------------\n\n{text}\n\n"
            f"To stop or manage this job, send me a new message (e.g. \"stop reminder {name}\").")


def send_all(courier: Courier | None, targets: list[Target], text: str, report: Report) -> tuple[Delivery, list[str]]:
    """Send to each target; the ledger's outcome (`failed` if any send failed) and the errors."""
    if not targets:
        return Delivery.NOT_CONFIGURED, []
    if courier is None:
        return Delivery.FAILED, ["no gateway is running to deliver to chat platforms"]
    errors: list[str] = []
    for target in targets:
        try:
            sent = courier.send(target, text, report)
        except Exception as error:  # one platform's failure must not stop the others
            sent = Sent(False, f"{type(error).__name__}: {error}")
        if not sent.ok:
            where = f"{target.platform}:{target.chat_id}" if target.chat_id else target.platform
            errors.append(f"{where}: {sent.error or 'send failed'}")
    return (Delivery.FAILED if errors else Delivery.DELIVERED), errors
