"""Guided tour (highlight + narrate UI elements) in the Hermes desktop GUI: ``start`` with no
steps runs the app's own built-in tour (``preset`` quick or full); for a custom one the agent
discovers targets (``action="targets"``), then highlights one step at a time (``show``) or hands
over a step list the user pages (``start`` + ``steps``). Round-trips through the gateway
blocking-prompt bridge (``tour.request``/``tour.respond``) so the agent learns whether the
selector matched. Registered in ``desktop_ui`` and hidden from the model when tours are off: a
tour covers the whole screen, so "off" must mean the model is never told the tool exists rather
than offered a call that fails."""

from typing import Callable, Optional

from tools import desktop_ui
from tools.registry import tool_error
from tools.tour_presets import TourPreset

ACTIONS = ("targets", "show", "start", "next", "prev", "stop")
SURFACES = ("app", "preview")
SIDES = ("top", "right", "bottom", "left")


PRESETS = tuple(TourPreset)


def tour_tool(action: str = "", surface: Optional[str] = None, selector: Optional[str] = None,
              title: Optional[str] = None, text: Optional[str] = None, side: Optional[str] = None,
              steps: Optional[list] = None, step_index: Optional[int] = None,
              preset: Optional[str] = None, callback: Optional[Callable] = None) -> str:
    """Dispatch one tour action to the desktop renderer and return its outcome."""
    if callback is None:
        return tool_error("tour is only available in the Hermes desktop app.")
    verb = (action or "").strip().lower()
    if verb not in ACTIONS:
        return tool_error(f"action must be one of: {', '.join(ACTIONS)}.")
    where = (surface or "app").strip().lower()
    if where not in SURFACES:
        return tool_error(f"surface must be one of: {', '.join(SURFACES)}.")
    if side is not None and side not in SIDES:
        return tool_error(f"side must be one of: {', '.join(SIDES)}.")
    if preset is not None and preset not in PRESETS:
        return tool_error(f"preset must be one of: {', '.join(PRESETS)}.")
    if preset is not None and steps is not None:
        return tool_error("preset picks a built-in tour; pass steps or preset, not both.")
    # Every highlighted moment needs something to point at or something to say.
    if verb == "show" and not (selector or title or text):
        return tool_error("show needs a selector (and/or title/text for the popover).")
    # start without steps is the app's built-in tour, which only exists on the app surface.
    if verb == "start" and steps is None and where != "app":
        return tool_error("The built-in tour runs on surface='app'; pass steps for a preview tour.")
    if verb == "start" and steps is not None:
        if not isinstance(steps, list) or not steps:
            return tool_error("start needs a non-empty steps array, or no steps for the built-in tour.")
        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                return tool_error(f"steps[{i}] must be an object.")
            if not (step.get("selector") or step.get("title") or step.get("text")):
                return tool_error(f"steps[{i}] needs a selector and/or title/text.")
    fields = {"action": verb, "surface": where, "selector": selector, "title": title,
              "text": text, "side": side, "steps": steps, "step_index": step_index, "preset": preset}
    try:
        raw = callback({key: val for key, val in fields.items() if val is not None})
    except Exception as exc:
        return tool_error(f"Tour action failed: {exc}")
    if not raw:
        return tool_error("The tour request timed out, or no GUI window answered. "
                          "For surface='preview' open a page in the preview pane first.")
    return desktop_ui.passthrough_json(raw)


def check_tours_enabled() -> bool:
    """The user's Settings → Appearance switch. On unless they turned it off."""
    return desktop_ui.user_enabled("in_app_tours", default=True)
