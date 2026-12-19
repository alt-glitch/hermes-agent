"""A chat's `/update`, followed in the chat (`main`'s gateway/run_notifications_update.py).

`/update` starts `hermes update --gateway` detached (`hermes.services.update.chat.start`, which the command passes
in: services sit above the gateway): its output goes to `<home>/.update_output.txt` and its exit status to
`<home>/.update_exit_code` (`main`'s file names, the contract between the two). Which chat asked is the gateway's
marker, `<home>/.update_pending.json` (`main`'s fields: platform, chat_id, chat_type, user_id, session_key,
timestamp, thread_id, message_id; plus scope_id where the platform needs one). This profile's watcher then, as
`main`'s:

- while the update runs: what it printed, every few seconds, in fenced chunks; at its end `✅ Hermes update
  finished.` or `main`'s failure notice; after 30 minutes without an end, exit code 124 and the timeout notice;
- after a restart (the update restarts the gateway it was started from): a process finding the marker with the
  exit status sends the summary (`✅ Hermes update finished successfully.` and the output's tail, or the failure
  and its last lines); without the status yet it follows the update as above, from the start of its output;
- a marker whose platform never connects is dropped after an hour (`main`: it would otherwise be retried by
  every process forever).

Not here: `main`'s forwarding of the update's interactive prompts (`.update_prompt.json`): this build's
`hermes update --gateway` asks none.
"""

import asyncio
import contextlib
import json
import logging
import subprocess
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from hermes.core.owner import Background, Stop
from hermes.core.text import strip_ansi
from hermes.core.units import seconds
from hermes.gateway.types import ChatRef, ChatType, InvalidPlatformId, ReplyTarget, ids

log = logging.getLogger("hermes.gateway")

OUTPUT = ".update_output.txt"     # hermes.services.update.OUTPUT
EXIT_CODE = ".update_exit_code"   # hermes.services.update.EXIT_CODE
PENDING = ".update_pending.json"
CLAIMED = ".update_pending.claimed.json"
WATCH_FOR = 1800.0        # how long one update is followed before it is called timed out (`main`'s 30 minutes)
ADAPTER_WAIT = 3600.0     # how long a marker waits for its platform to connect
POLL = 2.0
STREAM_EVERY = 4.0
CHUNK = 3500              # characters of output per message (Telegram's 4096 with room for the fence)
TAIL = 3500
FAILED_TAIL = 800
TIMED_OUT_CODE = "124"


@dataclass(frozen=True, slots=True)
class Marker:
    """Who asked for the update: the chat the watcher writes to."""

    target: ReplyTarget
    timestamp: datetime | None

    @classmethod
    def read(cls, path: Path) -> Marker | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        try:
            chat = ChatRef(str(data.get("platform") or ""), ids.chat_id(data.get("chat_id")),
                           ChatType(str(data.get("chat_type") or "dm")),
                           thread_id=ids.thread_id(data["thread_id"]) if data.get("thread_id") else None,
                           scope_id=str(data["scope_id"]) if data.get("scope_id") else None)
            reply_to = ids.platform_message_id(data["message_id"]) if data.get("message_id") else None
        except (InvalidPlatformId, ValueError, TypeError):
            return None
        try:
            stamp = datetime.fromisoformat(str(data.get("timestamp") or ""))
        except ValueError:
            stamp = None
        return cls(ReplyTarget(chat, reply_to), stamp)

    def age(self) -> float | None:
        """Seconds since the marker was written (its writer's local, naive stamp), or None without one."""
        if self.timestamp is None:
            return None
        now = datetime.now(self.timestamp.tzinfo) if self.timestamp.tzinfo else datetime.now()
        return (now - self.timestamp).total_seconds()


def marker(inbound_chat: ChatRef, user: str | None, session_key: str, message: str | None,
           profile: str) -> dict[str, object]:
    """The marker for an `/update` sent in *inbound_chat* (`main`'s keys and order)."""
    data: dict[str, object] = {"platform": inbound_chat.platform, "chat_id": inbound_chat.chat_id,
                               "chat_type": inbound_chat.chat_type.value, "user_id": user,
                               "session_key": session_key, "timestamp": datetime.now().isoformat()}
    for key, value in (("thread_id", inbound_chat.thread_id), ("message_id", message),
                       ("profile", profile if profile not in ("", "default") else None),
                       ("scope_id", inbound_chat.scope_id)):
        if value:
            data[key] = value
    return data


type Say = Callable[[ReplyTarget, str], Awaitable[bool]]
"""Write a line to a chat; True once it is shown, False while its platform is not connected."""


class Updates:
    """One profile's chat updates: starts them (`start`, from a command's thread) and follows them (`run`, a
    task of the profile's lifetime)."""

    def __init__(self, home: Path, say: Say, labels: Callable[..., str]) -> None:
        self.home, self._say, self._labels = home, say, labels
        self._reaper = Background("update")
        self._wake = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None

    def _path(self, name: str) -> Path:
        return self.home / name

    def in_flight(self) -> bool:
        """An earlier `/update` has not finished: its marker is there, younger than the watch, with no exit code
        (`main`'s `_update_in_flight`: a second one must not take over the first one's chat)."""
        if self._path(EXIT_CODE).exists():
            return False
        for name in (CLAIMED, PENDING):
            found = Marker.read(self._path(name))
            if found is not None:
                age = found.age()
                return age is not None and age < WATCH_FOR
        return False

    def start(self, launch: Callable[[], subprocess.Popen[bytes]], pending: Mapping[str, object]) -> None:
        """Write the marker, then *launch* the update (`chat.start` for this home; an OSError when it cannot
        start: nothing is left behind); the watcher follows it. Called from a command's thread."""
        path = self._path(PENDING)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(dict(pending)), encoding="utf-8")
        temporary.replace(path)
        try:
            process = launch()
        except OSError:
            path.unlink(missing_ok=True)
            self._path(EXIT_CODE).unlink(missing_ok=True)
            raise
        self._reaper.thread("reap", _reap, process)
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._wake.set)

    async def run(self) -> None:
        """Follow every update this profile is told of: the one a marker left at start, then each `start`."""
        self._loop = asyncio.get_running_loop()
        try:
            if self._path(PENDING).exists() or self._path(CLAIMED).exists():
                await self._after_start()
            while True:
                await self._wake.wait()
                self._wake.clear()
                await self._follow(self._path(PENDING))
        finally:
            await asyncio.to_thread(self._reaper.close)

    async def _after_start(self) -> None:
        """A marker found at start: the update's summary if it ended, else follow it."""
        path = self._path(PENDING) if self._path(PENDING).exists() else self._path(CLAIMED)
        found = Marker.read(path)
        if found is None:
            self._clear()
            return
        if not self._path(EXIT_CODE).exists():
            await self._follow(path)
            return
        code = _finished(self.home)
        output = strip_ansi(_output(self.home)).strip()
        if code == 0:
            text = self._labels("gateway.update.finished_success")
            if output:
                text += f"\n\n```\n{_tail(output, TAIL)}\n```"
        else:
            text = self._labels("gateway.update.failed_notice")
            if output:
                text = self._labels("gateway.update.last_lines", msg=text, tail=_tail(output, FAILED_TAIL))
        if await self._deliver(found, text):
            log.info("Sent the post-update notice to %s:%s (exit=%s)", found.target.chat.platform,
                     found.target.chat.chat_id, code)
        self._clear()

    async def _deliver(self, found: Marker, text: str) -> bool:
        """Write *text* once the marker's platform is up; False when it never came up within `ADAPTER_WAIT`."""
        loop = asyncio.get_running_loop()
        age = found.age() or 0.0
        deadline = loop.time() + max(0.0, ADAPTER_WAIT - age)
        while not await self._say(found.target, text):
            if loop.time() >= deadline:
                log.warning("The update notice for %s:%s was dropped: %s never connected", found.target.chat.platform,
                            found.target.chat.chat_id, found.target.chat.platform)
                return False
            await asyncio.sleep(POLL)
        return True

    async def _follow(self, path: Path) -> None:
        """Stream the update's output to the chat that asked, then say how it ended."""
        found = Marker.read(path)
        if found is None:
            return
        loop = asyncio.get_running_loop()
        deadline, last, sent, buffer = loop.time() + WATCH_FOR, loop.time(), 0, ""

        def read() -> None:
            nonlocal sent, buffer
            with contextlib.suppress(OSError):
                data = self._path(OUTPUT).read_bytes()
                if len(data) > sent:
                    buffer += data[sent:].decode("utf-8", errors="replace")
                sent = len(data)

        async def flush() -> None:
            nonlocal buffer, last
            text, buffer = strip_ansi(buffer).strip(), ""
            if text:
                last = loop.time()
                for start in range(0, len(text), CHUNK):
                    await self._deliver(found, f"```\n{text[start:start + CHUNK]}\n```")

        while loop.time() < deadline:
            if (code := _finished(self.home)) is not None:
                read()
                await flush()
                await self._deliver(found, self._labels("gateway.update.finished" if code == 0
                                                        else "gateway.update.failed_notice"))
                log.info("Update finished (exit=%s)", code)
                self._clear()
                return
            read()
            if buffer.strip() and loop.time() - last >= STREAM_EVERY:
                await flush()
            await asyncio.sleep(POLL)
        log.warning("Update watcher timed out after %.0fs", WATCH_FOR)
        self._path(EXIT_CODE).write_text(TIMED_OUT_CODE, encoding="utf-8")
        await flush()
        await self._deliver(found, self._labels("gateway.update.timed_out"))
        self._clear()

    def _clear(self) -> None:
        for name in (PENDING, CLAIMED, OUTPUT, EXIT_CODE):
            self._path(name).unlink(missing_ok=True)


def _finished(home: Path) -> int | None:
    """The exit status the update wrote, or None while it runs (an unreadable status is a failure)."""
    try:
        text = (home / EXIT_CODE).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return int(text) if text.lstrip("-").isdigit() else 1


def _output(home: Path) -> str:
    try:
        return (home / OUTPUT).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _tail(text: str, limit: int) -> str:
    return text if len(text) <= limit else "…" + text[-limit:]


def _reap(stop: Stop, process: subprocess.Popen[bytes]) -> None:
    """Wait for the update's shell so it is no zombie of this gateway; a gateway closing meanwhile leaves it to
    run on (its own session), as the update is what restarts the gateway."""
    while process.poll() is None and not stop.wait(seconds(1.0)):
        pass
    log.debug("update shell %s: %s", process.pid, process.returncode)
