"""`hermes clipboard image --out PATH [--json]`: this machine's clipboard image as a PNG file (`main`'s
`hermes_cli/clipboard_cmd.py`). Device-local: no gateway, no session store, no profile files, so a client whose
gateway is remote still reads the clipboard where it runs.

The image is extracted into a private directory beside `--out` and renamed over it, so `--out` is only ever replaced
by a whole image and an existing file survives every failure (`main` 3c8ea50a5c); an overwritten file keeps its mode
(1e82b6df14). Exit 0 written, 1 no image, 3 no clipboard tool, 4 `--out` not writable.
"""

import json
import os
import sys
import tempfile
from enum import IntEnum
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.tools.media.clipboard import Clipboard

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.clipboard import Image


class Outcome(IntEnum):
    WRITTEN = 0
    NO_IMAGE = 1
    NO_TOOL = 3
    WRITE_FAILED = 4


_SIGNATURES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"),
               (b"BM", "image/bmp"), (b"II*\x00", "image/tiff"), (b"MM\x00*", "image/tiff"))


def mime(head: bytes) -> str:
    """The image type by its first bytes (a copied image file arrives byte for byte, not always PNG)."""
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return next((kind for signature, kind in _SIGNATURES if head.startswith(signature)), "application/octet-stream")


def extract(clipboard: Clipboard, dest: Path) -> tuple[Outcome, dict[str, object]]:
    """Write the clipboard image to *dest*: the outcome and the JSON reply."""
    dest = dest.expanduser().absolute()
    written: dict[str, object] | None = None
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not os.access(dest.parent, os.W_OK):
            raise PermissionError("directory is not writable")
        if os.path.lexists(dest) and (dest.is_dir() or not os.access(dest, os.W_OK)):
            raise PermissionError("file is not writable")
        with tempfile.TemporaryDirectory(prefix=".hermes-clipboard-", dir=dest.parent) as private:
            staged = Path(private) / dest.name
            if clipboard.save_image(staged):
                with staged.open("rb") as file:
                    written = {"ok": True, "path": str(dest), "mime": mime(file.read(16)),
                               "bytes": staged.stat().st_size}
                if dest.exists():
                    staged.chmod(dest.stat().st_mode & 0o7777)
                staged.replace(dest)
    except OSError as error:
        return Outcome.WRITE_FAILED, {"ok": False, "reason": "write_failed",
                                      "message": f"cannot write {dest}: {error}"}
    if written is not None:
        return Outcome.WRITTEN, written
    tools = clipboard.tools()
    if not any(clipboard.installed(tool) for tool in tools):
        return Outcome.NO_TOOL, {"ok": False, "reason": "no_tool", "tools": list(tools),
                                 "message": "no clipboard tool found; install one of: " + ", ".join(tools)}
    return Outcome.NO_IMAGE, {"ok": False, "reason": "no_image", "message": "the clipboard holds no image"}


def image(ctx: Context[Image]) -> int:
    outcome, reply = extract(Clipboard(ctx.environ), Path(ctx.args.out))
    if ctx.args.json:
        print(json.dumps(reply))
    elif reply["ok"]:
        print(reply["path"])
    else:
        print(reply["message"], file=sys.stderr)
    return outcome
