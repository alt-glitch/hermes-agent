"""Subscribe a chat to an individual card, list subscriptions, or remove one thread."""

import json
import sys
from dataclasses import asdict

from hermes.core.home import ProfileId
from hermes.core.ids import TaskId
from hermes.services.kanban.listing import Request
from hermes.services.kanban.verbs import Board, Flags, _err, _id, _now
from hermes.store.kanban_notifications import Subscriptions, Target


def _thread(request: Request, subs: Subscriptions, tid: TaskId, platform: str, chat: str, *, remove: bool) -> str:
    env = request.boards.environ
    supplied = request.args.thread_id
    if supplied is not None:
        return supplied
    same = (env.get("HERMES_SESSION_PLATFORM", "").lower(), env.get("HERMES_SESSION_CHAT_ID")) == (
        platform.lower(),
        chat,
    )
    current = env.get("HERMES_SESSION_THREAD_ID", "") if same else ""
    threads = sorted(
        s.target.thread_id
        for s in subs.subscriptions(tid)
        if s.target.platform.lower() == platform.lower() and s.target.chat_id == chat
    )
    if remove:
        if "" in threads:
            return ""
        return current if current in threads else threads[0] if len(threads) == 1 else ""
    if current:
        print(f"(no --thread-id given; using this session's thread_id={current})", file=sys.stderr)
        return current
    threads = [name for name in threads if name]
    if threads:
        others = f" (others: {', '.join(threads[1:])}; pass --thread-id to choose)" if len(threads) > 1 else ""
        print(
            f"(no --thread-id given; inherited thread_id={threads[0]} from this task's existing "
            f"{platform}:{chat} subscription{others})",
            file=sys.stderr,
        )
        return threads[0]
    return ""


def _list(subs: Subscriptions, flags: Flags) -> int:
    rows = subs.subscriptions(flags.text("task_id"))
    if flags.flag("json"):
        data = [
            dict(
                task_id=s.task_id,
                **asdict(s.target),
                created_at=s.created_at,
                last_event_id=s.last_event_id,
                last_ping_event_id=s.last_ping_event_id,
            )
            for s in rows
        ]
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0
    if not rows:
        print("(no subscriptions)")
    for sub in rows:
        target = sub.target
        suffix = f":{target.thread_id}" if target.thread_id else ""
        extras = f"  owner={target.notifier_profile}" if target.notifier_profile else ""
        if target.chat_type and target.chat_type != "dm":
            extras += f"  chat_type={target.chat_type}"
        if target.user_id_alt:
            extras += f"  user_id_alt={target.user_id_alt}"
        if target.delivery_mode and target.delivery_mode != "notify":
            extras += f"  mode={target.delivery_mode}"
        print(
            f"  {sub.task_id:10s}  {target.platform}:{target.chat_id}{suffix}  "
            f"(since event {sub.last_event_id}){extras}"
        )
    return 0


def command(request: Request, board: Board, flags: Flags) -> int:
    if board.writer.holder:
        return _err("kanban notification routing belongs to the orchestrator")
    subs = Subscriptions(board.store.db)
    if request.args.kanban_action == "notify-list":
        return _list(subs, flags)
    tid = _id(flags.text("task_id") or "")
    platform = flags.text("platform") or ""
    chat = flags.text("chat_id") or ""
    remove = request.args.kanban_action == "notify-unsubscribe"
    thread = _thread(request, subs, tid, platform, chat, remove=remove)
    if remove:
        if not subs.remove(tid, Target(platform, chat, thread)):
            return _err("(no such subscription)")
        print(f"Unsubscribed from {tid}")
        return 0
    metadata = {key: value for key in ("parent_chat_id", "guild_id") if (value := flags.text(key))}
    env = request.boards.environ
    origin = (
        env.get("HERMES_SESSION_PLATFORM"),
        env.get("HERMES_SESSION_CHAT_ID"),
        env.get("HERMES_SESSION_THREAD_ID", ""),
    )
    same = origin == (platform, chat, thread)
    try:
        target = Target(
            platform,
            chat,
            thread,
            user_id=flags.text("user_id") or (env.get("HERMES_SESSION_USER_ID", "") if same else ""),
            user_id_alt=flags.text("user_id_alt") or (env.get("HERMES_SESSION_USER_ID_ALT", "") if same else ""),
            chat_type=flags.text("chat_type"),
            notifier_profile=ProfileId.parse(flags.text("notifier_profile") or request.profile).name,
            delivery_mode=flags.text("delivery_mode"),
            delivery_metadata=metadata,
        )
        if not subs.add(tid, target, int(_now())):
            return _err(f"no such task: {tid}")
    except ValueError as error:
        return _err(f"kanban: {error}", 2)
    print(f"Subscribed {platform}:{chat}" + (f":{thread}" if thread else "") + f" to {tid}")
    return 0
