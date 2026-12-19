"""Drive an interactive program through a pseudo-terminal and read its screen as text.

A test spawns a command in a pty of a given size, types at it, waits until the screen satisfies a
condition, and reads what a person would see: the visible rows, plus the rows that scrolled off the
top (a REPL prints its conversation above the prompt, so most of it ends up there). The bytes the
program writes go through `pyte`, a VT100/xterm emulator, so cursor motion, erases and redraws are
applied the way a terminal applies them, and the text compared is the rendered result, not the
escape-code stream.

    with Terminal.spawn(["hermes"], env=env, cwd=work) as term:
        term.wait_text("Welcome")
        term.type("hello")
        term.press("enter")
        term.wait_idle(500)
        print(term.transcript())

The emulator answers cursor-position and device-attribute queries, as a real terminal does
(prompt_toolkit asks for the cursor position before it draws). It does not emulate the alternate
screen (mode 1049), mouse reporting or image protocols; a full-screen program's screen is still
readable but its scrollback is not meaningful. Scrollback follows xterm: rows enter it only when
a line feed scrolls the whole screen, and `ESC [ 3 J` empties it.
"""

import contextlib
import fcntl
import os
import re
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

import pyte
from pyte.screens import Char, Margins
from wcwidth import wcwidth

KEYS = {
    "enter": "\r",
    "alt-enter": "\x1b\r",
    "ctrl-j": "\n",
    "tab": "\t",
    "shift-tab": "\x1b[Z",
    "backspace": "\x7f",
    "esc": "\x1b",
    "ctrl-a": "\x01",
    "ctrl-c": "\x03",
    "ctrl-d": "\x04",
    "ctrl-e": "\x05",
    "ctrl-l": "\x0c",
    "ctrl-u": "\x15",
    "up": "\x1b[A",
    "down": "\x1b[B",
    "right": "\x1b[C",
    "left": "\x1b[D",
    "home": "\x1b[H",
    "end": "\x1b[F",
    "delete": "\x1b[3~",
    "pageup": "\x1b[5~",
    "pagedown": "\x1b[6~",
}
PASTE_START, PASTE_END = "\x1b[200~", "\x1b[201~"
#: What an IDE's integrated terminal sets. The terminal UI reads them at start for main's `/terminal-setup` hint, so a
#: test run from such a terminal would see a line its scenario does not have: a test's environment leaves them out.
IDE_VARIABLES = ("TERM_PROGRAM", "VSCODE_", "CURSOR_TRACE_ID")
BRACKETED_PASTE = 2004 << 5  # pyte stores private (DEC ?) modes shifted left by five

# Makes the child a session leader that owns the pty as its controlling terminal, so ^C and ^Z
# typed into raw-off modes become signals and the child sees a real tty, then execs the command.
# The program gets the terminal as its controlling one and Ctrl-C's default action, as a shell in a terminal gives
# it: a test run started as a background job (`pytest ... &`) has SIGINT ignored, and that is inherited.
_LAUNCH = (
    "import fcntl, os, signal, sys, termios; os.setsid(); fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
    "signal.signal(signal.SIGINT, signal.SIG_DFL); signal.signal(signal.SIGQUIT, signal.SIG_DFL); "
    "os.execvpe(sys.argv[1], sys.argv[1:], os.environ)"
)


class Timeout(AssertionError):
    """A wait ran out; the message carries the screen as it was."""


class _Screen(pyte.Screen):
    """A pyte screen that keeps the rows scrolled off its top and answers terminal queries."""

    def __init__(self, columns: int, lines: int, reply: Callable[[str], None]) -> None:
        self.scrolled: list[dict[int, Char]] = []
        self._reply = reply
        super().__init__(columns, lines)

    def draw(self, data: str) -> None:
        # pyte stops drawing the rest of `data` at a zero-width character that is not a
        # combining mark (U+FE0F after an emoji, a ZWJ); a terminal keeps going. Attach those
        # to the previous cell and draw the runs between them.
        run: list[str] = []
        for char in data:
            width = wcwidth(char)
            if width > 0 or (width == 0 and unicodedata.combining(char)):
                run.append(char)
                continue
            if run:
                super().draw("".join(run))
                run = []
            if width == 0 and self.cursor.x:
                line = self.buffer[self.cursor.y]
                x = self.cursor.x - 1
                if not line[x].data and x:
                    x -= 1
                line[x] = line[x]._replace(data=line[x].data + char)
        if run:
            super().draw("".join(run))

    def index(self) -> None:
        top, bottom = self.margins or Margins(0, self.lines - 1)
        if self.cursor.y == bottom and top == 0:
            self.scrolled.append(self.buffer[top])  # index() replaces the row object; never mutated after
        super().index()

    def erase_in_display(self, how: int = 0, *args: object, **kwargs: object) -> None:
        if how == 3:  # xterm: ED 3 erases the saved lines and leaves the screen alone
            self.scrolled.clear()
            return
        super().erase_in_display(how, *args, **kwargs)

    def write_process_input(self, data: str) -> None:
        self._reply(data)


def _render(row: dict[int, Char], columns: int, default: Char, styled: bool) -> str:
    cells = [row.get(x, default) for x in range(columns)]
    cells = [c for c in cells if c.data]  # the stub cell after a two-column character
    if not styled:
        return "".join(c.data for c in cells).rstrip()
    while cells and cells[-1].data == " " and cells[-1].bg == "default" and not cells[-1].reverse:
        cells.pop()
    out: list[str] = []
    style = ""
    for cell in cells:
        if (now := _style(cell)) != style:
            out.append("{" + now + "}")
            style = now
        out.append(cell.data)
    return "".join(out) + ("{}" if style else "")


def _style(char: Char) -> str:
    """A cell's colors and attributes as a short tag; empty for the terminal's defaults."""
    parts = []
    if char.fg != "default":
        parts.append(f"fg={char.fg}")
    if char.bg != "default":
        parts.append(f"bg={char.bg}")
    parts += [name for name, on in (("bold", char.bold), ("italic", char.italics), ("underline", char.underscore),
                                    ("strike", char.strikethrough), ("reverse", char.reverse)) if on]
    return ",".join(parts)


class Terminal:
    """One program running in a pty, seen through a terminal emulator."""

    def __init__(self, proc: subprocess.Popen[bytes], master: int, columns: int, lines: int) -> None:
        self.proc = proc
        self.columns = columns
        self.lines = lines
        self.raw = bytearray()
        self._master = master
        self._lock = threading.Lock()
        self._screen = _Screen(columns, lines, self._write)
        self._stream = pyte.ByteStream(self._screen)
        self._last_output = time.monotonic()
        self._eof = threading.Event()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    @classmethod
    def spawn(cls, argv: Sequence[str], *, env: dict[str, str], cwd: str | Path | None = None,
              columns: int = 100, lines: int = 30) -> Terminal:
        """Start `argv` in a new pty of `columns` x `lines` with exactly `env` (plus TERM if absent)."""
        master, slave = os.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", lines, columns, 0, 0))
        env = {"TERM": "xterm-256color", **env}
        try:
            proc = subprocess.Popen([sys.executable, "-c", _LAUNCH, *argv], stdin=slave, stdout=slave, stderr=slave,
                                    env=env, cwd=cwd, close_fds=True)
        finally:
            os.close(slave)
        return cls(proc, master, columns, lines)

    # -- input -------------------------------------------------------------------------------

    def _write(self, data: str) -> None:
        payload = data.encode()
        while payload:
            try:
                payload = payload[os.write(self._master, payload):]
            except OSError:
                return

    def type(self, text: str, *, per_key: float = 0.0, lead: float = 0.0) -> None:
        """Send `text` as typed keys: the first after `lead` seconds, the rest `per_key` seconds apart (a typist's
        pace, so a program that tells a paste by its speed sees keys); in one write when both are 0."""
        if not per_key and not lead:
            self._write(text)
            return
        for n, char in enumerate(text):
            time.sleep(per_key if n else lead)
            self._write(char)

    def press(self, *keys: str, gap: float = 0.05, lead: bool = False) -> None:
        """Send named keys (see `KEYS`), `gap` seconds apart so each arrives in its own read; with `lead`, the
        first one too, after whatever was sent before it."""
        for n, key in enumerate(keys):
            if n or lead:
                time.sleep(gap)
            self._write(KEYS[key])

    def paste(self, text: str) -> None:
        """Send `text` as one bracketed paste, as a terminal does when the program enabled mode 2004."""
        self._write(PASTE_START + text + PASTE_END)

    def resize(self, columns: int, lines: int) -> None:
        with self._lock:
            self.columns, self.lines = columns, lines
            self._screen.resize(lines, columns)
        fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", lines, columns, 0, 0))
        self.proc.send_signal(signal.SIGWINCH)

    # -- output ------------------------------------------------------------------------------

    def _read(self) -> None:
        while True:
            try:
                data = os.read(self._master, 65536)
            except OSError:  # EIO once every slave descriptor is closed
                data = b""
            if not data:
                self._eof.set()
                return
            with self._lock:
                self.raw += data
                self._stream.feed(data)
                self._last_output = time.monotonic()

    def screen_lines(self, *, styled: bool = False) -> list[str]:
        """The visible rows, right-stripped; with `styled`, `{fg=..,bold}` tags mark style changes."""
        with self._lock:
            screen = self._screen
            return [_render(screen.buffer[y], screen.columns, screen.default_char, styled)
                    for y in range(screen.lines)]

    def scrollback_lines(self, *, styled: bool = False) -> list[str]:
        """Rows that scrolled off the top, oldest first."""
        with self._lock:
            screen = self._screen
            return [_render(row, screen.columns, screen.default_char, styled) for row in screen.scrolled]

    def transcript(self, *, styled: bool = False) -> str:
        """Scrollback then screen, as one text with trailing blank rows dropped."""
        rows = self.scrollback_lines(styled=styled) + self.screen_lines(styled=styled)
        while rows and not rows[-1]:
            rows.pop()
        return "\n".join(rows) + "\n"

    def cursor(self) -> tuple[int, int]:
        with self._lock:
            return self._screen.cursor.y, self._screen.cursor.x

    def mode_on(self, mode: int) -> bool:
        with self._lock:
            return mode in self._screen.mode

    def idle_for(self) -> float:
        with self._lock:
            return time.monotonic() - self._last_output

    # -- waiting -----------------------------------------------------------------------------

    def wait_for(self, condition: Callable[[Terminal], bool], *, timeout: float = 30.0,
                 what: str = "condition") -> None:
        """Poll until `condition(self)` holds; raise `Timeout` with the screen when it does not."""
        deadline = time.monotonic() + timeout
        while True:
            if condition(self):
                return
            if time.monotonic() > deadline:
                raise Timeout(f"timed out after {timeout}s waiting for {what}\n--- screen ---\n{self.transcript()}")
            if self._eof.is_set() and not condition(self):
                time.sleep(0.05)
                if condition(self):
                    return
                raise Timeout(f"program ended while waiting for {what} (exit {self.proc.poll()})\n"
                              f"--- screen ---\n{self.transcript()}")
            time.sleep(0.02)

    def wait_text(self, needle: str | re.Pattern[str], *, timeout: float = 30.0, screen_only: bool = False) -> None:
        """Wait until `needle` (a substring or a pattern) is on the screen or in the scrollback.

        Rows are right-stripped, so a needle that ends in a space never matches at a row's end."""
        def seen(term: Terminal) -> bool:
            text = "\n".join(term.screen_lines()) if screen_only else term.transcript()
            return needle in text if isinstance(needle, str) else bool(needle.search(text))
        self.wait_for(seen, timeout=timeout, what=repr(needle if isinstance(needle, str) else needle.pattern))

    def wait_gone(self, needle: str, *, timeout: float = 30.0) -> None:
        """Wait until `needle` is no longer on the visible screen."""
        self.wait_for(lambda t: needle not in "\n".join(t.screen_lines()), timeout=timeout, what=f"{needle!r} gone")

    def wait_idle(self, ms: int = 300, *, timeout: float = 30.0) -> None:
        """Wait until the program has written nothing for `ms` milliseconds."""
        self.wait_for(lambda t: t.idle_for() * 1000 >= ms, timeout=timeout, what=f"{ms} ms of quiet")

    def wait_exit(self, timeout: float = 30.0) -> int:
        """Wait for the program to exit and its output to drain; return its exit status."""
        code = self.proc.wait(timeout)
        self._eof.wait(5)
        return code

    # -- teardown ----------------------------------------------------------------------------

    def close(self) -> None:
        """End the program's process group (SIGHUP, then SIGKILL) and release the pty."""
        if self.proc.poll() is None:
            for sig, wait in ((signal.SIGHUP, 3.0), (signal.SIGKILL, 3.0)):
                try:
                    os.killpg(self.proc.pid, sig)
                except OSError:
                    break
                try:
                    self.proc.wait(wait)
                    break
                except subprocess.TimeoutExpired:
                    continue
        self._eof.wait(2)
        with contextlib.suppress(OSError):
            os.close(self._master)

    def __enter__(self) -> Terminal:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def keys(names: Iterable[str]) -> str:
    """The bytes the named keys send, joined."""
    return "".join(KEYS[name] for name in names)
