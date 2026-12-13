"""`/queue` and `/steer`: input for after the running turn, or for inside it.

`/queue <prompt>` waits for the next turn; a leading verb whose arguments fit (`list` or `clear`
alone, `edit N ...`, `rm N`, `move A B`) manages the waiting prompts instead, and anything else is
still a prompt (`/queue clear the logs`); `/queue add <prompt>` always queues."""

from collections.abc import Callable

from hermes.slash.dispatch import not_built
from hermes.slash.reply import Call, Effect, Host, Queued, Reply, Span, Tone, indent

_PREVIEW = 80


def _preview(text: str) -> str:
    return text[:_PREVIEW] + ("..." if len(text) > _PREVIEW else "")


def _index(token: str) -> int | None:
    """A 1-based position from one token; None for anything `int` would refuse (`²`, huge digit runs)."""
    if not token.isdigit():
        return None
    try:
        return int(token)
    except ValueError:
        return None


def queue(call: Call[Queued]) -> Reply:
    payload = call.args
    if not payload:
        return _list(call, "")
    verb, _, rest = payload.partition(" ")
    verb, rest = verb.lower(), rest.strip()
    if verb == "add":
        return _enqueue(call, rest) if rest else Reply.indented(call.host.strings("cli.queue.usage_add"))
    handler, takes_index = _VERBS.get(verb, (None, False))
    if handler is not None and (rest.split(None, 1)[0].isdigit() if takes_index and rest else not rest):
        return handler(call, rest)
    return _enqueue(call, payload)


def _enqueue(call: Call[Queued], text: str) -> Reply:
    payload = call.host.expand(text)
    key = "cli.queue.queued_next_turn" if call.host.busy else "cli.queue.queued"
    return Reply.indented(call.host.strings(key, preview=_preview(payload)), effect=Effect.QUEUE, payload=payload)


def _list(call: Call[Queued], rest: str) -> Reply:
    t, items = call.host.strings, list(call.host.queued)
    if not items:
        return Reply.indented(t("cli.queue.empty") + ("" if rest else "  " + t("cli.queue.usage")))
    lines = [indent(t("cli.queue.pending_header", count=len(items)))]
    lines += [(Span(f"    {number}. {_preview(item.replace(chr(10), ' '))}"),) for number, item in enumerate(items, 1)]
    return Reply(tuple(lines))


def _clear(call: Call[Queued], rest: str) -> Reply:
    items = call.host.queued
    count = len(items)
    items.clear()
    key = "cli.queue.cleared_one" if count == 1 else "cli.queue.cleared_other"
    return Reply.indented(call.host.strings(key, count=count))


def _remove(call: Call[Queued], rest: str) -> Reply:
    t, items = call.host.strings, call.host.queued
    words = rest.split()
    number = _index(words[0]) if len(words) == 1 else None
    if number is None:
        return Reply.indented(t("cli.queue.usage_remove"))
    if not 1 <= number <= len(items):
        return Reply.indented(t("cli.queue.item_not_found", index=number, size=len(items)))
    removed = items[number - 1]
    del items[number - 1]  # a deque has no pop(i)
    return Reply.indented(t("cli.queue.removed", index=number, preview=_preview(removed)))


def _edit(call: Call[Queued], rest: str) -> Reply:
    t, items = call.host.strings, call.host.queued
    words = rest.split(None, 1)
    number = _index(words[0]) if len(words) == 2 else None
    if number is None:
        return Reply.indented(t("cli.queue.usage_edit"))
    text = call.host.expand(words[1].strip())
    if not 1 <= number <= len(items) or items[number - 1] == text:
        return Reply.indented(t("cli.queue.item_not_found", index=number, size=len(items)))
    items[number - 1] = text
    return Reply.indented(t("cli.queue.updated", index=number, preview=_preview(text)))


def _move(call: Call[Queued], rest: str) -> Reply:
    t, items = call.host.strings, call.host.queued
    words = rest.split()
    source, target = (_index(words[0]), _index(words[1])) if len(words) == 2 else (None, None)
    if source is None or target is None:
        return Reply.indented(t("cli.queue.usage_move"))
    before = list(items)
    if 1 <= source <= len(items) and 1 <= target <= len(items):
        moving = items[source - 1]
        del items[source - 1]
        items.insert(target - 1, moving)
    if list(items) == before and source != target:  # main's test: a move that changed nothing
        return Reply.indented(t("cli.queue.move_out_of_range", size=len(items)))
    return Reply.indented(t("cli.queue.moved", source=source, destination=target))


# verb -> (handler, takes a leading item number). A verb without a number is management only when it
# stands alone; a numbered verb when a number follows or when it stands alone (it then shows its usage).
_VERBS: dict[str, tuple[Callable[[Call[Queued], str], Reply], bool]] = {
    "list": (_list, False), "ls": (_list, False), "show": (_list, False), "clear": (_clear, False),
    "edit": (_edit, True), "set": (_edit, True),
    "rm": (_remove, True), "remove": (_remove, True), "delete": (_remove, True), "del": (_remove, True),
    "pop": (_remove, True), "move": (_move, True),
}


def steer(call: Call[Host]) -> Reply:
    """Into the running turn after its next tool call; with no turn running, queued as the next one.
    Whether the running turn took it is the surface's to say: `Effect.STEER` falls back to the queue."""
    t, payload = call.host.strings, call.args
    if not payload:
        return Reply.indented(t("cli.steer.usage"))
    if call.host.busy:
        return Reply.indented(t("cli.steer.queued", preview=_preview(payload)), effect=Effect.STEER, payload=payload)
    return Reply.indented(t("cli.steer.no_agent_queued", preview=_preview(payload)), effect=Effect.QUEUE,
                          payload=payload)


def queue_app(call: Call[Host]) -> Reply:
    """`/queue <prompt>` from the terminal UI or the desktop: the prompt runs after the turn in progress
    (at once when idle), as `main`'s `command.dispatch` `_cmd_queue` hands it on. The list verbs
    (`list`, `rm`, `edit`, `move`, `clear`) are the client's own there (`main`'s ui-tui `queueSlash.ts`)."""
    text = call.args.strip()
    if not text:
        return Reply.say("usage: /queue <prompt>", tone=Tone.ERROR)
    verb = text.split(None, 1)[0].lower()
    if verb in _CLIENT_VERBS:   # never sent to the model as a prompt; this client does not list the queue yet
        return not_built(f"queue {verb}")
    return Reply(effect=Effect.QUEUE, payload=text)


# The words main's terminal UI client takes as queue verbs (ui-tui `queueSlash.ts`), not prompts.
_CLIENT_VERBS = frozenset({"list", "ls", "show", "rm", "remove", "delete", "del", "pop", "edit", "set", "move",
                           "clear"})
