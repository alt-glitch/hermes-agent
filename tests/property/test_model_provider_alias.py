"""PROVIDER-ALIAS: one provider name means one provider on every surface.

For any spelling a user can type (built-in aliases, plugin names and aliases, legacy catalog
aliases, with random case and surrounding whitespace), the main runtime (``auth.resolve_provider``),
``/model`` (``models.normalize_provider``), fallback chains, auxiliary/vision routing and image
routing all agree with ``providers.table.canonical_id``, which is case-insensitive and idempotent.
Two documented exceptions keep their own names: the managed llama.cpp runtime's picker ids on the
``/model`` surface, and local-server names on the image-routing probes.
"""

import pytest
from hypothesis import example, given, settings, strategies as st


def _names() -> list[str]:
    import providers
    from hermes_cli import providers as hp
    from hermes_cli.models_catalog_static import _PROVIDER_ALIASES as catalog
    from providers.table import BUILTIN_ALIASES

    names = set(BUILTIN_ALIASES) | set(BUILTIN_ALIASES.values()) | set(hp.ALIASES) | set(catalog.keys())
    for profile in providers.list_providers():
        names.add(profile.name)
        names.update(profile.aliases)
    names.update({"qwen", "google", "opencode", "kimi", "claude", "mylab", "custom"})
    return sorted(n for n in names if n)


NAMES = _names()


def _spelled(draw_case: list[bool], name: str, pad: str) -> str:
    cased = "".join(c.upper() if flip else c for c, flip in zip(name, draw_case + [False] * len(name)))
    return f"{pad}{cased}{pad[::-1]}"


spellings = st.builds(
    _spelled, st.lists(st.booleans(), max_size=24), st.sampled_from(NAMES), st.sampled_from(["", " ", "\t", "  "]))


@settings(max_examples=400, deadline=None)
@given(spellings)
@example("qwen")
@example("google")
@example("opencode")
@example("kimi")
@example("Claude")
def test_every_surface_agrees(spelling):
    from agent.auxiliary_client import _normalize_aux_provider
    from agent.image_routing import _canonical_provider
    from hermes_cli.auth import AuthError, resolve_provider
    from hermes_cli.fallback_config import _normalize_provider_id
    from hermes_cli.models import _PICKER_IDENTITIES, normalize_provider
    from providers.table import LOCAL_SERVER_NAMES, canonical_id

    key = spelling.strip().lower()
    want = canonical_id(spelling)
    assert canonical_id(want) == want
    assert canonical_id(spelling.upper()) == want == canonical_id(key)
    assert _normalize_provider_id(spelling) == want
    if key not in _PICKER_IDENTITIES:
        assert normalize_provider(spelling) == want
    if key != "main":
        assert _normalize_aux_provider(spelling) == want
    if key not in LOCAL_SERVER_NAMES:
        assert _canonical_provider(spelling) == want
    if key != "auto":
        try:
            assert resolve_provider(spelling) == want
        except AuthError:
            pass  # unknown to the runtime registry here (no credentials, or a named custom provider)


@pytest.mark.parametrize("name,want", [("qwen", "qwen-oauth"), ("google", "gemini"), ("opencode", "opencode-zen"),
                                       ("kimi", "kimi-coding"), ("Claude", "anthropic"), ("mylab", "mylab")])
def test_confirmed_divergences_resolve_to_the_runtime_provider(name, want):
    from providers.table import canonical_id

    assert canonical_id(name) == want
