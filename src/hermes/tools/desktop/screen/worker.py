"""The private display child. It connects only to the X server it started for this gateway.

Only this child needs Xlib. It has a disposable HOME, no inherited desktop bus and a pipe to its
owner. EOF (including a gateway crash) closes the display. Never pass display pixels to stdout
except in reply to a frame request on the private pipe.
"""

import base64
import ctypes
import io
import json
import os
import re
import secrets
import select
import shutil
import signal
import struct
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tkinter import Tk


def seat_environment(root: Path, display: str) -> dict[str, str]:
    return {"DISPLAY": display, "XAUTHORITY": str(root / "Xauthority"),
            "HOME": str(root), "XDG_RUNTIME_DIR": str(root), "XDG_SESSION_TYPE": "x11"}


def worker_environment(root: Path, display: str) -> dict[str, str]:
    return {"PATH": os.defpath, "LANG": "C.UTF-8", **seat_environment(root, display)}


def _authority(path: Path) -> None:
    # An Xauthority FamilyWild record for the local server's private cookie.
    cookie = secrets.token_bytes(16)
    protocol = b"MIT-MAGIC-COOKIE-1"
    with path.open("xb") as out:
        out.write(struct.pack(">HHHH", 65535, 0, 0, len(protocol)) + protocol + struct.pack(">H", len(cookie)) + cookie)


class _Seat:
    """Only the observer that holds control gets to submit events. Release every depressed
    button and key on hand-back, even if the viewer disconnected in the middle of a drag."""

    def __init__(self, display: str) -> None:
        self.x = ctypes.CDLL("libX11.so.6")
        self.xt = ctypes.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.x.XStringToKeysym.restype = ctypes.c_ulong
        handle = self.x.XOpenDisplay(display.encode("ascii"))
        if not handle:
            raise OSError("Cannot open private display")
        self.handle = ctypes.c_void_p(handle)
        self.keys: set[int] = set()
        self.buttons = 0

    def pointer(self, x: int, y: int, buttons: int, scroll: int) -> None:
        if x >= 0:
            self.xt.XTestFakeMotionEvent(self.handle, 0, x, y, 0)
        for bit, button in ((1, 1), (2, 3), (4, 2)):
            if (self.buttons ^ buttons) & bit:
                self.xt.XTestFakeButtonEvent(self.handle, button, int(bool(buttons & bit)), 0)
        self.buttons = buttons
        if scroll:
            for pressed in (1, 0):
                self.xt.XTestFakeButtonEvent(self.handle, 4 if scroll < 0 else 5, pressed, 0)

    def key(self, name: str, pressed: bool) -> None:
        # Printable keysyms are their Latin-1 code points. Named navigation keys use X names.
        symbol = ord(name) if len(name) == 1 else self.x.XStringToKeysym(name.encode("ascii"))
        code = self.x.XKeysymToKeycode(self.handle, ctypes.c_ulong(symbol)) if symbol else 0
        if code:
            if pressed:
                self.keys.add(code)
            else:
                self.keys.discard(code)
            self.xt.XTestFakeKeyEvent(self.handle, code, int(pressed), 0)

    def release(self) -> None:
        self.pointer(-1, -1, 0, 0)
        for code in self.keys:
            self.xt.XTestFakeKeyEvent(self.handle, code, 0, 0)
        self.keys.clear()

    def flush(self) -> None:
        self.x.XSync(self.handle, 0)

    def paste(self) -> None:
        self.release()
        self.key("Control_L", True)
        self.key("v", True)
        self.release()
        self.flush()


def _clipboard(display: str, text: str) -> Tk | None:
    """Serve only the private X server's CLIPBOARD selection. No file or argv carries the text."""
    try:
        from tkinter import TclError, Tk
    except ImportError:
        return None
    try:
        root = Tk(screenName=display)
        root.tk.call("encoding", "system", "utf-8")
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()
        return root
    except TclError:
        return None


def _run(display: str) -> None:
    from PIL import ImageGrab

    seat = _Seat(display)
    print(display, flush=True)
    clipboard = None
    while True:
        # X selections are delivered by the owning process on request. Pump
        # events only while this controller has explicitly supplied text.
        if clipboard is not None:
            clipboard.update()
            if not select.select([sys.stdin], [], [], 0.025)[0]:
                continue
        line = sys.stdin.readline()
        if not line:
            break
        if line in ("frame\n", "thumbnail\n"):
            # An explicit xdisplay disables Pillow's OS screenshot fallbacks.
            picture = ImageGrab.grab(xdisplay=display)
            if line == "thumbnail\n":
                picture.thumbnail((320, 240))
            buffer = io.BytesIO()
            picture.save(buffer, format="JPEG", quality=82)
            print(base64.b64encode(buffer.getvalue()).decode("ascii"), flush=True)
            continue
        if line == "release\n" or line.startswith("paste "):
            seat.release()
            if clipboard is not None:
                clipboard.clipboard_clear()
                clipboard.selection_clear(selection="CLIPBOARD")
                clipboard.update()
                clipboard.destroy()
                clipboard = None
            if line.startswith("paste "):
                clipboard = _clipboard(display, base64.b64decode(line[6:]).decode("utf-8"))
                line = ""
                if clipboard is None:
                    print("unsupported", flush=True)
                    continue
                seat.paste()
        else:
            for event in json.loads(line):
                if event["key"]:
                    seat.key(event["key"], event["pressed"])
                else:
                    seat.pointer(event["x"], event["y"], event["buttons"], event["scroll"])
        seat.flush()
        print("ok", flush=True)


def _stop(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def main() -> None:
    os.umask(0o077)
    # Never let an inherited session select the destination of a tool, viewer or input event.
    root = Path.cwd()
    display = sys.argv[2]
    if not sys.flags.isolated or not re.fullmatch(r":[1-4][0-9]{4}", display) or (
            dict(os.environ) != worker_environment(root, display)):
        raise OSError("The private display must start in an isolated worker environment.")
    auth = root / "Xauthority"
    _authority(auth)
    # This worker is single threaded. Bind the server lifetime to it in the kernel
    # too: SIGKILL or a native Xlib failure cannot run our Python finally block.
    parent = os.getpid()
    libc = ctypes.CDLL(None)

    def die_with_worker() -> None:
        if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0 or os.getppid() != parent:  # PR_SET_PDEATHSIG
            os._exit(1)

    server = subprocess.Popen(["Xvfb", display, "-displayfd", "1", "-screen", "0", sys.argv[1] + "x24",
                               "-auth", str(auth), "-nolisten", "tcp", "-noreset"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, preexec_fn=die_with_worker)
    desktop = None
    try:
        assert server.stdout is not None
        number = server.stdout.readline(16).strip()
        if number != display[1:].encode("ascii") or server.poll() is not None:
            raise OSError("Xvfb did not publish a display")
        if shutil.which("xfce4-session") and shutil.which("dbus-run-session"):
            desktop = subprocess.Popen(["dbus-run-session", "--", "xfce4-session"],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, preexec_fn=die_with_worker)
        elif shutil.which("xsetroot"):
            subprocess.run(["xsetroot", "-solid", "#202934"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        _run(display)
    finally:
        if desktop:
            _stop(desktop)
        _stop(server)


if __name__ == "__main__":
    main()
