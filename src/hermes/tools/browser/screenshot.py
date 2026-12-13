"""Loaded by file path inside the browser-harness process (it imports nothing from Hermes), before the
harness star-imports its helpers, so the model's code sees these replacements:

- `capture_screenshot()` asks for a PNG for 10 s, then a JPEG for 60 s: Chrome paints nothing for a
  hidden tab and some cloud browsers never answer a PNG capture of one, where the harness's own helper
  waits out its whole IPC timeout.
- On a browser nobody watches (a cloud session), a new tab, and a hidden tab about to be captured, are
  brought to the front; on the user's own or connected Chrome the tab they look at is left alone.
"""

import base64
import contextlib
import io
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

PNG_DEADLINE_S, JPEG_DEADLINE_S = 10.0, 60.0
NEVER, ALWAYS, IF_CLOUD = "never", "always", "if-cloud"


def _default_path() -> str:
    try:
        from browser_harness import _ipc

        return str(_ipc._TMP / "shot.png")
    except (ImportError, AttributeError):
        return os.path.join(tempfile.gettempdir(), "shot.png")


def _front_if_hidden(cdp: Callable[..., Any], current_tab: Callable[[], dict[str, Any]]) -> None:
    try:
        state = cdp("Runtime.evaluate", expression="document.visibilityState", returnByValue=True)
        if (state.get("result") or {}).get("value") == "hidden":
            cdp("Target.activateTarget", targetId=current_tab()["targetId"])
    except (RuntimeError, OSError, KeyError):
        return


def _save(data: bytes, path: Path, fmt: str) -> None:
    if fmt == "jpeg" and path.name.lower().endswith(".png"):
        from PIL import Image

        Image.open(io.BytesIO(data)).save(path, format="PNG")
        return
    with open(path, "wb") as handle:
        handle.write(data)


def _capture(cdp: Callable[..., Any], current_tab: Callable[[], dict[str, Any]],
             activate: Callable[[], bool]) -> Callable[..., str]:
    def capture_screenshot(path: Any = None, full: bool = False, max_dim: int | None = None) -> str:
        """Save a PNG of the current viewport. Set max_dim=1800 on a 2x display to keep the file under
        the 2000px-per-side limit some image-aware LLMs enforce."""
        path = os.fspath(path or _default_path())
        if activate():
            _front_if_hidden(cdp, current_tab)
        fmt = "png"
        try:
            shot = cdp("Page.captureScreenshot", _response_timeout=PNG_DEADLINE_S, format="png",
                       captureBeyondViewport=full)
        except TimeoutError:
            fmt = "jpeg"
            try:
                shot = cdp("Page.captureScreenshot", _response_timeout=JPEG_DEADLINE_S, format="jpeg", quality=90,
                           captureBeyondViewport=full)
            except TimeoutError as exc:
                raise RuntimeError(f"Page.captureScreenshot timed out (png after {PNG_DEADLINE_S:g}s, "
                                   f"jpeg after {JPEG_DEADLINE_S:g}s)") from exc
        _save(base64.b64decode(shot["data"]), Path(path), fmt)
        if max_dim:
            from PIL import Image

            image = Image.open(path)
            if max(image.size) > max_dim:
                image.thumbnail((max_dim, max_dim))
                image.save(path)
        return path
    return capture_screenshot


def _new_tab(new_tab: Callable[..., Any], cdp: Callable[..., Any], activate: Callable[[], bool]) -> Callable[..., Any]:
    def new_tab_in_front(url: str = "about:blank") -> Any:
        """Open (or reuse a blank) tab, navigate to url, and bring it to the front on a cloud browser."""
        target = new_tab(url)
        if target and activate():
            with contextlib.suppress(RuntimeError, OSError):
                cdp("Target.activateTarget", targetId=target)
        return target
    return new_tab_in_front


def _harness_own(fn: Any) -> bool:
    return callable(fn) and getattr(fn, "__module__", "") == "browser_harness.helpers"


def _daemon_is_cloud() -> bool:
    from browser_harness import admin

    return admin.daemon_browser_kind() == "cloud"


def install(helpers: Any, activate: str) -> None:
    check: Callable[[], bool] = {ALWAYS: lambda: True, IF_CLOUD: _daemon_is_cloud}.get(activate, lambda: False)
    if _harness_own(helpers.capture_screenshot):
        helpers.capture_screenshot = _capture(helpers.cdp, helpers.current_tab, check)
    if activate != NEVER and _harness_own(helpers.new_tab):
        helpers.new_tab = _new_tab(helpers.new_tab, helpers.cdp, check)


LAUNCHER = """\
import importlib.util, runpy
spec = importlib.util.spec_from_file_location('hermes_browser_shot', {path!r})
shot = importlib.util.module_from_spec(spec); spec.loader.exec_module(shot)
import browser_harness.helpers
shot.install(browser_harness.helpers, {activate!r})
runpy.run_module('browser_harness.run', run_name='__main__', alter_sys=True)
"""


def command(python: str, activate: str) -> list[str]:
    """The harness CLI as a launcher that installs these helpers first; the model's code still arrives
    on stdin untouched, so its traceback line numbers are its own."""
    return [python, "-c", LAUNCHER.format(path=os.path.abspath(__file__), activate=activate)]
