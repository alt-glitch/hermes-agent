"""SPK-2: reasoning text never reaches a voice.

Every reasoning tag name a model emits (`THINK_TAG_NAMES`), in any case, closed (with or without
attributes, a differently-cased closing tag) or cut off mid-stream, is silent in `spoken_text`, and the
text after a closed block is still spoken. The same holds through the `text_to_speech` tool: a command
provider writes back the exact script it was handed.

Baseline counterexample (`main`'s `prepare_spoken_text` hardcodes `<think`):
`<thinking>SECRET PLAN</thinking>Hello there.` became `<thinking>SECRET PLAN< >Hello there.`.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.integration.test_tools_tts import context

from hermes.tools.media.tts import THINK_TAG_NAMES, spoken_text, text_to_speech

prose = st.text(alphabet="abcdefghij klmnop.,!?", max_size=30)
cased = st.sampled_from(THINK_TAG_NAMES).flatmap(
    lambda name: st.tuples(*(st.sampled_from(sorted({c.lower(), c.upper()})) for c in name)).map("".join))


def block(open_name: str, close_name: str, attrs: bool, closed: bool, secret: str) -> str:
    opening = f"<{open_name}{' kind=\"x\"' if attrs else ''}>"
    return opening + secret + (f"</{close_name}>" if closed else "")


@given(open_name=cased, attrs=st.booleans(), closed=st.booleans(), before=prose, after=prose,
       case_flip=st.booleans())
@example(open_name="thinking", attrs=False, closed=True, before="", after="", case_flip=False)
@settings(max_examples=300)
def test_reasoning_is_silent(open_name: str, attrs: bool, closed: bool, before: str, after: str,
                             case_flip: bool) -> None:
    close_name = open_name.swapcase() if case_flip else open_name
    text = f"{before} {block(open_name, close_name, attrs, closed, 'SECRET PLAN')} Afterword {after}"
    spoken = spoken_text(text)
    assert "SECRET" not in spoken and "PLAN" not in spoken and "<" not in spoken
    if closed:
        assert "Afterword" in spoken


@given(open_name=cased, closed=st.booleans())
@example(open_name="thinking", closed=True)
@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_the_tool_never_hands_reasoning_to_a_provider(open_name: str, closed: bool) -> None:
    config = ("tts:\n  provider: echo\n  providers:\n    echo:\n      format: wav\n"
              "      command: cat {input_path} > {output_path}\n")
    with tempfile.TemporaryDirectory() as tmp:
        ctx = context(Path(tmp) / "home", config)
        text = f"Hello there. {block(open_name, open_name, False, closed, 'SECRET PLAN')} Afterword."
        result = json.loads(text_to_speech({"text": text, "output_path": "said.wav"}, ctx))
        said = Path(result["file_path"]).read_text()
    assert "SECRET" not in said and said.startswith("Hello there.")
    if closed:
        assert "Afterword" in said
