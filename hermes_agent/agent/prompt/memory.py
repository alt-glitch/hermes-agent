"""The frozen memory snapshot: MEMORY.md and USER.md as they were when the session started.

Mid-session writes never touch these blocks (the cached prefix would break); the next session
or a compression rebuild picks them up. Old source: `tools/memory_tool_store.py:222-261,677-706`.
"""
from __future__ import annotations

import logging

from hermes_agent.agent.prompt import threats
from hermes_agent.agent.prompt.facts import Facts
from hermes_core import scalars

logger = logging.getLogger(__name__)

DELIMITER = "\n§\n"
_TITLES = {"memory": "MEMORY (your personal notes)", "user": "USER PROFILE (who the user is)"}
_FILES = {"memory": "MEMORY.md", "user": "USER.md"}
_DEFAULT_LIMITS = {"memory": 2200, "user": 1375}


def enabled(facts: Facts) -> tuple[bool, bool]:
    """`(memory, user profile)`: both stores off when the caller skips memory."""
    if facts.skip_memory and "memory" not in facts.toolsets:
        return False, False
    config = facts.inputs.config
    return (scalars.parse_bool(config.get("memory.memory_enabled"), True),
            scalars.parse_bool(config.get("memory.user_profile_enabled"), True))


def sections(facts: Facts) -> list[tuple[str, str]]:
    memory_on, user_on = enabled(facts)
    return [(target, block(facts, target)) for target, on in (("memory", memory_on), ("user", user_on)) if on]


def block(facts: Facts, target: str) -> str:
    entries = list(dict.fromkeys(_entries(facts, target)))
    if not entries:
        return ""
    shown = DELIMITER.join(_sanitized(entry, _FILES[target], target) for entry in entries)
    limit = scalars.parse_int(facts.inputs.config.get(f"memory.{target}_char_limit"), _DEFAULT_LIMITS[target])
    current = len(shown)
    pct = min(100, int((current / limit) * 100)) if limit > 0 else 0
    sep = "═" * 46
    return f"{sep}\n{_TITLES[target]} [{pct}% — {current:,}/{limit:,} chars]\n{sep}\n{shown}"


def _entries(facts: Facts, target: str) -> list[str]:
    """Stripped non-empty entries; a missing or undecodable file reads as none (strict decoding:
    a lossy view must never reach a writer, and the prompt has nothing to say about it)."""
    path = facts.inputs.home.path / "memories" / _FILES[target]
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return []
    return [e for e in (x.strip() for x in raw.split(DELIMITER)) if e]


def _sanitized(entry: str, filename: str, target: str) -> str:
    """A poisoned entry is replaced in the prompt only; the file keeps it so the user can see
    and remove it."""
    findings = threats.scan(entry, "strict") if not entry.startswith("[BLOCKED:") else []
    if not findings:
        return entry
    logger.warning("Memory entry from %s blocked at load time: %s", filename, ", ".join(findings))
    return (f"[BLOCKED: {filename} entry contained threat pattern(s): {', '.join(findings)}. "
            f"Removed from system prompt; use memory(action=remove, target='{target}') "
            f"to delete the original.]")
