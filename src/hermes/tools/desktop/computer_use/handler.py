"""computer_use: drive the desktop through cua-driver.

Order of every call: hard blocks (input that ends the user's session or pipes a download into a shell,
refused whatever the approval level), then approval for anything that changes the screen (scope
`cua:<action>:<background|foreground>`, plus `bring_to_front` for a persistent focus change), then the
backend, then the action. Results carry cua-driver's verdict as the next step of the verify, then
escalate ladder. A capture's image is written to the media cache (`screenshot_path`) and, where the model
sees pictures in a tool result (`ToolContext.pictures`), handed to it beside the text; a frame identical
to the previous one for the same target is reported as unchanged.
"""

import base64
import hashlib
import json
import re
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.core import fs, units
from hermes.core.scalars import parse_bool
from hermes.tools.desktop.computer_use.cua import Capture, Cua, DriverMissing, Element, Result, parse_keys
from hermes.tools.desktop.computer_use.device_driver import DeviceDriver, DeviceShell, Shell
from hermes.tools.device.backend import DeviceBackend
from hermes.tools.exec.environment import device_environment
from hermes.tools.questions.types import Approval, ApprovalReply, NoReply
from hermes.tools.registry.types import ImagePart, Status, TextPart, ToolContext, ToolOutcome

_STATE = "computer_use"
_FRAME = "computer_use.frame"
_MAX_ELEMENTS, _MAX_LABEL, _MAX_FILES, _DEDUP_STREAK = 100, 120, 20, 2
_KEY_ALIASES = {"command": "cmd", "control": "ctrl", "alt": "option", "⌘": "cmd", "⌥": "option",
                "windows": "win", "super": "win", "meta": "win"}
BLOCKED_KEYS = (frozenset({"cmd", "shift", "backspace"}), frozenset({"cmd", "option", "backspace"}),
                frozenset({"cmd", "ctrl", "q"}), frozenset({"cmd", "shift", "q"}),
                frozenset({"cmd", "option", "shift", "q"}), frozenset({"win", "l"}),
                frozenset({"ctrl", "option", "delete"}), frozenset({"ctrl", "option", "del"}),
                frozenset({"option", "f4"}))
BLOCKED_TEXT = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"curl\s+[^|]*\|\s*bash", r"curl\s+[^|]*\|\s*sh", r"wget\s+[^|]*\|\s*bash", r"\bsudo\s+rm\s+-[rf]",
    r"\brm\s+-rf\s+/\s*$", r":\s*\(\)\s*\{\s*:\|:\s*&\s*\}"))
_INPUT = frozenset({"click", "double_click", "right_click", "middle_click", "drag", "scroll", "type", "key",
                    "set_value"})
_DESTRUCTIVE = _INPUT | {"focus_app"}
_READS = frozenset({"capture", "wait", "list_apps", "list_windows"})
_SUGGEST = {"hotkey": "key", "press_key": "key", "keypress": "key", "key_combo": "key", "shortcut": "key",
            "type_text": "type", "input_text": "type", "screenshot": "capture", "get_window_state": "capture",
            "left_click": "click", "mouse_click": "click"}
_STOP = (" The user has NOT consented to this action. Do NOT retry it, do NOT rephrase it, and do NOT attempt the "
         "same outcome via a different path.")


@dataclass
class OnDevice:
    """The user's computer's driver session (`device="user"`) and its shell as the call in progress (or the last
    one) reaches it."""

    cua: Cua | None = None
    shell: Shell | None = None

    def current_shell(self) -> Shell:
        if self.shell is None:
            raise RuntimeError("the user's computer is not connected to this chat")
        return self.shell


@dataclass
class Desktop:
    """One conversation's driver sessions: this host's, and the user's computer's."""

    backend: Cua | None = None
    device: OnDevice = field(default_factory=OnDevice)
    lock: threading.RLock = field(default_factory=threading.RLock)

    def close(self) -> None:
        with self.lock:
            backends, self.backend, self.device.cua = (self.backend, self.device.cua), None, None
        for backend in backends:
            if backend is not None:
                backend.close()

    def drop(self, backend: Cua) -> None:
        """*backend*'s driver died: the next call starts a fresh one."""
        with self.lock:
            if self.backend is backend:
                self.backend = None
            if self.device.cua is backend:
                self.device.cua = None
        backend.close()


@dataclass
class Frame:
    """The last screenshot the model was shown (one epoch: after a compaction or rewind the next one is sent whole)."""

    last: tuple[str, tuple[str, str], int] | None = None      # (digest, target, streak)


def _desktop(ctx: ToolContext) -> Desktop:
    found = ctx.state.extra.get(_STATE)
    if isinstance(found, Desktop):
        return found
    made = ctx.state.extra.setdefault(_STATE, Desktop())
    if made is not found:
        ctx.state.on_close(made.close)
    return made


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _canon(keys: str) -> frozenset[str]:
    return frozenset(_KEY_ALIASES.get(p, p) for p in (q.strip().lower() for q in re.split(r"\s*[+\-]\s*", keys)) if p)


def hard_block(action: str, args: dict[str, Any]) -> str | None:
    """`main`'s floors: refused before any approval is asked."""
    if action == "type" and (hit := next((p.pattern for p in BLOCKED_TEXT if p.search(str(args.get("text", "")))),
                                         None)):
        return _dump({"error": f"blocked pattern in type text: {hit!r}",
                      "hint": "Dangerous shell patterns cannot be typed via computer_use."})
    if action == "key" and (combo := next((b for b in BLOCKED_KEYS if b <= _canon(str(args.get("keys", "")))), None)):
        return _dump({"error": f"blocked key combo: {sorted(combo)}",
                      "hint": "Destructive system shortcuts are hard-blocked."})
    if args.get("bring_to_front") and args.get("delivery_mode") != "foreground":
        return _dump({"error": "bring_to_front requires delivery_mode='foreground'",
                      "code": "bring_to_front_requires_foreground"})
    return None


def _summary(action: str, args: dict[str, Any]) -> str:
    foreground = args.get("delivery_mode") == "foreground"
    fg = " [FOREGROUND — briefly raises the window / changes focus]" if foreground else ""
    if action in ("click", "double_click", "right_click", "middle_click"):
        where = (f" element #{args['element']}" if args.get("element") is not None
                 else f" at {tuple(args['coordinate'])}" if args.get("coordinate") else "")
        return f"{action}{where}{fg}"
    text = str(args.get("text", ""))
    return {"type": f"type {text[:60]!r}" + ("..." if len(text) > 60 else "") + fg,
            "key": f"key {args.get('keys', '')!r}{fg}",
            "scroll": f"scroll {args.get('direction', '?')} x{args.get('amount', 3)}{fg}",
            "drag": f"drag {args.get('from_element') or args.get('from_coordinate')} → "
                    f"{args.get('to_element') or args.get('to_coordinate')}{fg}",
            "focus_app": f"focus {args.get('app', '')!r}" + (" (raise)" if args.get("raise_window") else "")
            }.get(action, action + fg)


_UNATTENDED = {  # context -> (approvals.<key>, why nobody can approve, where the setting applies)
    "single_query": ("single_query_mode", "single-query mode (-q) runs without a user present to approve it",
                     "in single-query mode"),
    "cron": ("cron_mode", "cron jobs run without a user present to approve it", "in cron jobs"),
    "unattended": ("unattended_mode", "this session runs on an unattended platform ({platform}) with no user present "
                   "to approve it", "on unattended platforms"),
}
_UNATTENDED_PLATFORMS = frozenset({"webhook", "msgraph_webhook", "api_server"})


def _unattended(ctx: ToolContext) -> list[tuple[str, bool]]:
    """(context, `approvals.<ctx>_mode` says approve) for each context with nobody to answer."""
    approvals = ctx.config.get("approvals")
    approvals = approvals if isinstance(approvals, dict) else {}
    names = (["single_query"] if ctx.oneshot else []) + (
        ["cron"] if ctx.approvals_platform == "cron" else ["unattended"]
        if ctx.approvals_platform in _UNATTENDED_PLATFORMS else [])
    words = ("approve", "off", "allow", "yes")
    return [(n, str(approvals.get(_UNATTENDED[n][0], "deny")).strip().lower() in words) for n in names]


def _bypassed(ctx: ToolContext, key: str) -> bool:
    """/yolo, `approvals.mode: off`, a session grant or a `command_allowlist` entry."""
    mode = ctx.config.get("approvals.mode")
    allowlist = ctx.config.get("command_allowlist")
    return (ctx.state.approvals.yolo or parse_bool(ctx.environ.get("HERMES_YOLO_MODE"), False)
            or mode is False or str(mode).strip().lower() == "off" or key in ctx.state.approvals.session_keys
            or (isinstance(allowlist, list) and key in allowlist))


def _approve(ctx: ToolContext, scope: str, args: dict[str, Any]) -> str | None:
    """None when the action may run, else its refusal. Nobody to ask fails closed unless the unattended
    context's setting approves. An "always" answer holds for the conversation (`command_allowlist` is the
    approval package's to write)."""
    key = f"cua:{scope}:{'foreground' if args.get('delivery_mode') == 'foreground' else 'background'}"
    if _bypassed(ctx, key):
        return None
    description = f"Allow computer_use to perform `{scope}`?"
    if ctx.ask is None or ctx.oneshot:
        contexts = _unattended(ctx)
        if denial := next((n for n, ok in contexts if not ok), None):
            setting, why, where = _UNATTENDED[denial]
            subject, noun, advice = (f"computer_use `{scope}` requires approval", "desktop actions",
                                     "Find an alternative approach that avoids driving the desktop.")
            if denial == "unattended":   # main words the platform contexts generically
                subject, noun, advice = (f"approval required ({description})", "flagged actions",
                                         "Find an alternative approach that avoids this action.")
            return _dump({"error": f"BLOCKED: {subject} but {why.format(platform=ctx.approvals_platform)}. {advice} To allow "
                                   f"{noun} {where}, set approvals.{setting}: approve in config.yaml.",
                          "action": scope})
        if contexts:
            return None
        return _dump({"error": f"BLOCKED: computer_use `{scope}` requires approval but no interactive user or gateway "
                               "is present to approve it.", "action": scope})
    reply = ctx.ask(Approval(description, f"computer_use: {_summary(scope, args)}"))
    if isinstance(reply, ApprovalReply) and reply.decision != "deny":
        if reply.decision in ("session", "always"):
            ctx.state.approvals.session_keys.add(key)
        return None
    if isinstance(reply, NoReply):
        return _dump({"error": "BLOCKED: Action timed out without user response." + _STOP + " Silence is not consent.",
                      "action": scope})
    return _dump({"error": f"BLOCKED: User denied this potentially dangerous action (matched '{description}'). Do NOT "
                           "retry — the user has explicitly rejected it.", "action": scope})


def _verdict(res: Result) -> dict[str, Any]:
    sc = res.structured
    effect, escalation, code = sc.get("effect"), sc.get("escalation"), sc.get("code") or sc.get("reason_code")
    if effect == "confirmed" or sc.get("verified") is True:
        return {"decision": "done"}
    if effect == "unverifiable":
        return {"decision": "verify_fresh_state", "hint": "Input was delivered but not confirmed. Re-capture and check "
                "the result BEFORE any retry — do not repeat the input on an escalation recommendation alone."}
    if effect == "suspected_noop" or not res.ok or code is not None:
        return {"decision": "escalate", **({"recommended": escalation.get("recommended")}
                                           if isinstance(escalation, dict) else {}), "hint": (
            "The input likely did not land. Climb one rung following `recommended`: 'px' → re-issue by coordinate; "
            "'foreground' (or a failed pixel click) → re-issue with delivery_mode='foreground' (separate approval). "
            "Do not predict the rung from the app being Electron/Chromium — react to this signal.")}
    return {"decision": "verify_fresh_state",
            "hint": "Transport succeeded but the effect is unproven. Re-capture and confirm before continuing."}


def _payload(res: Result) -> dict[str, Any]:
    sc = res.structured
    fields = {k: sc[k] for k in ("verified", "effect", "escalation", "path", "degraded") if sc.get(k) is not None}
    if res.delivery_mode:
        fields["delivery_mode"] = res.delivery_mode
    if code := (sc.get("code") or sc.get("reason_code")):
        fields["code"] = code
    meta = {k: v for k, v in sc.items() if k not in fields}
    return {"ok": res.ok, "action": res.action, **({"message": res.message} if res.message else {}), **fields,
            **({"meta": meta} if meta else {}), "verdict": _verdict(res)}


def _cache(ctx: ToolContext, sub: str, name: str, pattern: str, data: bytes) -> str | None:
    folder = Path(ctx.home.path) / sub
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        old = sorted(folder.glob(pattern), key=lambda p: p.stat().st_mtime)
        for stale in old[:max(0, len(old) - (_MAX_FILES - 1))]:
            stale.unlink(missing_ok=True)
        return str(fs.write_secret(folder / name, data))
    except OSError:
        return None


def _element(e: Element) -> dict[str, Any]:
    unknown = all(v == 0 for v in e.bounds)
    return {"index": e.index, "role": e.role, "label": e.label[:_MAX_LABEL],
            "bounds": None if unknown else list(e.bounds), "app": "",
            **({"label_truncated": True} if len(e.label) > _MAX_LABEL else {})}


def _line(e: Element) -> str:
    where = "@ bounds-unknown (click by element index)" if all(v == 0 for v in e.bounds) else f"@ {e.bounds}"
    return f"  #{e.index} {e.role} {e.label.replace(chr(10), ' ')[:60]!r} {where}"


def _capture_payload(ctx: ToolContext, cap: Capture) -> tuple[dict[str, Any], str | None]:
    """The capture as JSON, and the text that goes with its picture when the picture is new (None:
    no image, or the same frame as before)."""
    visible = cap.elements[:_MAX_ELEMENTS]
    path = None
    extra: dict[str, Any] = {}
    notes: list[str] = []
    if cap.image and cap.mode != "ax":
        raw = base64.b64decode(cap.image, validate=False)
        ext = ".jpg" if cap.mime.lower() == "image/jpeg" else ".png"
        path = _cache(ctx, "cache/images", f"computer_use_{uuid.uuid4().hex}{ext}", "computer_use_*.*", raw)
        digest = hashlib.sha256(f"{cap.mime}:".encode() + cap.image.encode()).hexdigest()
        target = (cap.app, cap.title)
        frame = ctx.state.served(_FRAME, Frame)
        last = frame.last
        if last is not None and last[0] == digest and last[1] == target and last[2] < _DEDUP_STREAK:
            frame.last = (digest, target, last[2] + 1)
            notes.append("  (screen unchanged since the previous capture — image omitted to save context; the previous "
                         "capture's screenshot/analysis still shows the current state. Element indices below are fresh "
                         "and remain the preferred way to act.)")
            extra["screen_unchanged"] = True
        else:
            frame.last = (digest, target, 0)
    head = f"capture mode={cap.mode} {cap.width}x{cap.height}" + (f" app={cap.app}" if cap.app else "") + (
        f" window={cap.title!r}" if cap.title else "")
    lines = [head, f"{len(cap.elements)} interactable element(s):",
             *(f"  ({n})" for n in (path and f"shareable screenshot saved to {path}", cap.note) if n),
             *(_line(e) for e in visible[:40]),
             *([f"  ... +{len(visible) - 40} more (call capture with app= to narrow)"] if len(visible) > 40 else []),
             *notes]
    fresh = "\n".join(lines) if cap.image and cap.mode != "ax" and not extra else None
    if len(cap.elements) > len(visible):
        lines.append(f"  (response truncated to {len(visible)} of {len(cap.elements)} elements; pass app= to narrow "
                     "scope)")
    return {"mode": cap.mode, "width": cap.width, "height": cap.height, "app": cap.app, "window_title": cap.title,
            "elements": [_element(e) for e in visible], "total_elements": len(cap.elements),
            "summary": "\n".join(lines), **extra,
            **({"truncated_elements": len(cap.elements) - len(visible)} if len(cap.elements) > len(visible) else {}),
            **({"screenshot_path": path} if path else {})}, fresh


def _shown(ctx: ToolContext, cap: Capture, payload: dict[str, Any], fresh: str | None,
           action: dict[str, Any] | None = None) -> str | ToolOutcome:
    """The capture's result: the picture beside its text where the model sees pictures (`main`'s
    multimodal capture; an action's verdict leads the text), else the JSON with the file's path."""
    if fresh is None or not ctx.pictures or not cap.image:
        return _dump({**payload, **(action or {})})
    text = f"{json.dumps(action)}\n\n{fresh}" if action is not None else fresh
    url = f"data:{cap.mime or ('image/jpeg' if cap.image.startswith('/9j/') else 'image/png')};base64,{cap.image}"
    return ToolOutcome(text, Status.OK, (TextPart(text), ImagePart(url)))


def _xy(value: Any) -> tuple[int, int] | None:
    if isinstance(value, list | tuple) and len(value) == 2 and all(isinstance(v, int) for v in value):
        return int(value[0]), int(value[1])
    return None


def _pointer(args: dict[str, Any], what: str) -> dict[str, Any] | str:
    if args.get("element") is not None:
        return {"element_index": int(args["element"])}
    if (point := _xy(args.get("coordinate"))) is not None:
        return {"x": point[0], "y": point[1]}
    return f"{what} requires element= or x/y."


def _input(cua: Cua, action: str, args: dict[str, Any]) -> Result:
    """The cua-driver call for one input action."""
    delivery = args.get("delivery_mode")
    modifiers = {"modifier": args["modifiers"]} if args.get("modifiers") else {}
    if action in ("click", "double_click", "right_click", "middle_click"):
        where = _pointer(args, "click")
        if isinstance(where, str):
            return Result(False, "click", where)
        button = {"right_click": "right", "middle_click": "middle"}.get(action, args.get("button") or "left")
        tool = "double_click" if action == "double_click" else "click"
        return cua.act(tool, {**where, "button": button, **modifiers}, delivery)
    if action == "drag":
        if args.get("from_element") is not None and args.get("to_element") is not None:
            where = {"from_element": args["from_element"], "to_element": args["to_element"]}
        elif (src := _xy(args.get("from_coordinate"))) and (dst := _xy(args.get("to_coordinate"))):
            where = {"from_x": src[0], "from_y": src[1], "to_x": dst[0], "to_y": dst[1]}
        else:
            return Result(False, "drag", "drag requires from_element/to_element or from_coordinate/to_coordinate.")
        return cua.act("drag", {**where, "button": args.get("button") or "left", **modifiers}, delivery)
    if action == "scroll":
        where = {"element_index": int(args["element"])} if args.get("element") is not None else {}
        return cua.act("scroll", {"direction": args.get("direction", "down"),
                                  "amount": max(1, min(50, int(args.get("amount", 3)))), **where}, delivery)
    if action == "type":
        return cua.act("type_text", {"text": str(args.get("text", ""))}, delivery)
    if action == "key":
        key, mods = parse_keys(str(args.get("keys", "")))
        if not key:
            return Result(False, "key", f"Could not parse key from '{args.get('keys', '')}'.")
        if mods:
            return cua.act("hotkey", {"keys": [*mods, key]}, delivery)
        return cua.act("press_key", {"key": key}, delivery)
    if args.get("element") is None:
        return Result(False, "set_value", "set_value requires element= (element index).")
    return cua.act("set_value", {"element_index": int(args["element"]), "value": str(args["value"])}, None)


def _act(ctx: ToolContext, cua: Cua, action: str, args: dict[str, Any]) -> str | ToolOutcome:
    if action == "capture":
        mode = str(args.get("mode", "som"))
        if mode not in ("som", "vision", "ax"):
            return _dump({"error": f"bad mode {mode!r}; use som|vision|ax"})
        cap = cua.capture(mode, args.get("app"), args.get("pid") or None, args.get("window_id") or None)
        return _shown(ctx, cap, *_capture_payload(ctx, cap))
    if action == "wait":
        seconds = max(0.0, min(float(args.get("seconds", 1.0)), 60.0))
        ctx.cancel.wait(units.seconds(seconds))
        return _dump(_payload(Result(True, "wait", f"waited {seconds:g}s")))
    if action in ("list_apps", "list_windows"):
        items = cua.apps() if action == "list_apps" else cua.windows()
        return _dump({"apps" if action == "list_apps" else "windows": items, "count": len(items)})
    if action == "focus_app":
        if not args.get("app"):
            return _dump({"error": "focus_app requires `app`"})
        res = cua.focus(str(args["app"]))
        if res.ok and args.get("raise_window"):
            res = cua.bring_to_front()
            res.action = "focus_app"
        return _dump(_payload(res))
    if action == "set_value" and args.get("value") is None:
        return _dump({"error": "set_value requires `value`"})
    app = str(args.get("app") or "").strip().lower()
    current = str((cua.target or {}).get("app") or "").strip().lower()
    if app and current and app not in current and current not in app:
        return _dump({"ok": False, "action": action, "code": "input_target_mismatch", "error": (
            f"{action} would go to the current target {(cua.target or {}).get('app')!r}, not "
            f"{args['app'].strip()!r} "
            "— input actions always hit the sticky target from the last capture/focus_app. Call "
            f"capture(app={args['app'].strip()!r}) or focus_app first, then retry.")})
    if args.get("bring_to_front") and not (focused := cua.bring_to_front()).ok:
        return _dump(_payload(focused))
    res = _input(cua, action, args)
    if not (args.get("capture_after") and res.ok and cua.target):
        return _dump(_payload(res))
    mode = str(ctx.config.get("computer_use.capture_after_mode") or "som")
    target = dict(cua.target)
    cap = cua.capture(mode if mode in ("som", "ax", "vision") else "som", None, target["pid"], target["window_id"])
    return _shown(ctx, cap, *_capture_payload(ctx, cap), action=_payload(res))


def _on_device(ctx: ToolContext, desktop: Desktop) -> Cua | str:
    """The user's computer's driver (`device="user"`): the call's own shell, through the Desktop app."""
    call = ctx.device_call
    assert call is not None
    device, on = call.route.device, desktop.device
    env = device_environment(ctx, call)
    if not isinstance(env.backend, DeviceBackend):
        return _dump({"error": "computer_use backend unavailable: the user's computer is not connected to this chat"})
    on.shell = DeviceShell(env, env.backend, ctx.cancel)
    if on.cua is None:
        try:
            on.cua = Cua(ctx, DeviceDriver(on.current_shell, device.temp_dir, windows=device.windows))
        except (OSError, RuntimeError, TimeoutError) as exc:
            return _dump({"error": f"computer_use backend unavailable: {exc}"})
    return on.cua


def _backend(ctx: ToolContext, desktop: Desktop) -> Cua | str:
    if ctx.device_call is not None:
        return _on_device(ctx, desktop)
    configured = str(ctx.config.get("computer_use.backend") or "").strip() or "cua"
    if configured != "cua":
        return _dump({"error": f"computer_use backend unavailable: no computer-use provider named {configured!r}"})
    if desktop.backend is None:
        try:
            desktop.backend = Cua(ctx)
        except (DriverMissing, OSError, RuntimeError, TimeoutError) as exc:
            return _dump({"error": f"computer_use backend unavailable: {exc}",
                          "hint": "If the cua-driver binary is missing, run `hermes computer-use install`. If a "
                                  "Python dependency is missing, the error above shows the exact install command."})
    return desktop.backend


def computer_use(args: dict[str, Any], ctx: ToolContext) -> str | ToolOutcome:
    action = str(args.get("action") or "").strip().lower()
    if not action:
        return _dump({"error": "missing `action`"})
    if (blocked := hard_block(action, args)) is not None:
        return blocked
    if action not in _DESTRUCTIVE | _READS:
        hint = _SUGGEST.get(action)
        return _dump({"error": f"unknown action {action!r}" + (
            f" — did you mean {hint!r}? See the action enum in the tool schema." if hint else "")})
    raises = bool(args.get("bring_to_front") or (action == "focus_app" and args.get("raise_window")))
    scopes = ([action] if action in _DESTRUCTIVE else []) + (["bring_to_front"] if raises else [])
    for scope in scopes:
        if (refused := _approve(ctx, scope, args)) is not None:
            return refused
    desktop = _desktop(ctx)
    with desktop.lock:
        backend = _backend(ctx, desktop)
        if isinstance(backend, str):
            return backend
        try:
            return _act(ctx, backend, action, args)
        except Exception as exc:
            if backend.client.dead():
                desktop.drop(backend)      # the driver died: the next call starts a fresh one
            return _dump({"error": f"{action} failed: {exc}"})


def release(conversation_state: Any) -> None:
    """Close the conversation's driver session (what `/new` or a session end calls)."""
    found = getattr(conversation_state, "extra", {}).get(_STATE)
    if isinstance(found, Desktop):
        found.close()

