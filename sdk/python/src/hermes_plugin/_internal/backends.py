"""Service families a plugin can provide a backend for, each chosen by name in its config key.

API 1 names the families; each family's protocol is defined when its owner opens the family to plugins
(the host refuses a `[[backend]]` whose family it cannot bind yet, with that reason).
"""

from hermes_plugin._internal.api_version import ApiVersion

FAMILIES: dict[str, str] = {
    "web_search": "web.search_backend",
    "image": "image_gen.provider",
    "speech": "tts.provider",
    "memory": "memory.provider",
    "terminal": "terminal.backend",
    "delegation": "delegation.backend",
    "browser_page": "",
}
"""Family -> the config key that picks a backend by name ("" for `browser_page`: the backend holding the
session's live page is used)."""

SINCE: dict[str, ApiVersion] = {
    "terminal": ApiVersion(1, 6),
    "delegation": ApiVersion(1, 6),
    "browser_page": ApiVersion(1, 6),
}
"""Families added after 1.0, and the API version a plugin declares to provide one."""

OPTIONAL_KEYS: dict[str, frozenset[str]] = {
    "terminal": frozenset({"summary", "check", "doctor", "setup", "prompt"}),
    "delegation": frozenset({"summary", "check", "route_keys"}),
    "browser_page": frozenset({"summary"}),
}
"""(1.6) The optional `[[backend]]` keys each family reads; a key outside its family's set is a problem."""
