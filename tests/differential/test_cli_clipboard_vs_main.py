"""`hermes clipboard image` (`hermes clipboard image --out PATH --json`) run by both executables with stand-in
clipboard tools first on PATH: WSL's `powershell.exe`, Wayland's `wl-paste` and X11's `xclip`, each absent, empty,
failing or holding an image (PNG, JPEG, a copied image file, bytes that are no image). `--out` is new, nested, an
existing private file, inside a read-only folder, or a folder.

Compared: stdout, stderr, the exit code, and what `--out` holds afterwards (bytes and mode). The scenarios are the
edges `main`'s fixes name (an existing `--out` survives a failure, 3c8ea50a5c; an overwritten file keeps its mode,
1e82b6df14; a non-PNG payload that cannot be converted is refused, 8db544b4d0) plus a seeded sample of the rest.
"""

import base64
import io
import itertools
import random
import stat
from pathlib import Path
from typing import NamedTuple

import pytest
from cli_pair import run
from main_tree import requires_main
from PIL import Image

pytestmark = requires_main

POWERSHELL = ("absent", "fails", "png", "drop-jpeg", "bad-base64")
WAYLAND = ("absent", "png", "jpeg", "garbage", "text-only")
XCLIP = ("absent", "no-image", "png")
OUT = ("fresh", "nested", "private", "read-only", "folder")


class Case(NamedTuple):
    powershell: str
    wayland: str
    display: bool
    xclip: str
    out: str
    json: bool

    @property
    def id(self) -> str:
        return "-".join((self.powershell, self.wayland, "wl" if self.display else "x11", self.xclip, self.out,
                         "json" if self.json else "text"))


EDGES = [
    Case("absent", "absent", False, "absent", "fresh", True),        # no tool at all: exit 3
    Case("absent", "absent", True, "absent", "fresh", False),
    Case("fails", "absent", False, "no-image", "fresh", True),       # tools, no image: exit 1
    Case("png", "absent", False, "absent", "nested", True),          # WSL WinForms image
    Case("drop-jpeg", "absent", False, "absent", "fresh", True),     # a copied JPEG file stays JPEG
    Case("bad-base64", "absent", False, "png", "fresh", True),       # broken reply falls through to X11
    Case("absent", "jpeg", True, "absent", "fresh", True),           # Wayland JPEG converted to PNG
    Case("absent", "garbage", True, "png", "fresh", True),           # unconvertible payload refused, X11 next
    Case("absent", "garbage", True, "absent", "private", True),      # ... and the existing file is kept
    Case("absent", "png", False, "png", "fresh", True),              # no WAYLAND_DISPLAY: wl-paste unused
    Case("absent", "text-only", True, "no-image", "fresh", False),
    Case("png", "absent", False, "absent", "private", True),         # overwrite keeps mode 0600
    Case("png", "absent", False, "absent", "read-only", True),       # exit 4, file kept
    Case("png", "absent", False, "absent", "folder", False),
    Case("fails", "absent", False, "absent", "read-only", False),
]
_rng = random.Random(1213)
SAMPLE = _rng.sample([Case(*combo) for combo in itertools.product(POWERSHELL, WAYLAND, (False, True), XCLIP, OUT,
                                                                   (True, False))], 12)
CASES = EDGES + [case for case in SAMPLE if case not in EDGES]


def _image(kind: str) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (3, 2), (200, 30, 90)).save(buffer, kind)
    return buffer.getvalue()


def _script(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def _tools(bin_dir: Path, data: Path, case: Case) -> None:
    bin_dir.mkdir(parents=True)
    data.mkdir(parents=True)
    (data / "png").write_bytes(_image("PNG"))
    (data / "jpeg").write_bytes(_image("JPEG"))
    (data / "png.b64").write_text(base64.b64encode(_image("PNG")).decode())
    (data / "jpeg.b64").write_text(base64.b64encode(_image("JPEG")).decode())
    (data / "garbage").write_bytes(b"GIF8 but not really an image")
    ps = {"fails": "exit 1\n",
          "png": f'case "$*" in *Windows.Forms*) cat {data}/png.b64;; *) exit 1;; esac\n',
          "drop-jpeg": f'case "$*" in *FileDropList*) cat {data}/jpeg.b64;; *) exit 1;; esac\n',
          "bad-base64": "echo '!!not base64!!'\n"}
    if case.powershell in ps:
        _script(bin_dir / "powershell.exe", ps[case.powershell])
    offers = {"png": ("image/png", "png"), "jpeg": ("image/jpeg", "jpeg"), "garbage": ("image/gif", "garbage"),
              "text-only": ("text/plain", "garbage")}
    if case.wayland in offers:
        mime, payload = offers[case.wayland]
        _script(bin_dir / "wl-paste", f'if [ "$1" = --list-types ]; then printf "text/plain\\n{mime}\\n"; '
                                      f'else cat {data}/{payload}; fi\n')
    if case.xclip == "no-image":
        _script(bin_dir / "xclip", 'case "$*" in *TARGETS*) printf "TARGETS\\nUTF8_STRING\\n";; *) exit 1;; esac\n')
    elif case.xclip == "png":
        _script(bin_dir / "xclip", f'case "$*" in *TARGETS*) printf "TARGETS\\nimage/png\\n";; '
                                   f'*) cat {data}/png;; esac\n')


def _out(root: Path, kind: str) -> Path:
    folder = root / "out"
    folder.mkdir()
    if kind == "nested":
        return folder / "a" / "b" / "shot.png"
    if kind == "folder":
        (folder / "shot.png").mkdir()
    if kind in ("private", "read-only"):
        (folder / "shot.png").write_bytes(b"old")
        (folder / "shot.png").chmod(0o600)
    if kind == "read-only":
        folder.chmod(0o500)
    return folder / "shot.png"


def _side(root: Path, side: str, case: Case) -> tuple[object, ...]:
    _tools(root / "bin", root / "data", case)
    out = _out(root, case.out)
    environ = {"PATH": f"{root / 'bin'}:/usr/bin:/bin"}
    if case.display:
        environ["WAYLAND_DISPLAY"] = "wayland-0"
    argv = ["clipboard", "image", "--out", str(out), *(["--json"] if case.json else [])]
    try:
        ran = run(side, argv, root, environ)
    finally:
        (root / "out").chmod(0o700)
    held = (out.read_bytes(), stat.S_IMODE(out.stat().st_mode)) if out.is_file() else None
    leftovers = sorted(p.name for p in out.parent.iterdir() if p.name.startswith(".hermes-clipboard-")) \
        if out.parent.is_dir() else []
    return ran.out, ran.err, ran.code, held, leftovers


@pytest.mark.parametrize("case", CASES, ids=[case.id for case in CASES])
def test_clipboard_image_matches_main(tmp_path: Path, case: Case) -> None:
    ours = _side(tmp_path / "new", "new", case)
    mains = _side(tmp_path / "main", "main", case)
    assert ours == mains


def test_bare_and_missing_out_are_usage_errors(tmp_path: Path) -> None:
    for argv in (["clipboard"], ["clipboard", "image"], ["clipboard", "paste"]):
        ours, mains = run("new", argv, tmp_path / "new"), run("main", argv, tmp_path / "main")
        assert (ours.out, ours.err, ours.code) == (mains.out, mains.err, mains.code)
