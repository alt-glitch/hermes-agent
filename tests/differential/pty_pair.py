"""What the interactive differentials share: main and this build each in its own run directory (a home, a work
folder, a user home), the fake provider's log of what each sent the model, and the daemons main leaves behind.

Used by test_cli_repl_vs_main.py (the classic prompt's screens against main's) and test_cli_tui_vs_main.py (the
terminal UI against main's REPL, on what reaches the model).
"""

import contextlib
import json
import os
import signal
import time
from pathlib import Path

from tests.e2e import fake_provider
from tests.integration.own_store import link_tree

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


def own_store(run: Path, shared: Path) -> Path:
    """`<run>/store/runtime`: the shared store *shared* (main's, from baseline.env) as a stock install holds it.

    Its entries are linked and its `facts.json` copied, with the cua-driver row a default install records (main's
    pm/packages.py `CuaDriver.default`) when the shared facts lack it: the rewrite's pm take-over drops main's
    `facts.json` from a store it converts, and the store main runs on was rebuilt without that row, so whether
    computer_use was offered depended on what other runs had done to a shared folder. No `uv-cache` sits beside
    it, so main seeds nothing from it.
    """
    store = run / "store" / "runtime"
    if store.exists():
        return store
    store.mkdir(parents=True)
    for entry in shared.iterdir():
        if entry.is_dir():
            (store / entry.name).symlink_to(entry.resolve(), target_is_directory=True)
    facts = json.loads((shared / "facts.json").read_text(encoding="utf-8"))
    if "cua-driver" not in facts["packages"]:
        rows = json.loads((shared / "store.json").read_text(encoding="utf-8"))["entries"]
        for name, row in rows.items():
            if row.get("package") == "cua-driver" and (shared / name).is_dir():
                # Linked file by file: an entry is the store's own folder, never a link out of it.
                (store / name).unlink()
                link_tree((shared / name).resolve(), store / name)
                kept = {key: row[key] for key in ("artifacts", "digest", "target", "version")}
                facts["packages"]["cua-driver"] = {**kept, "entry": name}
    (store / "facts.json").write_text(json.dumps(facts), encoding="utf-8")
    return store
