"""The clipboard image of this machine, written to a file as PNG (`main`'s `hermes_cli/clipboard.py`).

No Python dependency reads a clipboard on every OS, so each platform runs its own tool: macOS `pngpaste`, then
`osascript` (a bitmap, else a Finder file copy); Windows `powershell`/`pwsh`; Linux under WSL `powershell.exe`, then
Wayland `wl-paste`, then X11 `xclip`, in that order (a failed WSL read falls through: WSLg may serve the others).

`save_image` only ever leaves a complete image at *dest*: every tool writes into it and a failed step removes what it
left. A non-PNG payload (Wayland JPEG/GIF/WebP/BMP, a copied image file) is converted with Pillow, else ImageMagick,
and checked for the PNG signature afterwards (`main` 8db544b4d0). Probes get a closed stdin (d264b2bbc9).
"""

import base64
import binascii
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

from PIL import Image, UnidentifiedImageError

from hermes.core.platform import Search, find, is_executable_file, is_wsl
from hermes.core.units import Seconds, seconds

PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
IMAGE_SUFFIXES: Final = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff", ".tif"})
_WAYLAND_PREFERENCE: Final = ("image/png", "image/jpeg", "image/bmp", "image/gif", "image/webp")
_PS_FLAGS: Final = ("-NoProfile", "-NonInteractive")
# How long each kind of tool run may take (`main`'s values): a probe, a pipe or conversion, a PowerShell extraction.
_PROBE: Final = seconds(3)
_SHORT: Final = seconds(5)
_EXTRACT: Final = seconds(15)
_DROP_SUFFIXES: Final = ",".join(f"'{suffix}'" for suffix in sorted(IMAGE_SUFFIXES))
_DROP_HIT: Final = ("try { $files = Get-Clipboard -Format FileDropList -ErrorAction Stop;"
                    f"$exts = @({_DROP_SUFFIXES});"
                    "$hit = $files | Where-Object { $exts -contains ([System.IO.Path]::GetExtension($_)"
                    ".ToLowerInvariant()) } | Select-Object -First 1;")
# Each PowerShell script prints the clipboard image as base64 PNG, or exits non-zero: WinForms, then
# Get-Clipboard -Format Image (a System.Drawing image or a WPF bitmap), then a copied image file.
_PS_EXTRACTS: Final = (
    "Add-Type -AssemblyName System.Windows.Forms;Add-Type -AssemblyName System.Drawing;"
    "$img = [System.Windows.Forms.Clipboard]::GetImage();if ($null -eq $img) { exit 1 }"
    "$ms = New-Object System.IO.MemoryStream;$img.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png);"
    "[System.Convert]::ToBase64String($ms.ToArray())",
    "try { Add-Type -AssemblyName System.Drawing;Add-Type -AssemblyName PresentationCore;"
    "Add-Type -AssemblyName WindowsBase;$img = Get-Clipboard -Format Image -ErrorAction Stop;"
    "if ($null -eq $img) { exit 1 }$ms = New-Object System.IO.MemoryStream;"
    "if ($img -is [System.Drawing.Image]) {$img.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)"
    "} elseif ($img -is [System.Windows.Media.Imaging.BitmapSource]) {"
    "$enc = New-Object System.Windows.Media.Imaging.PngBitmapEncoder;"
    "$enc.Frames.Add([System.Windows.Media.Imaging.BitmapFrame]::Create($img));$enc.Save($ms)"
    "} else { exit 2 }[System.Convert]::ToBase64String($ms.ToArray())} catch { exit 1 }",
    _DROP_HIT + "if ($null -eq $hit) { exit 1 }"
    "[System.Convert]::ToBase64String([System.IO.File]::ReadAllBytes($hit))} catch { exit 1 }",
)
_OSA_PNG: Final = """try
  set imgData to the clipboard as «class PNGf»
  set f to open for access POSIX file "{dest}" with write permission
  write imgData to f
  close access f
on error
  return "fail"
end try
"""


class Clipboard:
    """The clipboard tools of one machine: its platform, whether it is WSL, and the environment children get."""

    def __init__(self, environ: Mapping[str, str], *, platform: str = sys.platform, wsl: bool | None = None) -> None:
        self.environ = dict(environ)
        self.platform = platform
        self.wsl = is_wsl() if wsl is None and platform not in ("darwin", "win32") else bool(wsl)
        self._search = Search.for_child(self.environ)

    def tools(self) -> tuple[str, ...]:
        """The programs `save_image` tries here, in order, installed or not."""
        if self.platform == "darwin":
            return ("pngpaste", "osascript")
        if self.platform == "win32":
            return ("powershell", "pwsh")
        return tuple(tool for tool, enabled in (("powershell.exe", self.wsl),
                                                ("wl-paste", bool(self.environ.get("WAYLAND_DISPLAY"))),
                                                ("xclip", True)) if enabled)

    def installed(self, tool: str) -> bool:
        return self.locate(tool) is not None

    def locate(self, tool: str) -> str | None:
        return find(tool, self._search, None, is_executable_file)

    def save_image(self, dest: Path) -> bool:
        """Write the clipboard image to *dest* as PNG; False (and nothing at *dest*) when there is none."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        steps: tuple[Callable[[Path], bool], ...]
        if self.platform == "darwin":
            steps = (self._pngpaste, self._osascript)
        elif self.platform == "win32":
            steps = (self._windows,)
        else:
            steps = tuple(step for step, enabled in ((self._wsl, self.wsl),
                                                     (self._wayland, bool(self.environ.get("WAYLAND_DISPLAY"))),
                                                     (self._xclip, True)) if enabled)
        return any(step(dest) for step in steps)

    # -- running a tool ------------------------------------------------------------------------------------------

    def _run(self, argv: list[str], timeout: Seconds) -> subprocess.CompletedProcess[str] | None:
        """A text-mode run with a closed stdin; None when the program is missing, times out or cannot start."""
        program = self.locate(argv[0])
        if program is None:
            return None
        try:
            return subprocess.run([program, *argv[1:]], env=self.environ, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError):
            return None

    def _pipe(self, argv: list[str], dest: Path) -> bool:
        """The program's stdout into *dest*; True when it exited 0 and wrote something."""
        program = self.locate(argv[0])
        if program is None:
            return False
        try:
            with dest.open("wb") as out:
                done = subprocess.run([program, *argv[1:]], env=self.environ, stdin=subprocess.DEVNULL,
                                      stdout=out, stderr=subprocess.DEVNULL, timeout=_SHORT, check=False)
        except (OSError, subprocess.SubprocessError):
            done = None
        if done is not None and done.returncode == 0 and _nonempty(dest):
            return True
        dest.unlink(missing_ok=True)
        return False

    # -- macOS ---------------------------------------------------------------------------------------------------

    def _pngpaste(self, dest: Path) -> bool:
        done = self._run(["pngpaste", str(dest)], _PROBE)
        return done is not None and done.returncode == 0 and _nonempty(dest)

    def _osa(self, expression: str, timeout: Seconds = _PROBE) -> str:
        done = self._run(["osascript", "-e", expression], timeout)
        return done.stdout if done is not None and done.returncode == 0 else ""

    def _osascript(self, dest: Path) -> bool:
        """A bitmap on the pasteboard, else a Finder file copy (`main` 045778e3f9): one `clipboard info` listing
        decides, because reading the file url is a content access (1e32d86ee4)."""
        info = self._osa("clipboard info")
        if "«class PNGf»" not in info and "«class TIFF»" not in info:
            return "«class furl»" in info and self._copied_file(dest)
        done = self._run(["osascript", "-e", _OSA_PNG.format(dest=dest)], _SHORT)
        return done is not None and done.returncode == 0 and "fail" not in done.stdout and _nonempty(dest)

    def _copied_file(self, dest: Path) -> bool:
        source = Path(self._osa("POSIX path of (the clipboard as «class furl»)").strip())
        if source.suffix.lower() not in IMAGE_SUFFIXES or not source.is_file():
            return False
        try:
            shutil.copyfile(source, dest)
        except OSError:
            dest.unlink(missing_ok=True)
            return False
        return self.as_png(dest)

    # -- Windows and WSL -----------------------------------------------------------------------------------------

    def _windows(self, dest: Path) -> bool:
        shell = next((name for name in ("powershell", "pwsh") if self._answers(name)), None)
        return shell is not None and self._powershell(shell, dest)

    def _answers(self, shell: str) -> bool:
        done = self._run([shell, *_PS_FLAGS, "-Command", "echo ok"], _SHORT)
        return done is not None and done.returncode == 0 and "ok" in done.stdout

    def _wsl(self, dest: Path) -> bool:
        return self._powershell("powershell.exe", dest)

    def _powershell(self, shell: str, dest: Path) -> bool:
        """Each extraction script in turn; a missing shell ends the chain (every script needs it)."""
        if not self.installed(shell):
            return False
        for script in _PS_EXTRACTS:
            done = self._run([shell, *_PS_FLAGS, "-Command", script], _EXTRACT)
            if done is None or done.returncode != 0 or not done.stdout.strip():
                continue
            try:
                dest.write_bytes(base64.b64decode(done.stdout.strip(), validate=True))
            except (binascii.Error, OSError):
                dest.unlink(missing_ok=True)
                continue
            if _nonempty(dest):
                return True
        return False

    # -- Wayland and X11 -----------------------------------------------------------------------------------------

    def _wayland(self, dest: Path) -> bool:
        listed = self._run(["wl-paste", "--list-types"], _PROBE)
        offered = listed.stdout.splitlines() if listed is not None and listed.returncode == 0 else []
        mime = next((m for m in _WAYLAND_PREFERENCE if m in offered), None)
        if mime is None or not self._pipe(["wl-paste", "--type", mime], dest):
            return False
        return mime == "image/png" or self.as_png(dest)

    def _xclip(self, dest: Path) -> bool:
        targets = self._run(["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"], _PROBE)
        if targets is None or "image/png" not in targets.stdout:
            return False
        return self._pipe(["xclip", "-selection", "clipboard", "-t", "image/png", "-o"], dest)

    # -- conversion ------------------------------------------------------------------------------------------------

    def as_png(self, path: Path) -> bool:
        """True when *path* holds a PNG afterwards (Pillow, else ImageMagick's `convert`); a file that cannot be
        made one is removed."""
        if is_png(path):
            return True
        try:
            with Image.open(path) as image:
                image.load()
                converted = image.copy()
            converted.save(path, "PNG")
        except (UnidentifiedImageError, OSError, ValueError):
            self._magick(path)
        if is_png(path):
            return True
        path.unlink(missing_ok=True)
        return False

    def _magick(self, path: Path) -> None:
        staged = path.with_suffix(".bmp")
        try:
            path.rename(staged)
        except OSError:
            return
        done = self._run(["convert", str(staged), "png:" + str(path)], _SHORT)
        if done is not None and done.returncode == 0 and _nonempty(path):
            staged.unlink(missing_ok=True)
        else:
            staged.replace(path)


def _nonempty(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def is_png(path: Path) -> bool:
    try:
        with path.open("rb") as file:
            return file.read(len(PNG_SIGNATURE)) == PNG_SIGNATURE
    except OSError:
        return False
