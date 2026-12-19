"""One session's events, in order, turned into what its chat sees.

The rpc registry emits each session's events in seq order (`hermes.rpc.host.Observer`); the
observer hands them to the session's `Feed` on the gateway's loop, and the feed is the only writer
for the turns it serves. Everything a chat sees about a session goes through it in one order:
turn output, acks, command replies. That order is what fences a stopped turn
(`formal/gateway_session`, design rule 2): `/stop` interrupts the turn (the registry emits
`turn.stopping` before it returns) and then queues its reply; the feed drops every later event of
the stopped turn and finishes any write already in flight before it reaches the reply, so nothing
the stopped turn produced lands after "Stopped" (GD-09).

A turn is served when its request came from a chat (`Ledger.target`); turns sent from the desktop
or the terminal produce no chat output. Each assistant message is one `Reply`, shown when it is
committed (and, with streaming on, previewed while it streams); the typing indicator runs while a
served turn runs, unless the platform's `typing_indicator` is off.
"""

import asyncio
import contextlib
import enum
import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core import units
from hermes.core.background import Process, Signalled
from hermes.core.ids import SessionId
from hermes.core.media_delivery import Checked
from hermes.core.paths import user_home
from hermes.gateway import texts as texts
from hermes.gateway.config import Streaming
from hermes.gateway.delivery import files, images, render
from hermes.gateway.delivery import footer as footers
from hermes.gateway.delivery.progress import Lines, parse_arguments
from hermes.gateway.delivery.voice import TurnSpeech
from hermes.gateway.delivery.writes import Lane, Reply
from hermes.gateway.hooks import SessionHooks
from hermes.gateway.inbound import media
from hermes.gateway.inbound.routing import live_session
from hermes.gateway.types import (
    Buttons,
    MediaKind,
    OutApproval,
    Outbound,
    Outcome,
    OutFile,
    OutPictures,
    PlatformMessageId,
    ReplyTarget,
    Resolution,
    Sender,
    SendResult,
)
from hermes.rpc import events as ev
from hermes.rpc.types import ApprovalPrompt, ClarifyPrompt, Message, Prompt, SecretPrompt, TextPart, Usage
from hermes.tools.approval.policy import timeout_of

if TYPE_CHECKING:
    from hermes.gateway.process.runtime import Runtime

log = logging.getLogger("hermes.gateway.feed")

PROGRESS_EVERY = 1.5   # the progress message is edited at most this often (`main`'s flood budget)
# The background review's line (`hermes.agent.review`), told apart by its text as `main`'s own Discord
# adapter tells it apart (`plugins/platforms/discord/adapter.py:227`).
REVIEW = re.compile(r"^\s*💾\s*Self-improvement review:")
CARDS = 64   # approval cards kept to redraw once pressed (a press after the question closed still finds its card)


@dataclass(frozen=True, slots=True)
class Say:
    """A message from the gateway itself (an ack, a command's reply) in the session's order."""

    target: ReplyTarget
    text: str
    done: asyncio.Future[None] | None = None
    buttons: Buttons = ()


@dataclass(frozen=True, slots=True)
class Result:
    """An answer the agent produced outside a turn (a `/background` run's), in the session's order: its `MEDIA:`
    files go out after the text as a turn's final reply sends them; *header* leads what text is left, and *empty*
    stands in when there is neither text nor a file (`main`'s gateway/run_background.py)."""

    target: ReplyTarget
    header: str
    text: str
    empty: str


@dataclass(frozen=True, slots=True)
class File:
    """One file for the chat as a document, with its caption, in the session's order (`main`'s `/save` export)."""

    target: ReplyTarget
    path: Path
    caption: str


@dataclass(slots=True)
class Later:
    """What a chat command sends its chat after its reply, from any thread (a `/btw` answer, a `/background` result,
    a `/save` export): through the conversation's feed, in its order, to that chat, whatever turn runs then. What
    comes before the command's own reply is out waits for it (`main` answers the command first and sends the result
    as a later message): the command's caller calls `replied` once its reply is said, or it failed."""

    loop: asyncio.AbstractEventLoop
    feed: Feed
    target: ReplyTarget
    held: list[Say | Result | File] | None = field(default_factory=list)   # touched on the loop only

    def __post_init__(self) -> None:   # made on the loop, before the command runs
        self.feed.answering += 1

    def line(self, text: str) -> None:
        self.loop.call_soon_threadsafe(self._push, Say(self.target, text))

    def result(self, header: str, text: str, empty: str) -> None:
        """An answer the agent produced: its files after the text (`Result`)."""
        self.loop.call_soon_threadsafe(self._push, Result(self.target, header, text, empty))

    def file(self, path: Path, caption: str) -> None:
        """One file as a document with *caption* (`File`)."""
        self.loop.call_soon_threadsafe(self._push, File(self.target, path, caption))

    def replied(self) -> None:
        """The command's reply is out (on the loop): what waited for it goes now, and the rest as it comes; the
        conversation's review lines held while it was answered follow (`Answered`). Once; later calls do nothing."""
        if self.held is None:
            return
        waiting, self.held = self.held, None
        for item in waiting:
            self.feed.push(item)
        self.feed.push(Answered())

    def _push(self, item: Say | Result | File) -> None:
        if self.held is None:
            self.feed.push(item)
        else:
            self.held.append(item)


@dataclass(frozen=True, slots=True)
class Answered:
    """A chat command's reply is in the queue ahead of this (`Later.replied`): the review lines and ended background
    processes the conversation reported while the command was answered go now (`/refine` starts a review that may
    end before its reply is said; `/stop` ends processes before it says so; `main` says the command's reply first)."""


@dataclass(frozen=True, slots=True)
class Resolved:
    """A press settled the approval card of *prompt* (or found it no longer waiting): the card shows the outcome."""

    prompt: str
    target: ReplyTarget
    resolution: Resolution


@dataclass(frozen=True, slots=True)
class Retarget:
    """The running turn took a later message into itself (redirect): its writes answer that one."""

    turn: str
    target: ReplyTarget


class Drafts(enum.Enum):
    """The first preview decides the transport for this turn."""
    UNTRIED = enum.auto()
    ACCEPTED = enum.auto()
    REFUSED = enum.auto()


@dataclass(slots=True)
class Reactions:
    """Updates to the same message must land in order, even on a slow connection."""

    source: PlatformMessageId
    working: str
    done: str
    failed: str
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)


@dataclass(slots=True)
class Progress:
    lines: Lines | None = None
    bubble: Reply | None = None
    due: bool = False
    updated: float = 0.0


@dataclass(slots=True)
class Served:
    """One served turn."""

    turn: str
    target: ReplyTarget
    lane: Lane
    speech: TurnSpeech
    requester: Sender | None = None
    typing: asyncio.Task[None] | None = None
    replies: dict[str, Reply] = field(default_factory=dict)
    buffers: dict[str, str] = field(default_factory=dict)
    flushed_at: float = 0.0
    shown: bool = False
    drafts: Drafts = Drafts.UNTRIED
    progress: Progress = field(default_factory=Progress)
    reactions: Reactions | None = None
    started: float = field(default_factory=time.monotonic)
    held: tuple[Reply, str] | None = None   # the final reply, held until the turn ends to carry the footer
    # the final reply's files and linked pictures, and whether it had no words: sent after it at the turn's end
    held_files: tuple[list[media.Directive], list[images.Linked], bool] | None = None


def _to_bot(served: Served) -> bool:
    """The turn answers a known bot (the platform's bot flag, or its `allow_bots` opt-in)."""
    return served.requester is not None and served.requester.is_bot


def text_of(message: Message) -> str:
    return "".join(part.text for part in message.parts if isinstance(part, TextPart))


type Item = ev.Event | Say | Result | File | Answered | Retarget | Resolved


class Feed:
    def __init__(self, runtime: Runtime, session: SessionId, streaming: Streaming) -> None:
        self.runtime = runtime
        self.session = session
        self.streaming = streaming
        self.queue: asyncio.Queue[Item] = asyncio.Queue()
        self.turns: dict[str, Served] = {}
        self.messages: dict[str, str] = {}      # message id -> turn id
        self.fenced: set[str] = set()
        self.prompts: dict[str, tuple[Prompt, ReplyTarget, Sender | None]] = {}
        self.cards: dict[str, Reply] = {}   # approval cards with buttons, by prompt, newest last (`CARDS`)
        # a clarify's answers so far, by prompt: its questions are put one at a time, as `main` does in chats
        self.clarified: dict[str, dict[str, str | tuple[str, ...] | None]] = {}
        self.listeners: list[Callable[[ev.Event], None]] = []
        self.task: asyncio.Task[None] | None = None
        self.reacting: set[asyncio.Task[None]] = set()
        self.last: Served | None = None         # the chat the latest turn answered (None: not a chat's)
        self.started_at = 0.0                   # when this conversation's latest turn started (Unix seconds)
        self.held: list[str] = []               # review lines waiting for the running turn's answer
        self.answering = 0                      # chat commands being answered (`Later`), counted on the loop
        # review lines and ended background processes waiting for those commands' replies
        self.after_reply: list[str | Process] = []
        self.pushed = 0                         # items ever pushed / handled: what `follow` waits on
        self.handled = 0
        self._stepped = asyncio.Event()
        self.after: tuple[Feed, int] | None = None   # the chat's earlier conversation, and how far it must get first
        self.hooks = SessionHooks(runtime, session)

    def start(self) -> None:
        self.task = asyncio.get_running_loop().create_task(self._run(), name=f"feed-{self.session}")

    def push(self, item: Item) -> None:
        if isinstance(item, ev.TurnStarted):
            self.started_at = time.time()   # as it happens, not when the queue reaches it (the grace window)
        self.pushed += 1
        self.queue.put_nowait(item)

    def follow(self, earlier: Feed) -> None:
        """Write nothing before *earlier* (the chat's conversation before a `/new`) has handled all it
        holds now: its answer still on the wire is shown before this conversation's first, so a reply
        never overtakes one that was ready before it (`Lane.turn` orders only replies already asking)."""
        if earlier is not self and earlier.handled < earlier.pushed:
            self.after = (earlier, earlier.pushed)

    async def _through(self, count: int) -> None:
        while self.handled < count and self.task is not None and not self.task.done():
            stepped = self._stepped
            await stepped.wait()

    async def _run(self) -> None:
        while True:
            timeout = self._next_flush()
            try:
                item = await asyncio.wait_for(self.queue.get(), timeout) if timeout is not None else \
                    await self.queue.get()
            except TimeoutError:
                await self._flush_due()
                continue
            if self.after is not None:
                earlier, count = self.after
                await earlier._through(count)
                self.after = None
            try:
                await self._handle(item)
            except Exception:
                log.exception("session %s: delivering %s failed", self.session, type(item).__name__)
            if isinstance(item, Say) and item.done is not None and not item.done.done():
                item.done.set_result(None)
            self.handled += 1
            self._stepped.set()
            self._stepped = asyncio.Event()

    async def _handle(self, item: Item) -> None:
        if isinstance(item, Retarget):
            served = self.turns.get(item.turn)
            if served is not None:
                served.target = item.target
            return
        if isinstance(item, Resolved):
            await self._resolved(item)
            return
        if not isinstance(item, Say | Result | File | Answered):
            for listener in list(self.listeners):
                listener(item)
            if self.runtime.hooks.hooks:
                await self.hooks.observe(item)   # before the turn's start takes its new conversation's mark
        match item:
            case Say(target, text, _done, buttons):
                lane = self.runtime.lane(target.chat)
                if lane is not None:
                    await Reply(lane, target, key=f"say:{time.monotonic_ns()}", buttons=buttons).show(text, final=True)
            case Result(target, header, text, empty):
                await self._result(target, header, text, empty)
            case File(target, path, caption):
                lane = self.runtime.lane(target.chat)
                if lane is not None:
                    await self._attach(lane, target, media.Directive(path, MediaKind.DOCUMENT), caption)
            case Answered():
                self.answering -= 1
                if not self.answering:
                    waiting, self.after_reply = self.after_reply, []
                    for held in waiting:
                        await (self._notice("info", held) if isinstance(held, str) else self._process(held))
            case ev.TurnStarted(turn=turn, request=request):
                self._turn_started(turn, request)
            case ev.MessageStarted(turn=turn, message=message):
                if turn in self.turns:
                    self.messages[message] = turn
            case ev.TextDelta(message=message, offset=offset, text=text):
                served = self._served_by_message(message)
                if served is not None and self.streaming.enabled:
                    current = served.buffers.get(message, "")
                    served.buffers[message] = current[:offset] + text
            case ev.ToolStarted(turn=turn, name=name, arguments=arguments):
                await self._tool(turn, name, arguments)
            case ev.MessageCommitted(message=message, turn=turn):
                await self._committed(message, turn)
            case ev.PromptOpened(prompt=prompt):
                await self._prompt(prompt)
            case ev.PromptClosed(prompt=prompt):
                self.prompts.pop(prompt, None)
                self.clarified.pop(prompt, None)
            case ev.TurnStopping(turn=turn):
                if (stopping := self.turns.get(turn)) is not None:
                    await self._release(stopping, "")
                self._fence(turn)
            case ev.TurnFinished(turn=turn, request=request, outcome=outcome, error=error, usage=usage):
                await self._finished(turn, request, outcome, error, usage)
            case ev.Notice(level=level, text=text):
                await self._notice(level, text)
            case ev.ProcessChanged(process=process):
                await self._process(process)
            case _:
                pass

    def _turn_started(self, turn: str, request: str) -> None:
        was_voice, requester = self.runtime.turn_started(self.session, request)
        if turn in self.fenced:   # stopped before it began (an interrupt can beat `turn.started`)
            return
        target = self.runtime.target_of(request)
        lane = self.runtime.lane(target.chat) if target is not None else None
        if target is None or lane is None:
            self.last = None   # the session went on elsewhere (desktop, terminal): its notices stay there
            return
        served = self.last = Served(turn=turn, target=target, lane=lane, speech=TurnSpeech(was_voice),
                                    requester=requester)
        self.turns[turn] = served
        if self.runtime.typing_on(target.chat) and lane.caps.typing:
            served.typing = asyncio.get_running_loop().create_task(self._typing(lane, target))
        reactions, source = self.runtime.reactions(target.chat), self.runtime.source_of(request)
        if reactions is not None and source:
            served.reactions = Reactions(source, *reactions)
            if served.reactions.working:
                self._react(served, served.reactions.working)

    def _served_by_message(self, message: str) -> Served | None:
        turn = self.messages.get(message)
        return self.turns.get(turn) if turn is not None else None

    async def _tool(self, turn: str, name: str, arguments: str) -> None:
        """A progress line for the call, where the platform shows them (`display.tool_progress`)."""
        served = self.turns.get(turn)
        if served is None or _to_bot(served):
            return
        display = self.runtime.display(served.target.chat)
        if display.tool_progress == "off" or not served.lane.caps.edit:   # `main`: no edits, no progress
            return
        if display.tool_progress == "log":
            log.info("tool %s %s", name, arguments[:200])
            return
        progress = served.progress
        if progress.lines is None:
            progress.lines = Lines(display.tool_progress, display.preview_length)
        lines = progress.lines
        if not lines.add(name, parse_arguments(arguments)):
            return
        if display.grouping == "separate":
            await Reply(served.lane, served.target, key=f"tool:{time.monotonic_ns()}", silent=True).show(
                lines.lines[-1], final=True)
            return
        progress.due = True
        if time.monotonic() - progress.updated >= PROGRESS_EVERY:
            await self._show_progress(served)

    async def _show_progress(self, served: Served) -> None:
        progress = served.progress
        if progress.lines is None or not progress.due:
            return
        progress.due, progress.updated = False, time.monotonic()
        if progress.bubble is None:
            progress.bubble = Reply(served.lane, ReplyTarget(served.target.chat), key=f"progress:{served.turn}",
                                  silent=True)
        await progress.bubble.show(progress.lines.text(), final=True)

    async def _committed(self, message: Message, turn: str | None) -> None:
        if turn is None or turn not in self.turns:
            return
        served = self.turns[turn]
        served.speech.observe(message)
        if message.role != "assistant":
            return
        text = text_of(message).strip()
        served.buffers.pop(message.id, None)
        has_calls = any(part.kind == "tool_call" for part in message.parts)
        if not text or (has_calls and not self.runtime.display(served.target.chat).interim):
            return
        await self._show_progress(served)   # the lines so far stay above what the model says next
        files: list[media.Directive] = []
        if "MEDIA:" in text or "[[" in text:
            files, text = await asyncio.to_thread(media.directives, text, home=self.runtime.home,
                                                  policy=self.runtime.settings.media)
        linked, text = images.extract(text)
        caps = served.lane.caps
        if text and len(served.lane.pieces(text)) > caps.max_parts and MediaKind.DOCUMENT in caps.files:
            path = await asyncio.to_thread(media.long_reply, self.runtime.home.path, text)
            files.insert(0, media.Directive(path, MediaKind.DOCUMENT))
            text = ""
            served.shown = True
        final = not has_calls and message.display_kind not in ("failed_turn", "hidden")
        footed = final and self.runtime.footer(served.target.chat).enabled
        if footed and (files or linked):
            # `main` sends a final reply's pictures after its words, the footer under the words when they had not
            # gone out yet, else on the last picture's caption (#74547): both wait for the turn's end
            await self._release(served, "")
            served.held_files = (files, linked, not text)
            for directive in files:
                served.speech.sent.add(directive.path)
            files, linked = [], []
            if not text:
                return
        if text:
            reply = served.replies.setdefault(message.id, Reply(served.lane, served.target, key=message.id))
            if footed and not reply.parts and not self.streaming.enabled:
                # `main` appends the footer to the final reply it sends: hold it for the turn's end (an earlier
                # reply held so goes out as it was). Streamed, the reply has gone out by then and the footer
                # follows it on its own (`send_trailing_footer`), even where a draft previewed it.
                if served.held_files is None:
                    await self._release(served, "")
                served.held, served.shown, served.speech.reply = (reply, text), True, text
                return
            if await reply.show(text, final=True):
                served.shown = True
                if final and not files:
                    served.speech.reply = text
            elif reply.failed:
                await self._say(served, texts.DELIVERY_FAILED)
        for directive in files:
            served.speech.sent.add(directive.path)
        await self._media(served, files, linked, alone=not text)

    async def _media(self, served: Served, files: list[media.Directive], linked: list[images.Linked], *,
                     alone: bool, footer: str = "") -> bool:
        """A reply's files and the pictures it links, as `main` sends them after its words: a long reply's
        document first, then the pictures (grouped as the platform's messages carry them), then the other files.
        *alone*: there were no words (a long reply's document then carries its caption). *footer*: put on the
        last picture's caption where the platform's caption holds it; True when it was."""
        caps = served.lane.caps
        long_reply = files[0] if files and files[0].path.name.startswith("reply-") and alone else None
        if long_reply is not None and await self._send_file(served, files.pop(0), media.LONG_REPLY_CAPTION):
            served.shown = True
        pictures = [d for d in files if d.kind is MediaKind.IMAGE] if MediaKind.IMAGE in caps.files else []
        limit = self.runtime.caption_chars(served.target.chat.platform)
        captioned = pictures[-1] if footer and pictures and limit is not None and len(footer) <= limit else None
        local = [OutFile(str(d.path), MediaKind.IMAGE, footer if d is captioned else None) for d in pictures]
        # `main` sent a streamed reply's pictures as one batch, its files first (run_notifications
        # _deliver_media_from_response); otherwise the linked ones, then the files (base _deliver_attachments).
        batches = [[*local, *linked]] if self.streaming.enabled else [list(linked), local]
        carried = False
        checked = {str(d.path): d.checked for d in pictures if d.checked is not None}
        for batch in batches:
            fates = await images.send_all(batch, served.target, caps, self._writer(served, checked), self._fetcher())
            served.shown = served.shown or any(fate is not images.Sent.NOTHING for fate in fates)
            for picture, fate in zip(batch, fates, strict=True):
                if isinstance(picture, OutFile) and fate is images.Sent.NOTHING:
                    await self._say(served, texts.MEDIA_FAILED.format(kind=MediaKind.IMAGE.value))
                elif isinstance(picture, OutFile) and picture.caption is not None:
                    carried = True
        for directive in files:
            if directive not in pictures and await self._send_file(served, directive, None):
                served.shown = True
        return carried

    @staticmethod
    def _writer(served: Served, checked: Mapping[str, Checked] | None = None) -> images.Write:
        """Each write of pictures; a file among them that was checked is sent only as it was then (harness 65)."""
        async def send(out: Outbound) -> SendResult:
            items = out.native.items if isinstance(out.native, OutPictures) else (out.native,)
            for item in items:
                found = checked.get(item.path) if checked and isinstance(item, OutFile) else None
                if found is not None and not await asyncio.to_thread(found.unchanged):
                    return SendResult.refused("the file changed after it was checked")
            return await served.lane.adapter.send(out)

        async def write(out: Outbound) -> SendResult:
            return await served.lane.write(lambda: send(out), served.target.chat)
        return write

    def _fetcher(self) -> images.Fetcher:
        runtime = self.runtime
        return images.Fetcher.of(runtime.home.path, runtime.tree, runtime.environ)

    async def _send_file(self, served: Served, directive: media.Directive, caption: str | None) -> bool:
        return await self._attach(served.lane, served.target, directive, caption)

    async def _attach(self, lane: Lane, target: ReplyTarget, directive: media.Directive, caption: str | None) -> bool:
        return await files.attach(lane, target, directive, caption) is None

    async def _result(self, target: ReplyTarget, header: str, text: str, empty: str) -> None:
        """`main`'s background delivery: the text with its header, else the empty words when no file either, then
        each file."""
        lane = self.runtime.lane(target.chat)
        if lane is None:
            return
        files: list[media.Directive] = []
        if "MEDIA:" in text or "[[" in text:
            files, text = await asyncio.to_thread(media.directives, text, home=self.runtime.home,
                                                  policy=self.runtime.settings.media)
        if text.strip() or not files:
            words = header + text if text.strip() else header + empty
            await Reply(lane, target, key=f"say:{time.monotonic_ns()}").show(words, final=True)
        for directive in files:
            await self._attach(lane, target, directive, None)

    async def _prompt(self, prompt: Prompt) -> None:
        served = self.turns.get(prompt.turn)
        if served is None or prompt.turn in self.fenced:
            return
        requester = self.runtime.requester(self.session, prompt.id, served.requester)
        self.prompts[prompt.id] = (prompt, served.target, requester)
        match prompt:
            case ApprovalPrompt() if served.lane.caps.buttons:
                choices = texts.approval_choices(prompt.id, prompt.choices, self.runtime.labels)
                # worded from approvals.timeout as `main` words it, not from the time left (a late card)
                section = self.runtime.tree.get("approvals")
                limit = timeout_of(section if isinstance(section, Mapping) else {})
                window = (texts.approval_window(limit, self.runtime.labels)
                          if prompt.expires_at is not None else None)
                self.cards[prompt.id] = await self._say(
                    served, texts.approval_buttons_card(prompt.detail, prompt.title, window),
                    buttons=texts.approval_rows(choices),
                    approval=texts.approval_parts(prompt.detail, prompt.title, window, choices))
                while len(self.cards) > CARDS:
                    self.cards.pop(next(iter(self.cards)))
            case ApprovalPrompt():
                card = texts.approval_card(prompt, self.runtime.labels, served.lane.caps.command_prefix)
                await self._say(served, card)
            case ClarifyPrompt():
                self.clarified[prompt.id] = {}
                first = prompt.questions[0]
                await self._say(served, texts.clarify_card(first.question, first.choices))
            case SecretPrompt():
                # a chat never takes a secret (`main`'s messaging surfaces get the unsupported hint at once):
                # say so, and close the question as undelivered, so the turn goes on instead of waiting for /stop
                await self._say(served, texts.SECRET_UNAVAILABLE)
                live = self.runtime.app.services.live
                await asyncio.to_thread(live.withdraw, live_session(self.session), prompt.id,
                                        undelivered=True)

    def _react(self, served: Served, emoji: str | None) -> None:
        """Set (None: clear) the bot's reaction on the message the turn answers; never waited for,
        never in the way of the reply (`main`'s processing hooks swallowed failures too)."""
        reactions = served.reactions
        if reactions is None:
            return
        chat = served.target.chat

        async def react() -> None:
            async with reactions.lock:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(served.lane.adapter.react(chat, reactions.source, emoji), 10)

        task = asyncio.create_task(react())
        self.reacting.add(task)
        task.add_done_callback(self.reacting.discard)

    def _fence(self, turn: str) -> None:
        self.fenced.add(turn)
        served = self.turns.pop(turn, None)
        if served is not None and served.typing is not None:
            served.typing.cancel()
        if served is not None and served.reactions is not None:
            self._react(served, None)   # stopped: neither done nor failed (`main`: CANCELLED clears it)

    async def _release(self, served: Served, footer: str) -> bool:
        """Show the reply held for the footer, with *footer* under it when there is one, then the files held with
        it; a footer the words did not carry rides the last picture's caption where the platform's caption holds
        it (`main`'s `footer_onto_photo_caption`). True when *footer* went out with them."""
        held, media_held, served.held, served.held_files = served.held, served.held_files, None, None
        carried = False
        if held is not None:
            reply, text = held
            carried = bool(footer)
            if not await reply.show(f"{text}\n\n{footer}" if footer else text, final=True) and reply.failed:
                await self._say(served, texts.DELIVERY_FAILED)
        if media_held is not None:
            files, linked, alone = media_held
            carried = await self._media(served, files, linked, alone=alone, footer="" if carried else footer) \
                or carried
        return carried

    async def _footer(self, served: Served, usage: Usage) -> str:
        """The footer line for a turn that answered, "" when it is off or has nothing to show (`main`
        `_hmwa_runtime_footer_line`)."""
        settings = self.runtime.footer(served.target.chat)
        if not settings.enabled or _to_bot(served):
            return ""
        try:
            info = await asyncio.to_thread(self.runtime.app.services.engine.info, live_session(self.session), None)
        except (KeyError, OSError, ValueError):
            return ""
        home = user_home(self.runtime.environ)
        return footers.line(settings.fields, model=info.model, context_tokens=usage.context_tokens,
                            context_window=info.context_window, cwd=Path(info.cwd) if info.cwd else None,
                            seconds=units.seconds(time.monotonic() - served.started), home=Path(home) if home else None)

    async def _finished(self, turn: str, request: str, outcome: str, error: str | None, usage: Usage) -> None:
        served = self.turns.pop(turn, None)
        self.messages = {m: t for m, t in self.messages.items() if t != turn}
        if served is None:
            # A stale queued skill or attachment can fail before TurnStarted. Never borrow the
            # previous turn's address, even when it belonged to this same conversation.
            if outcome == "failed" and turn not in self.fenced and self.runtime.ledger.rejected(self.session, request):
                target = self.runtime.target_of(request)
                if target is not None:
                    await self._handle(Say(target, texts.turn_failed(error)))
            self.fenced.discard(turn)
            return
        if served.typing is not None:
            served.typing.cancel()
        await self._show_progress(served)
        footer, carried = "", False
        try:
            shown = served.shown or served.held_files is not None
            footer = await self._footer(served, usage) if outcome == "answered" and shown else ""
        finally:   # the footer never costs the reply it goes under
            carried = await self._release(served, footer)
        if footer and not carried:   # the reply streamed (or went as files): `main` sends the footer on its own
            await self._say(served, footer)
        bubble = served.progress.bubble
        if (outcome == "answered" and bubble is not None
                and self.runtime.display(served.target.chat).cleanup_progress):
            await bubble.retract()
        if outcome == "answered" and served.speech.tags:
            files = await asyncio.to_thread(served.speech.attachments, self.runtime.home, self.runtime.settings.media)
            for directive in files:
                if await self._send_file(served, directive, None):
                    served.shown = True
        if outcome == "failed":
            await self._say(served, texts.turn_failed(error))
        elif outcome == "answered" and not served.shown:
            await self._say(served, texts.EMPTY_REPLY)
        if served.reactions is not None:
            done = {"answered": served.reactions.done, "failed": served.reactions.failed}.get(outcome)
            self._react(served, done)
        if (outcome == "answered" and served.speech.reply and not served.speech.calls
                and not served.speech.reply.startswith("Error:") and self.runtime.speaker is not None):
            bot = self.runtime.for_chat(served.target.chat)
            if bot is not None and bot.voice is not None:
                await bot.voice.deliver(self.runtime.speaker, served.lane, served.target, turn,
                                        served.speech.reply, voice_input=served.speech.voice_input)
        held, self.held = self.held, []
        for line in held:
            await self._line(served, line)

    async def _notice(self, level: str, text: str) -> None:
        """A line about the session from outside its answer (`main`'s status and notice callbacks), to
        the chat its latest turn answered, after that answer: the background review's "💾
        Self-improvement review: ..." (it starts once the turn has finished, so it follows the reply);
        a warning (a retried model call) unless `display.suppress_warning_notifications`. An info line
        while a turn runs (compaction progress) stays in the log, as `main`'s chat filter kept it,
        unless `compression.progress_notices` is on."""
        served, text = self.last, text.strip()
        if served is None or not text or _to_bot(served):
            return
        display = self.runtime.display(served.target.chat)
        if level == "info" and self.answering and REVIEW.match(text):
            self.after_reply.append(text)   # after the command's reply (a `/refine` review that ended first)
            return
        if level == "info" and self.turns:
            if REVIEW.match(text):
                self.held.append(text)   # after the running turn's answer, as `main` held it
            elif display.progress_notices:
                await self._line(served, text)
            else:
                log.info("session %s: %s", self.session, text)
            return
        if level != "info" and display.suppress_warnings:
            return
        await self._line(served, text)

    async def _process(self, process: Process) -> None:
        """A background process of this session ended: the chat its latest turn answered is told, by the
        platform's `display.background_process_notifications` (`main`'s process watcher). One the model is told
        about (`notify`) is reported by the model's own turn, so the chat gets no separate line, and so is one a person
        or the model stopped on purpose: the stop said so (`main`'s chat `/stop` reports what it ended and nothing
        after; an explicit kill consumes the completion, `process_registry.kill_process`)."""
        served = self.last
        if (served is None or not process.finished or process.notify or _to_bot(served)
                or (isinstance(process.state, Signalled) and process.state.stopped_by in ("user", "model"))):
            return
        if self.answering:   # after a chat command's reply
            self.after_reply.append(process)
            return
        text = render.process_finished(process, self.runtime.display(served.target.chat).processes)
        if text:
            await self._line(served, text)

    async def _line(self, served: Served, text: str) -> None:
        await Reply(served.lane, ReplyTarget(served.target.chat), key=f"notice:{time.monotonic_ns()}").show(
            text, final=True)

    async def _say(self, served: Served, text: str, *, buttons: Buttons = (),
                   approval: OutApproval | None = None) -> Reply:
        reply = Reply(served.lane, served.target, key=f"say:{time.monotonic_ns()}", buttons=buttons,
                      approval=approval)
        if _to_bot(served):   # a known bot gets the model's reply and nothing else (`main` bot_peer_notices)
            return reply
        await reply.show(text, final=True)
        return reply

    async def _resolved(self, item: Resolved) -> None:
        """The pressed card redrawn with what the press came to and no buttons (`main` edited it in place):
        edited where the platform edits, else the outcome sent after it. A card no longer held (pressed before,
        or before a restart) that was no longer waiting gets the gateway's "expired" line instead."""
        reply = self.cards.pop(item.prompt, None)
        card = reply.approval if reply is not None else None
        if reply is None or card is None or not reply.parts:
            lane = self.runtime.lane(item.target.chat)
            if item.resolution.decision is None and lane is not None:
                await Reply(lane, item.target, key=f"say:{time.monotonic_ns()}").show(texts.APPROVAL_EXPIRED,
                                                                                       final=True)
            return
        drawn = replace(card, resolved=item.resolution)
        if reply.lane.caps.edit:
            reply.buttons, reply.approval = (), drawn
            await reply.show(texts.resolved_card(card, item.resolution, self.runtime.labels), final=True)
            return
        await Reply(reply.lane, item.target, key=f"say:{time.monotonic_ns()}", approval=drawn).show(
            texts.resolution_line(item.resolution, self.runtime.labels), final=True)

    def _next_flush(self) -> float | None:
        dues = [s.progress.updated + PROGRESS_EVERY for s in self.turns.values() if s.progress.due]
        if self.streaming.enabled:
            dues += [s.flushed_at + self.streaming.edit_interval for s in self.turns.values() if s.buffers]
        return max(0.0, min(dues) - time.monotonic()) if dues else None

    async def _flush_due(self) -> None:
        now = time.monotonic()
        for served in list(self.turns.values()):
            progress = served.progress
            if progress.due and now - progress.updated >= PROGRESS_EVERY:
                await self._show_progress(served)
        if not self.streaming.enabled:
            return
        for served in list(self.turns.values()):
            if not served.buffers or now - served.flushed_at < self.streaming.edit_interval:
                continue
            served.flushed_at = now
            for message, raw in list(served.buffers.items()):
                text = images.hide(raw)
                if images.pending(text):
                    continue
                if len(text.strip()) < self.streaming.buffer_threshold and message not in served.replies:
                    continue
                if await self._draft(served, message, text):
                    continue
                reply = served.replies.setdefault(message, Reply(served.lane, served.target, key=message))
                await reply.show(text + self.streaming.cursor, final=False)

    async def _draft(self, served: Served, message: str, text: str) -> bool:
        """Preview as a draft where the platform and chat show one (Telegram DMs); the committed
        message is then sent once, fresh."""
        caps = served.lane.caps
        if served.drafts is Drafts.REFUSED or not caps.drafts or self.streaming.transport == "edit":
            return False
        fit = served.lane.cut(text, indicators=False)[-1]
        result = await served.lane.write(lambda: served.lane.adapter.draft(served.target, message, fit),
                                         served.target.chat, patient=False)
        if served.drafts is Drafts.UNTRIED:   # the first frame decides; a later refused frame is only skipped
            served.drafts = Drafts.ACCEPTED if result.outcome is Outcome.OK else Drafts.REFUSED
        return served.drafts is Drafts.ACCEPTED

    async def _typing(self, lane: Lane, target: ReplyTarget) -> None:
        every = max(1.0, lane.caps.typing_every)
        while True:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(lane.adapter.typing(target.chat), timeout=max(0.25, min(1.5, every - 0.25)))
            await asyncio.sleep(every)
