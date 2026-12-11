"""Run with `main`'s Python (cwd = main's checkout): print `main`'s messaging platforms and their capabilities.

The axis is `main`'s own: what an adapter class overrides of `BasePlatformAdapter` (resolved through its MRO, so a
mixin counts), `supports_exec_approval_buttons()` for buttons, and the `MessageType` kinds its source builds events
with for inbound media. One row per platform (`telegram`) and one per capability (`telegram:edit`).
"""

import ast
import importlib
import inspect
import json
import re
import sys
import textwrap
from pathlib import Path

# Built-in adapters outside `plugins/platforms/` (`local` is the desktop's in-process session, not a platform a
# user configures; it is left out).
BUILTIN = {
    "webhook": "gateway.platforms.webhook",
    "msgraph_webhook": "gateway.platforms.msgraph_webhook",
    "api_server": "gateway.platforms.api_server",
    "relay": "gateway.relay.adapter",
}
# Platforms whose capabilities belong to another surface: only their platform row is listed.
NO_CAPS = {"api_server"}

# Base-class method an adapter overrides -> capability id and label.
OVERRIDES = {
    "send_image": ("outbound:image", "sends images natively"),
    "send_image_file": ("outbound:image", "sends images natively"),
    "send_multiple_images": ("outbound:image", "sends images natively"),
    "send_animation": ("outbound:animation", "sends animations (GIF) natively"),
    "send_voice": ("outbound:voice", "sends voice/audio natively"),
    "send_video": ("outbound:video", "sends video natively"),
    "send_document": ("outbound:document", "sends documents natively"),
    "edit_message": ("edit", "edits sent messages (streaming previews)"),
    "delete_message": ("delete", "deletes sent messages"),
    "send_typing": ("typing", "shows a typing indicator"),
    "create_handoff_thread": ("threads", "opens a thread for a conversation"),
    "send_draft": ("drafts", "streams a reply as a draft"),
    "play_tts": ("voice", "plays speech natively (voice channel)"),
}
INBOUND = {"PHOTO": "image", "VIDEO": "video", "AUDIO": "audio", "VOICE": "voice", "DOCUMENT": "document",
           "STICKER": "sticker", "LOCATION": "location"}
# An adapter that defines a method setting a reaction on a message (`_add_reaction`, `send_reaction`, `_react`,
# ...) shows reactions; the lifecycle hooks alone do not say so (A2A's finish a task).
_REACTS = re.compile(r"^_?(add|send|set)_reaction$|^_react$")
_LABEL = re.compile(r"^label:\s*(.+)$", re.MULTILINE)
_KIND = re.compile(r"MessageType\.(" + "|".join(INBOUND) + r")\b")


def _rel(path: str, root: Path) -> str:
    return Path(path).resolve().relative_to(root).as_posix()


def _adapter(module_name: str, base: type) -> type:
    module = importlib.import_module(module_name)
    return next(c for c in vars(module).values()
                if inspect.isclass(c) and issubclass(c, base) and c is not base and c.__module__ == module.__name__)


def _defined_at(cls: type, name: str, root: Path) -> str:
    owner = next(k for k in cls.__mro__ if name in vars(k))
    func = inspect.unwrap(vars(owner)[name])
    func = getattr(func, "__func__", func)
    code = getattr(func, "__code__", None)
    if code is None:
        return _rel(inspect.getsourcefile(owner) or "", root)
    return f"{_rel(code.co_filename, root)}:{code.co_firstlineno}"


def _overridden(cls: type, base: type, name: str) -> bool:
    """`cls` overrides `name` with a body that does something (an override that only returns None, a constant or
    passes, such as IRC's `send_typing` "IRC has no typing indicator", declares the capability absent)."""
    owner = next((k for k in cls.__mro__ if name in vars(k)), None)
    if owner is None or owner in base.__mro__:
        return False
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(inspect.unwrap(vars(owner)[name]))))
    except (OSError, TypeError, SyntaxError):
        return True
    body = tree.body[0].body if tree.body and hasattr(tree.body[0], "body") else []
    return not all(isinstance(stmt, ast.Pass) or (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant))
                   or (isinstance(stmt, ast.Return) and (stmt.value is None or isinstance(stmt.value, ast.Constant)))
                   for stmt in body)


def _sources(cls: type, base: type, root: Path) -> list[Path]:
    files = {Path(inspect.getsourcefile(k) or "").resolve() for k in cls.__mro__ if k not in base.__mro__}
    module_file = Path(inspect.getsourcefile(cls) or "").resolve()
    if module_file.parent.parent == (root / "plugins" / "platforms"):
        files |= set(module_file.parent.glob("*.py"))
    return sorted(f for f in files if f.is_file())


def rows_for(name: str, label: str, cls: type, base: type, root: Path) -> list[dict[str, str]]:
    line = inspect.getsourcelines(cls)[1]
    out = [{"id": name, "label": label, "where": f"{_rel(inspect.getsourcefile(cls) or '', root)}:{line}"}]
    if name in NO_CAPS:
        return out
    caps: dict[str, dict[str, str]] = {}
    for method, (cap, cap_label) in OVERRIDES.items():
        if _overridden(cls, base, method) and cap not in caps:
            caps[cap] = {"label": cap_label, "where": _defined_at(cls, method, root)}
    reacts = sorted(n for k in cls.__mro__ if k not in base.__mro__ for n in vars(k) if _REACTS.match(n))
    if reacts:
        caps["reactions"] = {"label": "reacts to messages", "where": _defined_at(cls, reacts[0], root)}
    if cls.supports_exec_approval_buttons():
        caps["buttons"] = {"label": "approval prompts with native buttons",
                           "where": _defined_at(cls, "_send_exec_approval_prompt", root)}
    for path in _sources(cls, base, root):
        for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for match in _KIND.finditer(text):
                kind = INBOUND[match.group(1)]
                caps.setdefault(f"inbound:{kind}", {"label": f"receives {kind} messages",
                                                    "where": f"{_rel(str(path), root)}:{number}"})
    out.extend({"id": f"{name}:{cap}", **info} for cap, info in sorted(caps.items()))
    return out


def main() -> None:
    root = Path.cwd().resolve()
    from gateway.platforms.base import BasePlatformAdapter as base

    out: list[dict[str, str]] = []
    for plugin in sorted((root / "plugins" / "platforms").iterdir()):
        if not (plugin / "adapter.py").is_file():
            continue
        manifest = _LABEL.search((plugin / "plugin.yaml").read_text(encoding="utf-8"))
        cls = _adapter(f"plugins.platforms.{plugin.name}.adapter", base)
        out.extend(rows_for(plugin.name, manifest.group(1).strip() if manifest else plugin.name, cls, base, root))
    for name, module in BUILTIN.items():
        cls = _adapter(module, base)
        label = (inspect.getdoc(cls) or name).splitlines()[0]
        out.extend(rows_for(name, label, cls, base, root))
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
