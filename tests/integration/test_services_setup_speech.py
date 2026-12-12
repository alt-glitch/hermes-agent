"""Speech setup through the public wizard and the profile's real TTS/STT credential selection."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.endpoint import provider_id
from hermes.core.home import Home
from hermes.core.secret import Secret
from hermes.model import Cancel
from hermes.services.setup import start
from hermes.services.setup.commands import terminal_sign_in
from hermes.services.setup.flow import Wizard
from hermes.services.setup.steps import (
    Back,
    Choice,
    Done,
    Keyed,
    Masked,
    Outcome,
    Picked,
    SignedIn,
    SignIn,
    SignInFailed,
    Step,
    Text,
    Typed,
)
from hermes.services.setup.steps import Cancel as Escape
from hermes.services.setup.wizard import Request
from hermes.tools.media.stt import HomeSpeech, Settings, provider
from hermes.tools.media.stt.cloud import Job, xai
from hermes.tools.media.stt.streaming import plan
from hermes.tools.media.tts import xai as xai_credentials
from hermes.tools.media.tts.vendors import Call, speak_xai
from hermes.tools.net import Http, Response


def pick(wizard: Wizard, match: str) -> Step | Done:
    step = wizard.now
    assert isinstance(step, Step) and isinstance(step.ask, Choice)
    index = next(i for i, label in enumerate(step.ask.options) if match in label)
    return wizard.answer(Picked(index))


def test_edge_keeps_a_custom_id_and_allows_a_new_one_after_back(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("tts:\n  edge:\n    voice: de-DE-FlorianNeural\n  provider: edge\n")
    wizard = start(tmp_path, {}, Request.SECTION_TTS)
    step = pick(wizard, "Edge TTS")
    assert isinstance(step, Step) and isinstance(step.ask, Choice)
    assert step.ask.options[step.ask.default].endswith("de-DE-FlorianNeural")
    assert "language" in step.ask.description
    wizard.answer(Back())
    pick(wizard, "Edge TTS")
    custom = pick(wizard, "Other voice")
    assert isinstance(custom, Step) and isinstance(custom.ask, Text) and custom.ask.default == "de-DE-FlorianNeural"
    ending = wizard.answer(Typed("fr-FR-EloiseNeural"))
    assert isinstance(ending, Done) and ending.outcome is Outcome.COMPLETED
    assert ConfigStore(tmp_path).user()["tts"]["edge"]["voice"] == "fr-FR-EloiseNeural"


def test_credential_is_masked_and_reused_without_switching_the_chat_provider(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("model: primary\ntts:\n  use_gateway: true\n")
    wizard = start(tmp_path, {}, Request.SECTION_TTS)
    step = pick(wizard, "OpenAI TTS")
    assert isinstance(step, Step) and isinstance(step.ask, Masked)
    ending = wizard.answer(Keyed(Secret("voice-test-secret")))
    assert isinstance(ending, Done) and "voice-test-secret" not in repr(ending)
    store = ConfigStore(tmp_path)
    assert store.env().raw["VOICE_TOOLS_OPENAI_KEY"] == "voice-test-secret"
    assert store.user()["tts"] == {"provider": "openai"}
    assert store.user()["model"] == "primary" and "voice-test-secret" not in store.config_path.read_text()
    assert isinstance(pick(start(tmp_path, {}, Request.SECTION_TTS), "OpenAI TTS"), Done)


def test_skip_and_login_failure_offer_edge_and_escape_preserves_the_old_choice(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    original = "tts:\n  provider: custom\n"
    config.write_text(original)
    wizard = start(tmp_path, {}, Request.SECTION_TTS)
    pick(wizard, "xAI TTS")
    login = pick(wizard, "OAuth")
    assert isinstance(login, Step) and isinstance(login.ask, SignIn)
    fallback = wizard.answer(SignInFailed(provider_id("xai-oauth")))
    assert isinstance(fallback, Step) and fallback.key == "tts.edge.voice"
    wizard.answer(Escape())
    assert config.read_text() == original and not (tmp_path / ".env").exists()


def test_subscription_choice_uses_managed_gateway_even_with_a_direct_key(tmp_path: Path) -> None:
    env = {"TOOL_GATEWAY_USER_TOKEN": "managed", "OPENAI_API_KEY": "other"}
    wizard = start(tmp_path, env, Request.SECTION_TTS)
    assert isinstance(pick(wizard, "Nous Subscription"), Done)
    assert ConfigStore(tmp_path).user()["tts"]["provider"] == "nous"
    assert not (tmp_path / ".env").exists()


def test_configure_transcription_in_tools_then_reopen_the_profile(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("stt:\n  enabled: false\n  use_gateway: true\n")
    wizard = start(tmp_path, {"HOME": str(tmp_path)}, Request.SECTION_TOOLS)
    pick(wizard, "Reconfigure")
    pick(wizard, "Speech-to-Text")
    key = pick(wizard, "ElevenLabs")
    assert isinstance(key, Step) and isinstance(key.ask, Masked)
    wizard.answer(Keyed(Secret("scribe-secret")))
    pick(wizard, "scribe_v1")
    assert isinstance(pick(wizard, "Done"), Done)
    store = ConfigStore(tmp_path)
    settings = Settings.of(HomeSpeech.of(Home.at(tmp_path), store.env().raw))
    assert settings.enabled and provider(settings) == "elevenlabs"
    assert settings.own("elevenlabs")["model_id"] == "scribe_v1"
    assert "use_gateway" not in store.user()["stt"] and "scribe-secret" not in store.config_path.read_text()


def test_xai_signin_keeps_chat_unset_and_binds_login_to_vendor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.model.credentials.login import xai as login

    monkeypatch.setattr(login, "sign_in", lambda *a, **kw: {"tokens": {"access_token": "login-token",
                                                                        "refresh_token": "refresh"}})
    env = {"HOME": str(tmp_path), "HERMES_HOME": str(tmp_path)}
    wizard = start(tmp_path, env, Request.SECTION_TTS)
    pick(wizard, "xAI TTS")
    ask = pick(wizard, "OAuth")
    assert isinstance(ask, Step) and isinstance(ask.ask, SignIn)
    signed = terminal_sign_in(tmp_path, env)(ask.ask)
    assert isinstance(signed, SignedIn)
    wizard.answer(signed)
    assert isinstance(wizard.answer(Typed("mira")), Done)
    assert not json.loads((tmp_path / "auth.json").read_text()).get("active_provider")
    store = ConfigStore(tmp_path)
    assert store.user()["tts"] == {"provider": "xai", "xai": {"voice_id": "mira"}}
    store.set(("stt",), {"provider": "xai", "streaming": True, "xai": {"base_url": "https://ignored.example"}})
    settings = Settings.of(HomeSpeech.of(Home.at(tmp_path), env))
    live = plan(settings)
    assert live and live.url.startswith("wss://api.x.ai/v1/stt?")
    assert live.headers["Authorization"] == "Bearer login-token"
    paid = Settings.of(HomeSpeech.of(Home.at(tmp_path), {**env, "XAI_API_KEY": "metered-key"}))
    direct = plan(paid)
    assert direct and direct.url.startswith("wss://ignored.example/stt?")
    assert direct.headers["Authorization"] == "Bearer metered-key"
    requests: list[tuple[str, str]] = []

    def post(self: Http, url: str, **kwargs: Any) -> Response:
        requests.append((url, kwargs["headers"]["Authorization"]))
        if url.endswith("/tts"):
            assert kwargs["json_body"]["voice_id"] == "mira"
            return Response(200, {}, b"spoken", url)
        return Response(403 if len(requests) == 2 else 200, {}, b'{"text":"heard"}', url)

    monkeypatch.setattr(Http, "post", post)
    monkeypatch.setattr(xai_credentials, "refresh", lambda *a, **kw: SimpleNamespace(access_token="rotated"))
    clip = str(tmp_path / "check.mp3")
    call = Call({**store.user()["tts"], "xai": {"voice_id": "mira", "base_url": "https://ignored.example"}},
                store.user(), env, tmp_path, Cancel(), None)
    speak_xai(call, "This is a test.", clip)
    assert Path(clip).read_bytes() == b"spoken"
    assert xai(Job(settings, clip, "", None, Cancel(), None)).transcript == "heard"
    assert requests == [
        ("https://api.x.ai/v1/tts", "Bearer login-token"),
        ("https://api.x.ai/v1/stt", "Bearer login-token"),
        ("https://api.x.ai/v1/stt", "Bearer rotated"),
    ]
