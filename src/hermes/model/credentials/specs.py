"""Every provider's `RefreshSpec`, by provider id: the table `oauth.refresh` and `credential_for` consult."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from hermes.model.credentials.login import anthropic, codex, minimax, nous, qwen, xai
from hermes.model.credentials.oauth import RefreshSpec

CODEX = codex.SPEC
SPECS: Mapping[str, RefreshSpec] = MappingProxyType(
    {spec.provider: spec for spec in (codex.SPEC, nous.SPEC, anthropic.SPEC, xai.SPEC, qwen.SPEC, minimax.SPEC)}
)
