"""What the interactive differentials share: main and this build each in its own run directory (a home, a work
folder, a user home), the fake provider's log of what each sent the model, and the daemons main leaves behind.

Used by test_cli_repl_vs_main.py (the classic prompt's screens against main's) and test_cli_tui_vs_main.py (the
terminal UI against main's REPL, on what reaches the model).
"""

import contextlib
import os
import signal
import time
from pathlib import Path

from tests.e2e import fake_provider

COLUMNS, LINES = 100, 30
ANSWERED = "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n"
KEY_GAP = 0.15  # slower than main's paste-burst window (50 ms), so a key counts as typed, not pasted


def stop_daemons(root: Path) -> None:
    """End processes whose HERMES_HOME lies under `root` (main's per-home gateway daemon)."""
    marker = b"HERMES_HOME=" + str(root).encode()

    def holders() -> list[int]:
        found = []
        for environ in Path("/proc").glob("[0-9]*/environ"):
            with contextlib.suppress(OSError):
                if any(v.startswith(marker) for v in environ.read_bytes().split(b"\0")):
                    found.append(int(environ.parent.name))
        return found

    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in holders():
            with contextlib.suppress(OSError):
                os.kill(pid, sig)
        deadline = time.monotonic() + 15
        while holders() and time.monotonic() < deadline:
            time.sleep(0.2)


def model_requests(run: Path) -> list[dict]:
    """The conversation requests the model received in *run* (tools offered: not a title or a summary)."""
    return [r["body"] for r in fake_provider.requests(run / "requests.jsonl")
            if r["path"].rstrip("/").endswith("/chat/completions") and r["body"].get("tools")]


def user_texts(body: dict) -> list[str]:
    texts = []
    for message in body.get("messages", []):
        if message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, list):
                content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
            texts.append(str(content))
    return texts
