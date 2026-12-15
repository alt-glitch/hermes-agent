"""`/queue` and `/steer`: input for after the running turn, or for inside it.

`/queue <prompt>` waits for the next turn; a leading verb whose arguments fit (`list` or `clear`
alone, `edit N ...`, `rm N`, `move A B`) manages the waiting prompts instead, and anything else is
still a prompt (`/queue clear the logs`); `/queue add <prompt>` always queues."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from hermes.slash.reply import Call, Effect, Host, Queued, Reply, Span, Tone, indent, number

_PREVIEW = 80


def _preview(text: str) -> str:
    return text[:_PREVIEW] + ("..." if len(text) > _PREVIEW else "")


def queue(call: Call[Queued]) -> Reply:
    payload = call.args
    if not payload:
        return _list(call, "")
    plan = _plan(payload, str.isdigit)
    if plan is None:
        return _enqueue(call, payload)
    kind, rest = plan
    if kind == "add":
        return _enqueue(call, rest) if rest else Reply.indented(call.host.strings("cli.queue.usage_add"))
    return _HELD[kind](call, rest)


type Kind = Literal["add", "list", "clear", "edit", "remove", "move"]

# verb -> (what it does, takes a leading item position). A verb without a position is management only when it
# stands alone; a numbered verb when a position follows or when it stands alone (it then shows its usage).
_VERBS: dict[str, tuple[Kind, bool]] = {
    "list": ("list", False), "ls": ("list", False), "show": ("list", False), "clear": ("clear", False),
    "edit": ("edit", True), "set": ("edit", True),
    "rm": ("remove", True), "remove": ("remove", True), "delete": ("remove", True), "del": ("remove", True),
    "pop": ("remove", True), "move": ("move", True),
}


def _plan(payload: str, position: Callable[[str], bool]) -> tuple[Kind, str] | None:
    """`main`'s rule, every surface: what *payload* (the words after `/queue`) does to the queue, and the words
    after its verb; None when it is a prompt to queue as typed (`/queue clear the cache`). *position* says
    whether a token is an item number (`main`'s classic CLI: `str.isdigit`; its terminal UI: ASCII digits)."""
    verb, _, rest = payload.partition(" ")
    verb, rest = verb.lower(), rest.strip()
    if verb == "add":
        return "add", rest
    kind, takes_position = _VERBS.get(verb, (None, False))
    if kind is None or not (position(rest.split(None, 1)[0]) if takes_position and rest else
                            takes_position or not rest):
        return None
    return kind, rest


def _enqueue(call: Call[Queued], text: str) -> Reply:
    payload = call.host.expand(text)
    key = "cli.queue.queued_next_turn" if call.host.busy else "cli.queue.queued"
    return Reply.indented(call.host.strings(key, preview=_preview(payload)), effect=Effect.QUEUE, payload=payload)


def _list(call: Call[Queued], rest: str) -> Reply:
    t, items = call.host.strings, list(call.host.queued)
    if not items:
        return Reply.indented(t("cli.queue.empty") + ("" if rest else "  " + t("cli.queue.usage")))
    lines = [indent(t("cli.queue.pending_header", count=len(items)))]
    lines += [(Span(f"    {at}. {_preview(item.replace(chr(10), ' '))}"),) for at, item in enumerate(items, 1)]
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
    position = number(words[0]) if len(words) == 1 else None
    if position is None:
        return Reply.indented(t("cli.queue.usage_remove"))
    if not 1 <= position <= len(items):
        return Reply.indented(t("cli.queue.item_not_found", index=position, size=len(items)))
    removed = items[position - 1]
    del items[position - 1]  # a deque has no pop(i)
    return Reply.indented(t("cli.queue.removed", index=position, preview=_preview(removed)))


def _edit(call: Call[Queued], rest: str) -> Reply:
    t, items = call.host.strings, call.host.queued
    words = rest.split(None, 1)
    position = number(words[0]) if len(words) == 2 else None
    if position is None:
        return Reply.indented(t("cli.queue.usage_edit"))
    text = call.host.expand(words[1].strip())
    if not 1 <= position <= len(items) or items[position - 1] == text:
        return Reply.indented(t("cli.queue.item_not_found", index=position, size=len(items)))
    items[position - 1] = text
    return Reply.indented(t("cli.queue.updated", index=position, preview=_preview(text)))


def _move(call: Call[Queued], rest: str) -> Reply:
    t, items = call.host.strings, call.host.queued
    words = rest.split()
    source, target = (number(words[0]), number(words[1])) if len(words) == 2 else (None, None)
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


# What each verb does to a queue the host holds itself (the classic REPL's).
_HELD: dict[Kind, Callable[[Call[Queued], str], Reply]] = {
    "list": _list, "clear": _clear, "edit": _edit, "remove": _remove, "move": _move}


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


def steer_app(call: Call[Host]) -> Reply:
    """`/steer <prompt>` in the terminal UI and the desktop, in `main`'s `tui_gateway` words (`_cmd_steer`): into
    the running turn after its next tool call; with no turn running it is sent as the next turn (an idle agent's
    steer would wait for the next turn's first tool boundary, #64578)."""
    payload = call.args.strip()
    if not payload:
        return Reply.say("usage: /steer <prompt>", tone=Tone.ERROR)
    shown = f"{payload[:80]}{'...' if len(payload) > 80 else ''}"
    if call.host.busy:
        return Reply.say(f"⏩ Steer queued — arrives after the next tool call: {shown}", effect=Effect.STEER,
                         payload=payload)
    # sent as a message is (SUBMIT carries a draft conversation's `create`, so the first line may be a steer)
    return Reply.say(f"No agent running; sent as next turn: {shown}", effect=Effect.SUBMIT, payload=payload)


@dataclass(frozen=True, slots=True)
class Waiting:
    """An input the server holds for a conversation, in the order it will run (`queue.changed`'s rows)."""

    request: str
    text: str
    held: bool          # a person's Stop holds it until it is released (`turn.resume`)


class ServerQueue(Host, Protocol):
    """A host whose queue is the server's: the terminal UI's and the desktop's conversations."""

    def waiting(self) -> Sequence[Waiting]:
        """What waits now, in the order it will run (nothing for a conversation this server has not opened)."""
        ...

    def drop(self, request: str) -> bool:
        """Take *request* out of the queue; False when it already started or is gone."""
        ...


def queue_app(call: Call[ServerQueue]) -> Reply:
    """`/queue` from the terminal UI or the desktop, in `main`'s terminal UI grammar (ui-tui `queueSlash.ts`
    `planQueueSlash`): a prompt runs after the turn in progress (at once when idle), as `main`'s
    `command.dispatch` `_cmd_queue` hands it on; bare `/queue` or `list` lists what waits (held rows marked),
    `clear` and `rm N` take inputs back, and `edit`/`move` of a row the server holds answer `main`'s words for
    a gateway's queue: it runs in the order sent. Releasing held rows is the client's (`turn.resume`)."""
    text = call.args.strip()
    plan = _plan(text, _ascii_position) if text else ("list", "")
    if plan is None:
        return Reply(effect=Effect.QUEUE, payload=text)
    kind, rest = plan
    t = call.host.strings
    rows = list(call.host.waiting()) if kind != "add" else []
    match kind:
        case "add":
            return Reply(effect=Effect.QUEUE, payload=rest) if rest else Reply.say(t("cli.queue.usage_add"))
        case "list" if not rows:
            return Reply.say(f"{t('cli.queue.empty')}  {t('cli.queue.usage')}")
        case "list":
            held = " " + t("cli.queue.on_hold")
            return Reply.say(t("cli.queue.pending_header", count=len(rows)), *(
                f"  {at}. {_clip(row.text)}{held if row.held else ''}" for at, row in enumerate(rows, 1)))
        case "clear":
            count = sum(1 for row in rows if call.host.drop(row.request))
            return Reply.say(t("cli.queue.cleared_one" if count == 1 else "cli.queue.cleared_other", count=count))
        case "remove":
            words = rest.split()
            if len(words) != 1:
                return Reply.say(t("cli.queue.usage_remove"))
            at = int(words[0])
            if not 1 <= at <= len(rows):
                return Reply.say(t("cli.queue.item_not_found", index=at, size=len(rows)))
            if not call.host.drop(rows[at - 1].request):
                return Reply.say(t("cli.queue.already_started", index=at))
            return Reply.say(t("cli.queue.removed", index=at, preview=_clip(rows[at - 1].text)))
        case "edit":
            words = rest.split(None, 1)
            if len(words) != 2:
                return Reply.say(t("cli.queue.usage_edit"))
            at = int(words[0])
            if not 1 <= at <= len(rows):
                return Reply.say(t("cli.queue.item_not_found", index=at, size=len(rows)))
            return Reply.say(t("cli.queue.move_gateway_fifo"))
        case "move":
            words = rest.split()
            if len(words) != 2 or not _ascii_position(words[1]):
                return Reply.say(t("cli.queue.usage_move"))
            source, target = int(words[0]), int(words[1])
            if not (1 <= source <= len(rows) and 1 <= target <= len(rows)):
                return Reply.say(t("cli.queue.move_out_of_range", size=len(rows)))
            return Reply.say(t("cli.queue.move_gateway_fifo"))


def _ascii_position(token: str) -> bool:
    """`main`'s terminal UI `indexToken`: ASCII digits making a safe integer (anything else is a prompt word)."""
    return token.isascii() and (n := number(token)) is not None and n <= _SAFE_INTEGER


_SAFE_INTEGER = 2**53 - 1   # JavaScript's Number.MAX_SAFE_INTEGER


def _clip(text: str) -> str:
    """`main`'s terminal UI row: one line, 80 characters, then an ellipsis."""
    flat = text.replace("\n", " ")
    return flat[:_PREVIEW] + ("…" if len(flat) > _PREVIEW else "")
