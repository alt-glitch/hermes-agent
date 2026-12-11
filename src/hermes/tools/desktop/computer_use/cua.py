"""The cua-driver backend: `cua-driver mcp` over stdio, one driver session per conversation.

A capture picks a target window (an exact pid and window id, an app by name, or the frontmost window;
`app='screen'` is the composited desktop) and remembers it: every input action goes to that sticky
target. Element indices come from the last capture and travel as that snapshot's element tokens, so a
stale index is refused instead of landing on another element.
"""
from __future__ import annotations

import shutil
import sys
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.core.scalars import parse_bool, parse_int
from hermes.tools.desktop.computer_use.driver_client import McpClient
from hermes.tools.exec import child_environ
from hermes.tools.registry.types import ToolContext

FULL_SCREEN = frozenset({"screen", "fullscreen", "full screen", "all"})
NO_TARGET = "No active window — call capture() first."
_MODIFIERS = frozenset({"cmd", "command", "shift", "option", "alt", "ctrl", "control", "fn"})
_KEY_ALIASES = {"command": "cmd", "alt": "option", "control": "ctrl"}
FULL_SCREEN_NOTE = ("full-screen capture has no interactable elements; to act on what you see, call "
                    "capture(app='<AppName>') for that app's clickable element list, or capture(app='desktop') for "
                    "the desktop shell (wallpaper icons / taskbar) with elements")
NO_APP_MATCH = ("<no on-screen window matched app={app!r}; call list_apps to see available app names or bundle IDs "
                "(macOS reports localized names, e.g. '計算機' instead of 'Calculator'; some Linux/Qt apps only "
                "resolve via list_apps metadata)>")


class DriverMissing(RuntimeError):
    pass


@dataclass
class Element:
    index: int
    role: str
    label: str
    bounds: tuple[int, int, int, int]
    token: str | None = None


@dataclass
class Capture:
    mode: str
    width: int = 0
    height: int = 0
    image: str | None = None             # base64
    mime: str = "image/png"
    elements: list[Element] = field(default_factory=list)
    app: str = ""
    title: str = ""
    note: str = ""


@dataclass
class Result:
    ok: bool
    action: str
    message: str = ""
    structured: dict[str, Any] = field(default_factory=dict)
    delivery_mode: str | None = None


def _section(ctx: ToolContext) -> Mapping[str, Any]:
    value = ctx.config.get("computer_use")
    return value if isinstance(value, Mapping) else {}


def driver_command(ctx: ToolContext) -> str:
    """`HERMES_CUA_DRIVER_CMD`, else pm's cua-driver, else one on PATH."""
    override = (ctx.environ.get("HERMES_CUA_DRIVER_CMD") or "").strip()
    if override:
        found = shutil.which(override, path=ctx.environ.get("PATH"))
        if found:
            return found
        raise DriverMissing(f"HERMES_CUA_DRIVER_CMD names {override!r}, which is not an executable on this machine")
    store = (ctx.environ.get("HERMES_RUNTIME_DIR") or "").strip()
    if store:
        import json

        try:
            entry = json.loads((Path(store) / "facts.json").read_text())["packages"]["cua-driver"]["entry"]
            binary = Path(store) / entry / ("cua-driver.exe" if sys.platform == "win32" else "cua-driver")
            if binary.is_file():
                return str(binary)
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if found := shutil.which("cua-driver", path=ctx.environ.get("PATH")):
        return found
    raise DriverMissing("the cua-driver binary is not installed")


def _no_overlay(ctx: ToolContext, env: Mapping[str, str]) -> bool:
    explicit = _section(ctx).get("no_overlay")
    if explicit is not None:
        return parse_bool(explicit, False)
    if sys.platform != "linux":
        return sys.platform == "darwin"
    wsl = bool(env.get("WSL_DISTRO_NAME")) or "microsoft" in _read("/proc/sys/kernel/osrelease").lower()
    x11 = env.get("XDG_SESSION_TYPE") != "wayland" and not env.get("WAYLAND_DISPLAY")
    return wsl or not env.get("DISPLAY") or x11


def _read(path: str) -> str:
    try:
        return Path(path).read_text(errors="replace")
    except OSError:
        return ""


def driver_environ(ctx: ToolContext) -> dict[str, str]:
    """A third-party binary: the allowlisted child environment (TS12), telemetry off unless opted in."""
    env = child_environ(ctx.environ)
    if not parse_bool(_section(ctx).get("cua_telemetry"), False):
        env["CUA_DRIVER_RS_TELEMETRY_ENABLED"] = "0"
    wayland = parse_bool(_section(ctx).get("native_wayland"), False)
    if sys.platform == "linux" and env.get("WAYLAND_DISPLAY") and wayland:
        env["CUA_DRIVER_RS_ENABLE_WAYLAND"] = "1"
    return env


def _text(result: Mapping[str, Any]) -> str:
    return "\n".join(str(c.get("text") or "") for c in result.get("content") or [] if c.get("type") == "text").strip()


def _image(result: Mapping[str, Any]) -> tuple[str | None, str]:
    part = next((c for c in result.get("content") or [] if c.get("type") == "image" and c.get("data")), None)
    return (str(part["data"]), str(part.get("mimeType") or "image/png")) if part else (None, "image/png")


def _elements(raw: Any) -> list[Element]:
    out = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("element_index"), int):
            continue
        frame = item.get("frame") if isinstance(item.get("frame"), dict) else {}
        try:
            bounds = (int(frame.get("x", 0)), int(frame.get("y", 0)), int(frame.get("w", 0)), int(frame.get("h", 0)))
        except (TypeError, ValueError):
            bounds = (0, 0, 0, 0)
        token = item.get("element_token")
        out.append(Element(item["element_index"], str(item.get("role") or ""), str(item.get("label") or ""), bounds,
                           token if isinstance(token, str) and token else None))
    return out


class Cua:
    def __init__(self, ctx: ToolContext) -> None:
        env = driver_environ(ctx)
        argv = [driver_command(ctx), "mcp", *(["--no-overlay"] if _no_overlay(ctx, env) else [])]
        self.client = McpClient(argv, env, str(ctx.cwd))
        self.display = bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))
        self.session = f"hermes-{uuid.uuid4().hex[:12]}"
        self.target: dict[str, Any] | None = None     # {"pid", "window_id", "app"}
        self.tokens: dict[int, str] = {}
        self.ax_max = max(0, parse_int(_section(ctx).get("ax_max_elements"), 200))
        try:
            self.client.start()
        except Exception:
            self.client.close()
            raise
        self._quiet("start_session", {"session": self.session})
        max_dim = parse_int(_section(ctx).get("max_image_dimension"), 1456)
        if max_dim > 0:
            self._quiet("set_config", {"key": "max_image_dimension", "value": max_dim, "session": self.session})

    def _quiet(self, name: str, args: dict[str, Any]) -> None:
        try:
            self.client.call(name, args, timeout=10.0)
        except Exception:
            return

    def close(self) -> None:
        self._quiet("end_session", {"session": self.session})
        self.client.close()

    def call(self, name: str, args: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        if self.client.accepts(name, "session"):
            args.setdefault("session", self.session)
        return self.client.call(name, args, timeout)

    # --- discovery and capture ------------------------------------------------------------

    def windows(self) -> list[dict[str, Any]]:
        found = (self.call("list_windows", {}).get("structuredContent") or {}).get("windows")
        return [w for w in found or [] if isinstance(w, dict) and isinstance(w.get("pid"), int)]

    def apps(self) -> list[dict[str, Any]]:
        found = (self.call("list_apps", {}).get("structuredContent") or {}).get("apps")
        return [a for a in found or [] if isinstance(a, dict)]

    def _pick(self, app: str | None, pid: int | None, window_id: int | None) -> dict[str, Any] | str:
        if pid is not None or window_id is not None:
            if not (isinstance(pid, int) and isinstance(window_id, int) and pid > 0 and window_id > 0):
                return "<capture targeting requires both pid and window_id as positive integers>"
            return {"pid": pid, "window_id": window_id, "app": app or ""}
        windows = sorted(self.windows(), key=lambda w: -int(w.get("z_index") or 0))
        if not windows:
            return ("no DISPLAY is set — X11/XWayland is not reachable from this process"
                    if sys.platform == "linux" and not self.display
                    else "window discovery returned no windows; run `hermes computer-use doctor` (display "
                         "reachability, AX capability)")
        if app:
            wanted = app.strip().lower()
            windows = [w for w in windows if wanted in str(w.get("app_name") or "").lower()
                       or wanted in str(w.get("title") or "").lower()]
            if not windows:
                return NO_APP_MATCH.format(app=app)
        shown = [w for w in windows if w.get("is_on_screen", True)] or windows
        top = shown[0]
        return {"pid": top["pid"], "window_id": top["window_id"], "app": str(top.get("app_name") or app or "")}

    def capture(self, mode: str, app: str | None, pid: int | None, window_id: int | None) -> Capture:
        if app and app.strip().lower() in FULL_SCREEN and pid is None and window_id is None:
            return self._screen()
        target = self._pick(app, pid, window_id)
        if isinstance(target, str):
            self.target, self.tokens = None, {}
            return Capture(mode, title=target)
        self.target, self.tokens = target, {}
        args: dict[str, Any] = {"pid": target["pid"], "window_id": target["window_id"]}
        if self.ax_max:
            args["max_elements"] = self.ax_max
        if self.client.accepts("get_window_state", "tree_format"):
            args["tree_format"] = "elements"
        result = self.call("get_window_state", args)
        if result.get("isError"):
            raise RuntimeError(f"cua-driver get_window_state failed: {_text(result)}")
        structured = result.get("structuredContent") or {}
        elements = [] if mode == "vision" else _elements(structured.get("elements"))
        self.tokens = {e.index: e.token for e in elements if e.token}
        image, mime = _image(result) if mode != "ax" else (None, "image/png")
        width, height = int(structured.get("screenshot_width") or 0), int(structured.get("screenshot_height") or 0)
        app = target["app"] or str(structured.get("app_name") or "")
        return Capture(mode, width, height, image, mime, elements, app, str(structured.get("window_title") or ""))

    def _screen(self) -> Capture:
        self.target, self.tokens = None, {}
        result = self.call("get_desktop_state", {})
        image, mime = _image(result)
        if not image:
            reason = _text(result) or "get_desktop_state returned no image"
            return Capture("vision", title=f"<{reason}>")
        structured = result.get("structuredContent") or {}
        return Capture("vision", int(structured.get("screenshot_width") or structured.get("screen_width") or 0),
                       int(structured.get("screenshot_height") or structured.get("screen_height") or 0), image, mime,
                       [], "screen", "Full screen (composited)", FULL_SCREEN_NOTE)

    # --- input ------------------------------------------------------------------------------

    def act(self, tool: str, args: dict[str, Any], delivery_mode: str | None, *, window: bool = True) -> Result:
        """One input action against the sticky target."""
        if self.target is None:
            return Result(False, tool, NO_TARGET)
        args = {"pid": self.target["pid"], **({"window_id": self.target["window_id"]} if window else {}), **args}
        index = args.get("element_index")
        if isinstance(index, int):
            token = self.tokens.get(index)
            if token and self.client.accepts(tool, "element_token"):
                args["element_token"] = token
                if not self.client.accepts(tool, "element_index"):
                    args.pop("element_index")
            elif not self.client.accepts(tool, "element_index"):
                return Result(False, tool, f"element {index} has no token from the latest capture — call capture first",
                              {"code": "stale_element"})
        if delivery_mode == "foreground":
            if not self.client.accepts(tool, "delivery_mode"):
                return Result(False, tool, "The connected cua-driver action schema does not accept delivery_mode, so "
                              "foreground delivery is unavailable.", {"code": "foreground_unsupported"}, "foreground")
            args["delivery_mode"] = "foreground"
        elif delivery_mode not in (None, "", "background"):
            return Result(False, tool, f"unknown delivery_mode {delivery_mode!r} — use background|foreground.",
                          {"code": "bad_delivery_mode"})
        result = self.call(tool, args)
        structured = result.get("structuredContent") if isinstance(result.get("structuredContent"), dict) else {}
        return Result(not result.get("isError"), tool, _text(result), structured or {}, delivery_mode or None)

    def bring_to_front(self) -> Result:
        if self.target is None:
            return Result(False, "bring_to_front", "Capture an exact target before requesting persistent foreground "
                          "focus.", {"code": "bring_to_front_target_required"})
        result = self.client.call("bring_to_front", {"pid": self.target["pid"], "window_id": self.target["window_id"]})
        return Result(not result.get("isError"), "bring_to_front", _text(result), result.get("structuredContent") or {})

    def focus(self, app: str) -> Result:
        picked = self._pick(app, None, None)
        if isinstance(picked, str):
            self.target, self.tokens = None, {}
            return Result(False, "focus_app", f"No on-screen window found for app '{app}'.")
        self.target, self.tokens = picked, {}
        return Result(True, "focus_app", f"Targeted {picked['app']} (pid {picked['pid']}, window "
                      f"{picked['window_id']}) without raising window.")


def parse_keys(keys: str) -> tuple[str | None, list[str]]:
    """'cmd+s' / 'ctrl-alt-t' into (key, modifiers); the last non-modifier wins."""
    key, modifiers = None, []
    for part in (p.strip().lower() for p in keys.replace("-", "+").split("+") if p.strip()):
        if part in _MODIFIERS:
            modifiers.append(_KEY_ALIASES.get(part, part))
        else:
            key = part
    return key, modifiers
