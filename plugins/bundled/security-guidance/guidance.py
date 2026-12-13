"""The two hooks: warn after a write whose new content matches a rule, or, with `block` on, refuse it before.

The scanned writes are `write_file` (`content`), `patch` (`new_string`, and a raw `patch`) and `skill_manage`
(`file_content`, `new_string`; `file_path` is the path inside the skill). Every rule fires at most once per
call; content over 256 KiB is not scanned (a multi-megabyte blob has poor signal and slows the turn). A rule
with a path check fires on the path alone; a path filter keeps a content rule to the file types it is about.
"""

import json
import re
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes_plugin import Plugin
from hermes_plugin.hooks import Block, ToolAfter, ToolBefore

MAX_SCAN_BYTES = 256 * 1024

# tool -> (the argument naming the file, the arguments holding new content)
TARGETS: Mapping[str, tuple[str, tuple[str, ...]]] = {
    "write_file": ("path", ("content",)),
    "patch": ("path", ("new_string", "patch")),
    "skill_manage": ("file_path", ("file_content", "new_string")),
}

ADVICE = ("Pattern matches can be false positives. If the construct is safe in this context, briefly document why "
          "in a code comment and continue. Otherwise, fix the code before moving on.")


_JS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte")
_PYTHON = (".py", ".pyi", ".ipynb")
_DOCS = (".md", ".mdx", ".txt", ".rst", ".json", ".yaml", ".yml")

# What `path_filter` and `path_check` name in patterns.toml.
PATH_TESTS: Mapping[str, Callable[[str], bool]] = {
    "js": lambda path: path.endswith(_JS),
    "python": lambda path: path.endswith(_PYTHON),
    "not_docs": lambda path: not path.endswith(_DOCS),
    "github_workflow": lambda path: ".github/workflows/" in path and path.endswith((".yml", ".yaml")),
}


@dataclass(frozen=True, slots=True)
class Rule:
    name: str
    reminder: str
    substrings: tuple[str, ...] = ()
    regex: re.Pattern[str] | None = None
    path_filter: Callable[[str], bool] | None = None
    path_check: Callable[[str], bool] | None = None

    def matches(self, path: str, content: str) -> bool:
        if self.path_check is not None:
            return bool(self.path_check(path))
        if self.path_filter is not None and not self.path_filter(path):
            return False
        return any(s in content for s in self.substrings) or bool(self.regex and self.regex.search(content))


def _rules() -> tuple[Rule, ...]:
    data = tomllib.loads((Path(__file__).parent / "patterns.toml").read_text(encoding="utf-8"))
    return tuple(Rule(r["name"], r["reminder"], tuple(r.get("substrings", ())),
                      re.compile(r["regex"]) if "regex" in r else None,
                      PATH_TESTS[r["path_filter"]] if "path_filter" in r else None,
                      PATH_TESTS[r["path_check"]] if "path_check" in r else None)
                 for r in data["rule"])


RULES = _rules()


def scan(path: str, content: str) -> list[Rule]:
    """The rules one piece of new content in one file trips."""
    if not content or len(content.encode("utf-8", errors="ignore")) > MAX_SCAN_BYTES:
        return []
    return [rule for rule in RULES if rule.matches(path, content)]


def findings(tool: str, args: Mapping[str, Any]) -> list[Rule]:
    target = TARGETS.get(tool)
    if target is None:
        return []
    path_key, content_keys = target
    path = args.get(path_key)
    path = path if isinstance(path, str) else ""
    return [rule for key in content_keys if isinstance(text := args.get(key), str) and text
            for rule in scan(path, text)]


def warning(found: list[Rule]) -> str:
    names = ", ".join(rule.name for rule in found)
    plural = "s" if len(found) != 1 else ""
    lines = ["", "---", f"⚠️ Security guidance — {len(found)} pattern{plural} matched ({names})", ""]
    for rule in found:
        lines += [rule.reminder, ""]
    lines.append(ADVICE)
    return "\n".join(lines)


def _is_error(result: str) -> bool:
    """A tool's error answer (`{"error": ...}` with at most one other key): not worth decorating."""
    try:
        parsed = json.loads(result)
    except ValueError:
        return False
    return isinstance(parsed, dict) and "error" in parsed and len(parsed) <= 2


def before(event: ToolBefore, plugin: Plugin) -> Block | None:
    if plugin.settings["disable"] or not plugin.settings["block"]:
        return None
    found = findings(event.name, event.args)
    if not found:
        return None
    return Block("security-guidance refused this write: " + warning(found)
                 + "\n\nTo override, unset SECURITY_GUIDANCE_BLOCK and retry.")


def after(event: ToolAfter, plugin: Plugin) -> str | None:
    if plugin.settings["disable"] or plugin.settings["block"]:
        return None
    found = findings(event.name, event.args)
    if not found or _is_error(event.result):
        return None
    return event.result + "\n\n" + warning(found)
