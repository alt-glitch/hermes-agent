"""Plugin prompt sections (`[[prompt]]`): text added to the system prompt of new sessions.

A section is fixed when a session's prompt is built and kept for the session's life, so it never breaks
the prompt cache (`main`'s 9acf0db889 made plugin sections static for the same reason). Static text needs
no import; a handler section runs under the hook deadline and adds nothing when it fails or answers "".
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes_plugin import PromptFacts

    from hermes.plugins.runtime.host import Plugins

MAX_CHARS = 20_000


def prompt_sections(plugins: Plugins, facts: PromptFacts) -> tuple[tuple[str, str], ...]:
    """(section name, text) for each enabled plugin's sections with text, in plugin order."""
    from hermes.plugins.runtime.call import Failed

    out: list[tuple[str, str]] = []
    for entry, section in plugins.each_enabled(lambda m: m.prompts):
        text = section.text
        if section.handler is not None:
            result = plugins.call(entry.id, section.handler, facts, plugins.activation(entry.id).handle,
                                  deadline=plugins.hook_timeout)
            if isinstance(result, Failed):
                plugins.activation(entry.id).handle.log.warning("prompt section %s left out: %s", section.id,
                                                                result.reason)
                continue
            text = result if isinstance(result, str) else ""
        text = text.strip()
        if len(text) > MAX_CHARS:
            plugins.activation(entry.id).handle.log.warning("prompt section %s cut to %d characters", section.id,
                                                            MAX_CHARS)
            text = text[:MAX_CHARS]
        if text:
            out.append((f"plugin:{entry.id}.{section.id}", text))
    return tuple(out)
