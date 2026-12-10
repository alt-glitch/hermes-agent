"""The identity slot (SOUL.md or the default), the docs paragraph and the Alibaba model line."""
from __future__ import annotations

import logging
import re

from hermes.agent.prompt import _texts as texts
from hermes.agent.prompt import _threats as threats
from hermes.agent.prompt._context_files import read_text, truncate
from hermes.agent.prompt.facts import Facts

logger = logging.getLogger(__name__)

DEFAULT = texts.DEFAULT_IDENTITY
# Plugin-era desktop builds appended a frozen Bot Mode roster to SOUL.md; it is dead weight now.
_LEGACY_HEADING = "## Messaging other agents"
_LEGACY_SECTION = re.compile(r"\n*" + re.escape(_LEGACY_HEADING) + r"[ \t]*\n.*?(?=\n## |\Z)", re.DOTALL)


def soul(facts: Facts) -> str | None:
    """SOUL.md from the profile home, scanned and capped; None when absent or empty.
    Subagents that skip context files skip it too."""
    if facts.skip_context_files:
        return None
    path = facts.inputs.home.path / "SOUL.md"
    try:
        if not path.exists():
            return None
        content = (read_text(path, facts) or "").strip()
    except (OSError, UnicodeDecodeError) as error:
        logger.debug("Could not read SOUL.md from %s: %s", path, error)
        return None
    if _LEGACY_HEADING in content:
        content = (_LEGACY_SECTION.sub("\n", content).strip() + "\n").strip()
    if not content:
        return None
    return truncate(_scanned(content, _user_authored(facts)), "SOUL.md", facts, read_path=str(path))


def _user_authored(facts: Facts) -> bool:
    """A SOUL.md is the user's own file unless a profile distribution owns it: `hermes profile
    install <git-url>` copies a third-party SOUL.md in unscanned, so its scan hits still block.
    An unparseable manifest is still a distribution (fail closed)."""
    manifest = facts.inputs.home.path / "distribution.yaml"
    if not manifest.is_file():
        return True
    try:
        from hermes.core.config.yaml import parse
        data = parse(manifest.read_text(encoding="utf-8-sig")) or {}
    except Exception as error:  # any parse failure means "a distribution we cannot read"
        logger.debug("Could not read distribution manifest %s: %s", manifest, error)
        return False
    owned = data.get("distribution_owned") if isinstance(data, dict) else None
    return bool(owned) and isinstance(owned, list) and "SOUL.md" not in owned


def _scanned(content: str, user_authored: bool) -> str:
    content = content.removeprefix("﻿")
    findings = threats.scan(content, "context")
    if not findings:
        return content
    if user_authored:
        logger.warning("Context file SOUL.md matched injection pattern(s) %s; loaded anyway because it is the "
                       "user's own file in HERMES_HOME", ", ".join(findings))
        return content
    logger.warning("Context file SOUL.md blocked: %s", ", ".join(findings))
    return f"[BLOCKED: SOUL.md contained potential prompt injection ({', '.join(findings)}). Content not loaded.]"


def docs_paragraph(facts: Facts, skills_index: str) -> str:
    """The skill_view pointer needs both the tool and the hermes-agent skill in the index."""
    if "skill_view" in facts.names and "- hermes-agent:" in skills_index:
        return texts.HELP_WITH_SKILL
    return texts.HELP_NO_SKILL


def alibaba(facts: Facts) -> str:
    """Alibaba's Coding Plan reports every model as "glm-4.7"; name the real one."""
    i = facts.inputs
    if i.provider != "alibaba":
        return ""
    return (f"You are powered by the model named {i.model.rsplit('/', 1)[-1]}. "
            f"The exact model ID is {i.model}. "
            f"When asked what model you are, always answer based on this information, "
            f"not on any model name returned by the API.")
