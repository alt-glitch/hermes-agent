"""The desktop app's tools: what the model is sent equals `main`'s desktop snapshot byte for byte, and
each handler, run against an in-process desktop app that keeps real state (a terminal buffer, preview
tabs, a page's elements, a theme, a reaction store, projects), sends the request `main` sends, answers
with the app's reply, and refuses bad arguments and a missing desktop in `main`'s words."""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools import desktop, registry
from hermes.tools.registry import strict_schema
from hermes.tools.browser import session
from hermes.tools.specs import RenderContext
from hermes.tools.registry.surface import _definition
from hermes.tools.registry.types import ConversationState, Ref, SurfaceContext, ToolContext, resolve_ref

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "contracts/fixtures/prompt_surface/reachable/desktop.claude.json"
NAMES = ("annotate_preview", "close_terminal", "desktop_preview", "desktop_project", "drive_preview", "focus_pane",
         "gui_tour", "manage_catalog", "react_to_message", "read_terminal", "read_window_below", "set_theme",
         "show_tip", "setup_beat")


@dataclass
class App:
    """A desktop app small enough to read: each method answers from its own state as the renderer would."""

    lines: list[str] = field(default_factory=lambda: [f"line {i}" for i in range(40)])
    tabs: list[str] = field(default_factory=list)
    page_text: str = "Welcome back"
    marks: dict[str, str] = field(default_factory=dict)
    look: dict[str, str] = field(default_factory=dict)
    reactions: dict[int, str] = field(default_factory=dict)
    projects: dict[str, str] = field(default_factory=dict)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    raises: str | None = None
    silent: bool = False

    def __call__(self, method: str, params: Mapping[str, Any]) -> Any:
        self.calls.append((method, dict(params)))
        if self.raises:
            raise RuntimeError(self.raises)
        if self.silent:
            return None
        return getattr(self, method.replace(".", "_"))(dict(params))

    def terminal_read(self, p: dict[str, Any]) -> str:
        start = p.get("start", len(self.lines) - 10)
        end = min(len(self.lines), start + p.get("count", 10))
        return json.dumps({"total_lines": len(self.lines), "start": start, "end": end, "viewport_rows": 10,
                           "cursor_row": 9, "text": "\n".join(self.lines[start:end])})

    def preview_open(self, p: dict[str, Any]) -> None:
        self.tabs.append(p["url"])

    def preview_close(self, p: dict[str, Any]) -> None:
        self.tabs = [t for t in self.tabs if p["url"] and t != p["url"]]

    def preview_read(self, p: dict[str, Any]) -> dict[str, Any] | None:
        if not self.tabs:
            return None
        return {"kind": "browser", "url": self.tabs[-1], "title": "t", "text": self.page_text, "start": 0,
                "end": len(self.page_text), "total_chars": len(self.page_text)}

    def preview_act(self, p: dict[str, Any]) -> str | None:
        if not self.tabs:
            return None
        if p["action"] == "pin":
            self.marks[p.get("ref") or p["selector"]] = p.get("text", "")
        elif p["action"] == "unpin":
            self.marks = {} if "ref" not in p and "selector" not in p else {
                k: v for k, v in self.marks.items() if k not in (p.get("ref"), p.get("selector"))}
        elif p["action"] == "elements":
            return json.dumps({"elements": [{"ref": "btn-sign-in", "label": self.page_text}]})
        return json.dumps({"ok": True, "marks": sorted(self.marks)})

    def window_read(self, p: dict[str, Any]) -> str:
        return "not json from an old renderer"

    def tour(self, p: dict[str, Any]) -> dict[str, Any]:
        return {"success": True, "matched": p.get("selector") is not None}

    def theme(self, p: dict[str, Any]) -> dict[str, Any]:
        if "picker" in p:
            return {"picked": "violet"}
        self.look.update(p)
        return {"success": True, "applied": p}

    def message_react(self, p: dict[str, Any]) -> dict[str, Any]:
        row = p.get("message_row_id") or 100 - p["messages_back"]
        if p["emoji"]:
            self.reactions[row] = p["emoji"]
        else:
            self.reactions.pop(row, None)
        return {"success": True, "row_id": row, "reactions": [{"emoji": e, "author": "agent"}
                                                               for r, e in self.reactions.items() if r == row]}

    def project(self, p: dict[str, Any]) -> dict[str, Any]:
        if p["action"] == "create":
            self.projects[p["name"]] = p.get("path", "")
        return {"success": True, "projects": sorted(self.projects), "path": p.get("path")}

    def catalog_search(self, p: dict[str, Any]) -> dict[str, Any]:
        return {"results": [{"id": "blender", "kind": "plugin"}], "installed_in": "default", "asked": p}

    def catalog_install(self, p: dict[str, Any]) -> dict[str, Any]:
        return {"targets": p["items"]}

    def onboarding_beat(self, p: dict[str, Any]) -> dict[str, Any]:
        return {"answer": {"name": "Ada"}, "reminder": "next: theme"}

    def tip_show(self, p: dict[str, Any]) -> None:
        pass

    def pane_reveal(self, p: dict[str, Any]) -> None:
        pass

    def terminal_close(self, p: dict[str, Any]) -> None:
        pass


@pytest.fixture
def work(tmp_path: Path) -> Path:
    (tmp_path / "home").mkdir()
    (tmp_path / "work" / "site").mkdir(parents=True)
    (tmp_path / "work" / "site" / "index.html").write_text("<h1>hi</h1>")
    return tmp_path


def _ctx(root: Path, app: App | None) -> ToolContext:
    environ = {"HOME": str(root / "home")}
    return ToolContext(home=Home.at(root / "home"), cwd=root / "work", environ=environ,
                       config=ConfigStore(root / "home").load(lookup=environ.get), session_id="s", platform="desktop",
                       state=ConversationState(),
                       desktop=app)


def _ref(ref: Ref | None) -> Callable[..., Any]:
    assert ref is not None
    return resolve_ref(ref)


def _call(tool: str, ctx: ToolContext, /, **args: Any) -> Any:
    return json.loads(_ref(registry.load()[tool].handler)(args, ctx))


def _surface(root: Path, config: str = "") -> SurfaceContext:
    (root / "home").mkdir(exist_ok=True)
    (root / "home" / "config.yaml").write_text(config)
    environ = {"HOME": str(root), "HERMES_HOME": str(root / "home")}
    return SurfaceContext(platform="desktop", model="anthropic/claude-sonnet-4.5", provider="openrouter",
                          oneshot=False, config=ConfigStore(root / "home").load(lookup=environ.get), environ=environ,
                          assume_available=True)


def test_schemas_equal_main_desktop_snapshot(tmp_path: Path) -> None:
    """Every desktop tool of `main`'s snapshot, rendered for a session reaching all of the snapshot's tools."""
    fixture = {t["function"]["name"]: t for t in json.loads(FIXTURE.read_text(encoding="utf-8"))}
    table = registry.load()
    rctx = RenderContext(_surface(tmp_path), frozenset(fixture))
    for name in sorted(set(NAMES) & set(fixture)):
        served = _definition(table[name], rctx)
        assert json.dumps(served) == json.dumps(fixture[name]), name
        assert served is not None and strict_schema.tool(served) == served, name  # strict sanitizing keeps the bytes
    assert set(NAMES) - set(fixture) == {"setup_beat"}
    beat = _definition(table["setup_beat"], rctx)
    assert beat is not None and strict_schema.tool(beat) == beat
    assert {s.toolset for s in table.values() if s.name in NAMES} == {"desktop_ui", "project", "catalog", "onboarding"}


def test_drive_preview_names_the_vault_only_when_the_session_has_it(tmp_path: Path) -> None:
    spec = registry.load()["drive_preview"]
    plain = _definition(spec, RenderContext(_surface(tmp_path), frozenset({"drive_preview"})))
    vault = _definition(spec, RenderContext(_surface(tmp_path), frozenset({"drive_preview", "browser_vault"})))
    assert plain is not None and vault is not None
    assert "Vault" not in plain["function"]["description"]
    assert vault["function"]["description"].endswith("(the default when no managed browser page is open).")


@pytest.mark.parametrize(("config", "offered"), [
    ("", {"show_tip", "gui_tour"}),
    ("display:\n  message_reactions: true\n", {"show_tip", "gui_tour", "react_to_message"}),
    ("display:\n  in_app_tips: false\n  in_app_tours: false\n", set()),
])
def test_appearance_switches_withdraw_tools(tmp_path: Path, config: str, offered: set[str]) -> None:
    ctx = _surface(tmp_path, config)
    table = registry.load()
    switched = {name for name in ("show_tip", "gui_tour", "react_to_message")
                if _ref(table[name].available)(ctx)}
    assert switched == offered


NO_DESKTOP = {
    "read_terminal": ({}, "read_terminal is only available in the Hermes desktop app."),
    "read_window_below": ({}, "read_window_below is only available in the Hermes desktop app."),
    "drive_preview": ({"action": "elements"}, "drive_preview is only available in the Hermes desktop app."),
    "annotate_preview": ({"action": "clear"}, "annotate_preview is only available in the Hermes desktop app."),
    "gui_tour": ({"action": "start"}, "tour is only available in the Hermes desktop app."),
    "set_theme": ({"mode": "dark"}, "set_theme is only available in the Hermes desktop app."),
    "focus_pane": ({"pane": "files"}, "Pane focus is only available in the Hermes desktop app."),
    "show_tip": ({"text": "here", "selector": "#a"}, "tip is only available in the Hermes desktop app."),
    "react_to_message": ({"emoji": "👍"}, "Session storage is unavailable."),
    "setup_beat": ({"beat": "next"}, "setup_beat cards show only in the Hermes desktop app."),
}


@pytest.mark.parametrize("name", sorted(NO_DESKTOP))
def test_without_a_desktop_each_tool_says_so(work: Path, name: str) -> None:
    args, message = NO_DESKTOP[name]
    assert _call(name, _ctx(work, None), **args) == {"error": message}


def test_without_a_desktop_the_other_shapes(work: Path) -> None:
    ctx = _ctx(work, None)
    assert _call("close_terminal", ctx, process_id="p1") == {
        "status": "error", "error": "close_terminal is only available in the Hermes desktop app."}
    assert _call("desktop_preview", ctx, action="open", url="example.com") == {
        "error": "The preview pane is only available in the Hermes desktop app."}
    assert _call("desktop_preview", ctx, action="read") == {
        "error": "read_preview is only available in the Hermes desktop app."}
    assert _call("manage_catalog", ctx, action="search")["error"].startswith(
        "manage_catalog is available only in the Hermes desktop app, where the approval card can be drawn.")
    assert _call("desktop_project", ctx, action="list")["success"] is False


def test_terminal_pages_and_tabs(work: Path) -> None:
    app = App()
    ctx = _ctx(work, app)
    assert _call("read_terminal", ctx, start_line=-5, count="3")["text"] == "line 0\nline 1\nline 2"
    assert app.calls[-1] == ("terminal.read", {"start": 0, "count": 3})
    assert _call("read_terminal", ctx, count="many") == {"error": "start_line and count must be integers."}
    closed = _call("close_terminal", ctx, process_id=" proc_1 ")
    assert closed["status"] == "ok" and closed["closed"] == "proc_1" and "not killed" in closed["note"]
    assert app.calls[-1] == ("terminal.close", {"process_id": "proc_1"})
    assert _call("read_window_below", ctx) == {"text": "not json from an old renderer"}


def test_preview_open_read_drive_annotate_close(work: Path) -> None:
    app = App()
    ctx = _ctx(work, app)
    assert _call("drive_preview", ctx, action="elements")["error"].startswith("No GUI window answered with a page")
    assert _call("desktop_preview", ctx, action="open", url="www.cnn.com") == {
        "success": True, "url": "https://www.cnn.com", "label": ""}
    assert _call("desktop_preview", ctx, action="open", url="localhost:3000/x", label=" dev ")["url"] == (
        "http://localhost:3000/x")
    assert _call("desktop_preview", ctx, action="open", url="site") == {
        "error": "directories are not previewable — pass a file path or a URL. site is a directory."}
    assert _call("desktop_preview", ctx, action="open", url="site/index.html")["success"] is True
    assert _call("desktop_preview", ctx, action="read")["url"] == "site/index.html"
    assert _call("drive_preview", ctx, action="elements")["elements"][0]["ref"] == "btn-sign-in"
    assert _call("drive_preview", ctx, action="type", ref="in-email", text="", submit=True, amount="3",
                 allow_shortcut=False) == {"ok": True, "marks": []}
    assert app.calls[-1] == ("preview.act", {"action": "type", "ref": "in-email", "text": "", "submit": True,
                                             "allow_shortcut": False, "amount": 3})
    assert _call("annotate_preview", ctx, ref="btn-sign-in", label="here") == {"ok": True, "marks": ["btn-sign-in"]}
    assert app.calls[-1] == ("preview.act", {"action": "pin", "ref": "btn-sign-in", "text": "here"})
    assert _call("annotate_preview", ctx, action="clear", ref="ignored")["marks"] == []
    assert app.calls[-1] == ("preview.act", {"action": "unpin"})
    assert _call("desktop_preview", ctx, action="close") == {"success": True, "closed": "all"}
    assert app.tabs == []


def test_preview_output_masks_filled_vault_secrets(work: Path) -> None:
    app = App(tabs=["https://bank.example"], page_text="Signed in with hunter2-secret")
    ctx = _ctx(work, app)
    session.of(ctx.state).secrets.add("hunter2-secret")
    read = _call("desktop_preview", ctx, action="read")
    acted = _call("drive_preview", ctx, action="elements")
    assert read["text"] == acted["elements"][0]["label"] == "Signed in with «redacted-vault-secret»"


@pytest.mark.parametrize(("name", "args", "message"), [
    ("drive_preview", {"action": "fly"}, "action must be one of: elements, click, hover, type, scroll, press, "
                                         "strobe, back, forward, reload."),
    ("drive_preview", {"action": "click"}, "click needs a ref from action='elements' (e.g. 'btn-sign-in') or a CSS "
                                           "selector."),
    ("drive_preview", {"action": "press", "ref": "x"}, "press needs a key, e.g. 'Enter' or 'Escape'."),
    ("drive_preview", {"action": "scroll", "to": "middle"}, "to must be one of: top, bottom."),
    ("drive_preview", {"action": "scroll", "amount": "lots"}, "amount and max must be integers."),
    ("annotate_preview", {"action": "remove"}, "remove needs a ref from drive_preview action='elements' (e.g. "
                                               "'btn-sign-in') or a CSS selector."),
    ("gui_tour", {"action": "start", "surface": "preview"},
     "The built-in tour runs on surface='app'; pass steps for a preview tour."),
    ("gui_tour", {"action": "start", "steps": [{"side": "top"}]}, "steps[0] needs a selector and/or title/text."),
    ("gui_tour", {"action": "start", "steps": [], "preset": "quick"},
     "preset picks a built-in tour; pass steps or preset, not both."),
    ("focus_pane", {"pane": "dock"}, "pane must be one of: chat, files, terminal, review, sessions."),
    ("show_tip", {"text": "hi"}, "tip needs a selector to point at. Call tour(action='targets') to see what's on "
                                 "screen and prefer a target reporting stable: true."),
    ("set_theme", {"picker": "layout", "mode": "dark"},
     "picker shows a card for the user to choose; pass picker alone, without values."),
    ("set_theme", {}, "Pass at least one of accent, mode or layout, or picker to let the user choose."),
    ("close_terminal", {}, "process_id is required (the background process whose tab to close)."),
    ("setup_beat", {"beat": "later"}, "beat must be one of: next, name, theme, layout, connectors, plugins, tour, "
                                      "build, done."),
    ("manage_catalog", {"action": "install", "items": [{"kind": "skill", "id": "x", "version": "1"}]},
     "unknown item field(s) version: an item is {kind, id}. The host decides source, version, profile and "
     "settings."),
    ("desktop_preview", {"action": "peek"}, "action must be one of: open, close, read."),
])
def test_bad_arguments_never_reach_the_app(work: Path, name: str, args: dict[str, Any], message: str) -> None:
    app = App(tabs=["https://x.example"])
    assert _call(name, _ctx(work, app), **args) == {"error": message}
    assert app.calls == []


def test_theme_tour_tip_pane(work: Path) -> None:
    app = App()
    ctx = _ctx(work, app)
    assert _call("set_theme", ctx, accent="#12abEF", mode="dark")["applied"] == {"accent": "#12abEF", "mode": "dark"}
    assert app.look == {"accent": "#12abEF", "mode": "dark"}
    assert _call("set_theme", ctx, accent="teal") == {
        "success": False, "error": "Unknown accent 'teal': use a swatch id, 'theme' or #rrggbb.",
        "available": ["mono", "green", "cyan", "nous", "violet", "pink", "red", "orange", "theme"]}
    assert _call("set_theme", ctx, mode="dim")["available"] == ["light", "dark", "system"]
    assert _call("set_theme", ctx, picker="accent") == {"picked": "violet"}
    assert _call("gui_tour", ctx, action="show", selector="[data-tour=x]", side="left") == {
        "success": True, "matched": True}
    assert app.calls[-1] == ("tour", {"action": "show", "surface": "app", "selector": "[data-tour=x]",
                                      "side": "left"})
    assert _call("show_tip", ctx, text=" Settings live here ", selector="#gear", title="") == {
        "success": True, "selector": "#gear"}
    assert app.calls[-1] == ("tip.show", {"selector": "#gear", "text": "Settings live here"})
    assert _call("focus_pane", ctx, pane=" Review ") == {"success": True, "pane": "review"}


def test_reactions_projects_catalog_onboarding(work: Path) -> None:
    app = App()
    ctx = _ctx(work, app)
    assert _call("react_to_message", ctx, emoji="😂", messages_back=2)["reactions"] == [
        {"emoji": "😂", "author": "agent"}]
    assert _call("react_to_message", ctx, emoji="", message_row_id="98")["reactions"] == []
    assert _call("react_to_message", ctx, emoji="👍", messages_back="x") == {
        "error": "message_row_id and messages_back must be integers."}
    made = _call("desktop_project", ctx, action="create", name="Site", path="site")
    assert made["path"] == str(work / "work" / "site")
    assert _call("desktop_project", ctx, action="create") == {"success": False, "error": "name is required"}
    assert _call("manage_catalog", ctx, action="search", query="blend")["asked"] == {"query": "blend"}
    assert _call("manage_catalog", ctx, action="install", items=[
        {"kind": "plugin", "id": " blender "}, {"kind": "plugin", "id": "blender"}]) == {
        "targets": [{"kind": "plugin", "id": "blender"}]}
    assert _call("setup_beat", ctx, beat="name", question="What should I call you?")["reminder"] == "next: theme"
    assert app.calls[-1] == ("onboarding.beat", {"beat": "name", "question": "What should I call you?"})


def test_a_failing_or_silent_app(work: Path) -> None:
    ctx = _ctx(work, App(raises="window gone"))
    assert _call("focus_pane", ctx, pane="chat") == {"error": "Failed to focus the chat pane: window gone"}
    assert _call("read_terminal", ctx) == {"error": "Failed to read terminal: window gone"}
    assert _call("close_terminal", ctx, process_id="p") == {"status": "error", "error": "window gone"}
    silent = _ctx(work, App(silent=True))
    assert _call("gui_tour", silent, action="next")["error"].startswith("The tour request timed out")
    assert _call("read_window_below", silent)["error"].startswith("Could not determine the window underneath")


def test_every_desktop_spec_names_a_handler_here() -> None:
    table = registry.load()
    for name in NAMES:
        assert _ref(table[name].handler) is getattr(desktop, name)
