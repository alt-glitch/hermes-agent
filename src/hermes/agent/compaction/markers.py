"""The text conventions shared by old stored rows and model-generated summaries.

Use the typed parts of a new summary or stub directly. Only an incoming string needs
these readers. Keep the spelling of a pruned file the same in a list and a pointer.
"""

import re
from functools import cache

from hermes.agent.compaction.policy import texts

SKILL_PREFIX = "[SKILL_PRUNED:"
_SKILL = re.compile(re.escape(SKILL_PREFIX) + r"[^\]]*?reload with skill_view\(name='([^']+)'\)")
_FILE = r"cache/pruned/[A-Za-z0-9_.-]+"
_ARCHIVE = re.compile(_FILE)
_POINTER = re.compile(rf" — full result: \S*?({_FILE})")
_DEMOTED = re.compile(r"\[[^\s\]]* output demoted at compaction — [\d,]+ chars preserved in session history\.")


def skills(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(m[1] for m in _SKILL.finditer(text)))


def archives(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_ARCHIVE.findall(text)))


def without_archives(text: str) -> str:
    """A stored summary's archive list is left out of the next summarization request."""
    heading = texts()["post"]["archive_heading"]
    if heading not in text:
        return text
    pattern = rf"\n*{re.escape(heading)}(?:\n- [^\n]*{_FILE})+(?=\n|$)"
    return re.sub(pattern, "", text).rstrip()


@cache
def snapshot_section() -> re.Pattern[str]:
    post = texts()["post"]
    headings = "|".join(re.escape(h) for h in (post["snapshot_heading"], post["legacy_heading"]))
    return re.compile(rf"(?ms)^(?:{headings})\s*\n.*?(?=^## |\Z)")


def pointer(content: str) -> str | None:
    if len(content) >= 2_000 or texts()["stubs"]["pointer"] not in content:
        return None
    return match[1] if (match := _POINTER.search(content)) else None


def demoted(content: str) -> bool:
    return len(content) < 1_000 and _DEMOTED.match(content) is not None
