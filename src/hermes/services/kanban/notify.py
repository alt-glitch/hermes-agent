"""`hermes kanban notify-subscribe|notify-list|notify-unsubscribe`: which chats hear of a task's terminal events
(the gateway's notifier reads these rows; `/kanban subscribe` in a chat writes them). `main`'s screens.

Without `--thread-id` the thread is inferred so a task dispatched from a topic pings that topic, not the chat's
root lane (`main` #87281): the caller's own session thread when the target is the caller's chat, else the thread
of this task's existing subscription to that chat. A subscription made from the caller's own chat is keyed to
the caller as recipient when no `--user-id` was given (`main` #147522: a group wake must reach the asker's
session).
"""

import json
import sys
import time
from collections.abc import Mapping
from dataclasses import fields

from hermes.core.units import epoch_seconds
from hermes.services.kanban import Invocation, _request
from hermes.services.kanban.verbs import Board, Flags, _id, _run
from hermes.store.kanban_details import Recipient, Scalar, Subscription, subscriptions
from hermes.store.kanban_writes import Chat, subscribe, unsubscribe


def _session(environ: Mapping[str, str], name: str) -> str:
    return environ.get(f"HERMES_SESSION_{name}", "")


def _own_chat(environ: Mapping[str, str], platform: str, chat: str) -> bool:
    return _session(environ, "PLATFORM").lower() == platform.lower() and _session(environ, "CHAT_ID") == chat


def _chat_threads(found: list[Subscription], platform: str, chat: str) -> list[str]:
    """This task's subscriptions to the target chat, by thread ("" = the root lane)."""
    return [s.thread_id for s in found if s.platform.lower() == platform.lower() and s.chat_id == chat]


def _subscribe_thread(board: Board, flags: Flags, environ: Mapping[str, str]) -> str:
    given = flags.text("thread_id")
    if given is not None:
        return given
    platform, chat, task = flags.text("platform") or "", flags.text("chat_id") or "", flags.text("task_id") or ""
    if _own_chat(environ, platform, chat) and (thread := _session(environ, "THREAD_ID")):
        print(f"(no --thread-id given; using this session's thread_id={thread})", file=sys.stderr)
        return thread
    threads = sorted(t for t in _chat_threads(subscriptions(board.store, _id(task)), platform, chat) if t)
    if threads:
        others = f" (others: {', '.join(threads[1:])}; pass --thread-id to choose)" if len(threads) > 1 else ""
        print(
            f"(no --thread-id given; inherited thread_id={threads[0]} from this task's existing"
            f" {platform}:{chat} subscription{others})",
            file=sys.stderr,
        )
        return threads[0]
    if platform.lower() == "telegram" and flags.text("chat_type") in (None, "dm"):
        print(
            "warning: no --thread-id given and none to infer; the completion ping will go to the chat's DM root,"
            " not a topic",
            file=sys.stderr,
        )
    return ""


def _recipient(flags: Flags, environ: Mapping[str, str], chat: Chat) -> Recipient:
    """The given ids; else the caller, when the target is exactly the caller's own chat and thread."""
    given = Recipient(flags.text("user_id"), flags.text("user_id_alt"))
    if given.user_id or given.user_id_alt:
        return given
    if not _own_chat(environ, chat.platform, chat.chat_id) or _session(environ, "THREAD_ID") != chat.thread_id:
        return given
    return Recipient(_session(environ, "USER_ID") or None, _session(environ, "USER_ID_ALT") or None)


def subscribe_command(ctx: Invocation) -> int:
    """`hermes kanban notify-subscribe`."""
    request = _request(ctx)

    def run(board: Board, flags: Flags) -> int:
        raw = flags.text("task_id") or ""
        task = _id(raw)
        if board.store.task(task) is None:
            print(f"no such task: {raw}", file=sys.stderr)
            return 1
        chat = Chat(
            flags.text("platform") or "", flags.text("chat_id") or "", _subscribe_thread(board, flags, ctx.environ)
        )
        anchors: dict[str, Scalar] = {
            key: value for key in ("parent_chat_id", "guild_id") if (value := flags.text(key))
        }
        subscribe(
            board.store.db,
            task,
            chat,
            epoch_seconds(time.time()),
            recipient=_recipient(flags, ctx.environ, chat),
            chat_type=flags.text("chat_type"),
            notifier_profile=flags.text("notifier_profile") or request.profile,
            mode=flags.text("delivery_mode"),
            metadata=anchors,
        )
        thread = f":{chat.thread_id}" if chat.thread_id else ""
        print(f"Subscribed {chat.platform}:{chat.chat_id}{thread} to {raw}")
        return 0

    return _run(request, run)


def as_json(sub: Subscription) -> dict[str, object]:
    """A subscription as `main`'s `--json` shows it: the row's columns in table order."""
    shown: dict[str, object] = {}
    for field in fields(sub):
        value = getattr(sub, field.name)
        if isinstance(value, Recipient):
            shown.update(user_id=value.user_id, user_id_alt=value.user_id_alt)
        else:
            shown[field.name] = value
    return shown


def list_command(ctx: Invocation) -> int:
    """`hermes kanban notify-list`."""

    def run(board: Board, flags: Flags) -> int:
        raw = flags.text("task_id")
        found = subscriptions(board.store, None if raw is None else _id(raw))
        if flags.flag("json"):
            print(json.dumps([as_json(s) for s in found], indent=2, ensure_ascii=False))
            return 0
        if not found:
            print("(no subscriptions)")
            return 0
        for sub in found:
            thread = f":{sub.thread_id}" if sub.thread_id else ""
            mode, kind = sub.delivery_mode or "notify", sub.chat_type or "dm"
            extras = "".join(
                (
                    f"  owner={sub.notifier_profile}" if sub.notifier_profile else "",
                    "" if kind == "dm" else f"  chat_type={kind}",
                    f"  user_id_alt={sub.recipient.user_id_alt}" if sub.recipient.user_id_alt else "",
                    "" if mode == "notify" else f"  mode={mode}",
                )
            )
            print(
                f"  {sub.task_id:10s}  {sub.platform}:{sub.chat_id}{thread}  (since event {sub.last_event_id}){extras}"
            )
        return 0

    return _run(_request(ctx), run)


def _unsubscribe_thread(board: Board, flags: Flags, environ: Mapping[str, str]) -> str:
    """Subscribe's inference run backwards, so the same arguments round-trip: a root-lane row first, else this
    session's thread, else the chat's only threaded row; several and no session match stay the root (a no-op)."""
    given = flags.text("thread_id")
    if given is not None:
        return given
    platform, chat = flags.text("platform") or "", flags.text("chat_id") or ""
    threads = _chat_threads(subscriptions(board.store, _id(flags.text("task_id") or "")), platform, chat)
    if "" in threads:
        return ""
    if _own_chat(environ, platform, chat) and (mine := _session(environ, "THREAD_ID")) in threads:
        return mine
    return threads[0] if len(threads) == 1 else ""


def unsubscribe_command(ctx: Invocation) -> int:
    """`hermes kanban notify-unsubscribe`."""

    def run(board: Board, flags: Flags) -> int:
        raw = flags.text("task_id") or ""
        chat = Chat(
            flags.text("platform") or "", flags.text("chat_id") or "", _unsubscribe_thread(board, flags, ctx.environ)
        )
        if not unsubscribe(board.store.db, _id(raw), chat, epoch_seconds(time.time())):
            print("(no such subscription)", file=sys.stderr)
            return 1
        print(f"Unsubscribed from {raw}")
        return 0

    return _run(_request(ctx), run)


__all__ = ["as_json", "list_command", "subscribe_command", "unsubscribe_command"]
