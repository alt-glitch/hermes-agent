"""TS12: no speech child inherits a credential Hermes reads, granted or not.

A TTS command provider and an STT command provider run `env`; whatever mix of credential names (every
voice key, every model-provider key in the provider table, `ANTHROPIC_AUTH_TOKEN`) and ordinary names
the profile's environment holds, and whichever of them `env_passthrough` grants, the child's environment
holds no credential and holds every granted name of the user's own (`MY_ASR_TOKEN` included).

Baseline counterexample (`main`): `ANTHROPIC_AUTH_TOKEN` passes `hermes_subprocess_env()`, the scrub
command providers use, because its blocklist names only ANTHROPIC_API_KEY and ANTHROPIC_TOKEN.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.integration.test_tools_tts import context

from hermes.model import providers
from hermes.tools.media.stt import transcribe
from hermes.tools.media.tts import text_to_speech

CREDENTIALS = sorted({"ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "OPENAI_API_KEY_2", "VOICE_TOOLS_OPENAI_KEY",
                      "ELEVENLABS_API_KEY", "GROQ_API_KEY", "XAI_API_KEY", "MISTRAL_API_KEY", "TOOL_GATEWAY_USER_TOKEN",
                      "HERMES_DASHBOARD_SESSION_TOKEN", "NOUS_API_KEY",
                      *(key for row in providers() for key in row.keys)})
# A user's own names, credential-shaped or not, pass when granted.
ORDINARY = ["MY_FLAG", "ASR_REGION", "MY_ASR_TOKEN", "LANG"]
names = st.lists(st.sampled_from(CREDENTIALS), min_size=1, max_size=6, unique=True)


def _child_env(dump: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in dump.splitlines() if "=" in line)


@given(held=names, granted=st.lists(st.sampled_from(CREDENTIALS + ORDINARY), max_size=6, unique=True))
@example(held=["ANTHROPIC_AUTH_TOKEN"], granted=[])
@example(held=["ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY"], granted=["ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "MY_FLAG"])
@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_speech_children_never_hold_credentials(held: list[str], granted: list[str]) -> None:
    env = {**{name: f"secret-{n}" for n, name in enumerate(held)}, **{name: "plain" for name in ORDINARY}}
    grants = json.dumps(granted)
    config = (f"tts:\n  provider: dump\n  providers:\n    dump:\n      format: wav\n      env_passthrough: {grants}\n"
              "      command: env > {output_path}\n"
              f"stt:\n  provider: dump\n  providers:\n    dump:\n      env_passthrough: {grants}\n"
              "      command: env > {output_path}\n")
    with tempfile.TemporaryDirectory() as tmp:
        ctx = context(Path(tmp) / "home", config, env)
        spoken = json.loads(text_to_speech({"text": "Hello.", "output_path": "env.wav"}, ctx))
        clip = Path(tmp) / "clip.ogg"
        clip.write_bytes(b"OggS" + b"\0" * 32)
        heard = transcribe(clip, ctx).to_dict()
        children = [_child_env(Path(spoken["file_path"]).read_text()), _child_env(heard["transcript"])]
    for child in children:
        leaked = [name for name in child if name in CREDENTIALS]
        assert not leaked, leaked
        assert not any(value.startswith("secret-") for value in child.values())
        assert all(child.get(name) == "plain" for name in granted if name in ORDINARY)
