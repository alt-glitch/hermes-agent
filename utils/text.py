"""Facade: the text sanitizers live in ``hermes_core.text``; these names stay importable from here
until the subsystems that import them move to the kernel."""

from hermes_core.text import (
    sanitize_display_text,
    strip_ansi,
    strip_tool_metadata_text,
    strip_unicode_tags,
    strip_unicode_tags_deep,
)

__all__ = [
    "sanitize_display_text",
    "strip_ansi",
    "strip_tool_metadata_text",
    "strip_unicode_tags",
    "strip_unicode_tags_deep",
]
