"""Where a run's result goes: a job's `deliver` text resolved to chat targets, and the text sent.

Resolution is `main`'s (`cron/scheduler_delivery.py:_resolve_single_delivery_target`), as a pure
function of the job and the home channels the host knows:

- `local` (or nothing): no target; the output file is the result;
- `origin`: the chat the job was created from, else the first home channel in `main`'s order;
- `<platform>:<chat>[:<thread>]`: that chat;
- `<platform>`: that platform's home channel, or the origin chat when the origin is on it;
- `all`: every platform with a home channel.

Sending is the host's (`Courier`: the gateway, which holds the platforms' connections). A run with
no courier has nowhere to send; its outcome says so and the output file keeps the text.
"""
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from hermes.cron.ledger import Delivery
from hermes.cron.record import Job, Origin

# `main`'s `_HOME_TARGET_PRIORITY`; other platforms follow by name.
HOME_ORDER = ("matrix", "telegram", "discord", "slack", "signal", "mattermost", "sms", "email", "dingtalk",
              "feishu", "wecom", "weixin", "bluebubbles", "qqbot", "whatsapp", "whatsapp_cloud")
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


class Courier(Protocol):
    """What the host that holds the platform connections offers cron."""

    def homes(self) -> Mapping[str, Target]:
        """Each connected platform's home channel."""
        ...

    def send(self, target: Target, text: str) -> Sent:
        """Write *text* to the chat; blocks until the platform answered or the send gave up."""
        ...


def _home_order(homes: Mapping[str, Target]) -> list[str]:
    return [p for p in HOME_ORDER if p in homes] + sorted(p for p in homes if p not in HOME_ORDER)


def _one(token: str, origin: Origin | None, homes: Mapping[str, Target]) -> list[Target] | str:
    if token == "local":
        return []
    if token == "origin":
        if origin is not None:
            return [_target(origin)]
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
        return [_target(origin)]
    return f"delivery target '{token}' skipped: {platform} has no home channel"


def _target(origin: Origin) -> Target:
    return Target(origin.platform, origin.chat_id, origin.thread_id)


def resolve(job: Job, homes: Mapping[str, Target], *, for_failure: bool = False) -> tuple[list[Target], list[str]]:
    """The chats the job's result goes to, de-duplicated in order, and why any token was skipped.
    A failure notice goes to `failure_deliver` when the job sets one."""
    found: list[Target] = []
    skipped: list[str] = []
    for token in job.delivery_tokens(failure=for_failure):
        got = _one(token, job.origin, homes)
        if isinstance(got, str):
            skipped.append(got)
            continue
        found += [t for t in got if t not in found]
    return found, skipped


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


def wrap(job: Job, text: str, config_wrap: bool) -> str:
    """`main`'s header and footer around a delivered result, unless the job or `cron.wrap_response`
    turns it off."""
    if not (job.wrap_response if job.wrap_response is not None else config_wrap):
        return text
    return (f"Cronjob Response: {job.name}\n(job_id: {job.id})\n-------------\n\n{text}\n\n"
            f"To stop or manage this job, send me a new message (e.g. \"stop reminder {job.name}\").")


def send_all(courier: Courier | None, targets: list[Target], text: str) -> tuple[Delivery, list[str]]:
    """Send to each target; the ledger's outcome (`failed` if any send failed) and the errors."""
    if not targets:
        return Delivery.NOT_CONFIGURED, []
    if courier is None:
        return Delivery.FAILED, ["no gateway is running to deliver to chat platforms"]
    errors: list[str] = []
    for target in targets:
        try:
            sent = courier.send(target, text)
        except Exception as error:  # one platform's failure must not stop the others
            sent = Sent(False, f"{type(error).__name__}: {error}")
        if not sent.ok:
            errors.append(f"{target.platform}:{target.chat_id}: {sent.error or 'send failed'}")
    return (Delivery.FAILED if errors else Delivery.DELIVERED), errors
