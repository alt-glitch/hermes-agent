"""Who runs a conversation's turns: Hermes' own agent loop, or `main`'s opt-in Codex app-server runtime.

`main` hands a whole turn to a `codex app-server` subprocess (Codex's own tool runtime and login) when
`model.openai_runtime` is `codex_app_server` and the provider is `openai`, `openai-codex` or a named endpoint
(`providers.<name>`, also as `custom:<name>`) (`hermes_cli/runtime_provider.py`
`_maybe_apply_codex_app_server_runtime`; anonymous `custom` and every other provider ignore the setting).
The operator left that runtime out of this version (SPEC-v1 section 6, item 11): `requested` still reads the
setting, and `left_out_notice` is the one plain line a profile that asks for it is shown; its turns run on
Hermes' own loop with the configured provider, and the setting stays in config.yaml for a Hermes that has the
runtime.
"""

import enum
from collections.abc import Mapping

from hermes.core.config.views import ModelSection
from hermes.model.custom_endpoints import select

ELIGIBLE = frozenset({"openai", "openai-codex"})


class TurnRuntime(enum.StrEnum):
    HERMES = "auto"
    CODEX_APP_SERVER = "codex_app_server"


AVAILABLE = frozenset({TurnRuntime.HERMES})

NOTICE = ("The Codex app-server runtime (model.openai_runtime: codex_app_server) is not available in this version "
          "of Hermes: turns run on Hermes' own agent loop with the configured provider ({provider}). The setting is "
          "kept in config.yaml.")


def requested(config: Mapping[str, object]) -> TurnRuntime:
    """The runtime config.yaml asks for. Unset, empty or unknown is Hermes' own (`main`'s "auto"); a provider
    the runtime does not apply to asks for Hermes' own whatever the setting says."""
    model = ModelSection.of(config)
    if model.openai_runtime.strip().lower() != TurnRuntime.CODEX_APP_SERVER:
        return TurnRuntime.HERMES
    provider = model.provider.strip().lower()
    match = select(config, provider, frozenset()) if provider else None
    named = match is not None and isinstance(match[0], str)
    return TurnRuntime.CODEX_APP_SERVER if provider in ELIGIBLE or named else TurnRuntime.HERMES


def left_out_notice(config: Mapping[str, object]) -> str | None:
    """The line to show when config.yaml asks for a runtime this version does not have, else None."""
    if requested(config) in AVAILABLE:
        return None
    return NOTICE.format(provider=ModelSection.of(config).provider)


__all__ = ["NOTICE", "TurnRuntime", "left_out_notice", "requested"]
