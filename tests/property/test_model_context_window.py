"""CTX-LENGTH: a model id resolves to its own family's context window, and a dated, variant, vendor-prefixed
or differently cased spelling of a known model resolves to the same window as the bare id.

Counterexample from `main`: `glm-5-20250101` resolved to `glm-5.2` (1,048,576; glm-5 is 204,800) and
`grok-4-20260101` to `grok-4.20` (1,000,000; grok-4 is 256,000): `.` was turned into `-` and matched as a
substring of the date. Mixed-case keys (`deepseek-ai/DeepSeek-V3.2`) could never match a lowered id.
"""
from __future__ import annotations

import tomllib
from importlib import resources

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.model.metadata import DEFAULT_CONTEXT, context_window

TABLE = tomllib.loads(resources.files("hermes.model").joinpath("models.toml").read_text(encoding="utf-8"))["context"]
PLAIN = sorted(k for k in TABLE if not k.endswith("-"))
DECORATIONS = st.fixed_dictionaries({
    "vendor": st.sampled_from(["", "openrouter-vendor/", "z-ai/"]),
    "date": st.sampled_from(["", "-20260101", "-2025-08-07", "@20250514"]),
    "variant": st.sampled_from(["", ":nitro", ":free"]),
    "upper": st.booleans(),
})


def _decorate(key: str, d: dict[str, object]) -> str:
    name = key if "/" in key else f"{d['vendor']}{key}"
    name = f"{name}{d['date']}" + ("" if ":" in key else str(d["variant"]))
    return name.upper() if d["upper"] else name


@given(st.sampled_from(PLAIN), DECORATIONS)
@example("glm-5", {"vendor": "", "date": "-20250101", "variant": "", "upper": False})
@example("grok-4", {"vendor": "", "date": "-20260101", "variant": "", "upper": False})
@example("deepseek-ai/DeepSeek-V3.2", {"vendor": "", "date": "", "variant": "", "upper": False})
def test_any_spelling_of_a_known_model_gets_its_window(key: str, decoration: dict[str, object]) -> None:
    if f"{key}{decoration['variant']}" in TABLE:
        decoration = {**decoration, "variant": ""}  # `glm-5.2:free` is a model of its own
    assert context_window(_decorate(key, decoration)) == TABLE[key]


@given(st.sampled_from(PLAIN))
def test_a_configured_window_wins_and_an_unknown_model_gets_the_default(key: str) -> None:
    assert context_window(key, configured=4096) == 4096
    assert context_window("zz-unheard-of-model") == DEFAULT_CONTEXT
