"""GPT-Live handshake with a controlled peer. No key or provider error body reaches the renderer."""

import json
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.core.home import Home
from hermes.rpc import assembly
from hermes.rpc import methods as m
from hermes.rpc import voice_types as vt
from hermes.rpc.handlers import voice
from hermes.rpc.server import Call, Connection, Fail
from hermes.tools.net import Http, HttpError, Response


def test_profile_voice_readiness_and_mode_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("VOICE_TOOLS_OPENAI_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    client = Client(tmp_path)
    try:
        assert client.ok("voice.live_status") == {
            "mode": "chained", "available": False, "model": "gpt-live-1", "voice": "marin"}
        assert client.fails("voice.live_session", {"sdp": "v=0\r\n"}) == "unsupported"
        assert client.fails("voice.live_session", {"sdp": ""}) == "invalid_params"
        assert client.ok("voice.render", {"text": "<think>unspoken"}) == {"text": ""}
        assert client.ok("voice.render", {"text": "<think>private</think> **Hello**!"}) == {"text": "Hello!"}
        assert client.fails("voice.live_session", {"sdp": "v=0", "history": [
            {"role": "developer", "text": "not a past message"}]}) == "invalid_params"
        client.ok("config.set", {"changes": {"voice.voice_chat_mode": "gpt_live", "voice.gpt_live.voice": "cedar"}})
        client.ok("secrets.set", {"name": "VOICE_TOOLS_OPENAI_KEY", "value": "secret-one"})
        assert client.ok("voice.live_status") == {
            "mode": "gpt-live", "available": True, "model": "gpt-live-1", "voice": "cedar"}
        client.ok("config.set", {"changes": {"voice.gpt_live.base_url": "https://example.invalid/v1"}})
        assert not client.ok("voice.live_status")["available"]
        client.ok("config.set", {"changes": {"voice.gpt_live.api_key": "secret-two"}})
        assert client.ok("voice.live_status")["available"]
        assert "secret-" not in json.dumps(client.ok("config.get", {"keys": ["voice"]}))
    finally:
        client.close()


def test_live_voice_offer_and_answer_are_verbatim_and_failures_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "config.yaml").write_text("voice:\n  gpt_live:\n    voice: willow\n    instructions: Speak French\n")
    (tmp_path / ".env").write_text("VOICE_TOOLS_OPENAI_KEY=secret-one\nOPENAI_API_KEY=secret-two\n")
    offer = vt.LiveVoiceOffer(sdp="v=0\r\ns=offer\r\n", history=(
        vt.LiveVoiceMessage(role="user", text="Hi"),
        vt.LiveVoiceMessage(role="assistant", text="<think>private</think> Hello!")))
    answer = "v=0\r\ns=answer\r\n"
    attempts = 0

    def post(http: Http, url: str, **kwargs: Any) -> Response:
        nonlocal attempts
        attempts += 1
        assert url == "https://api.openai.com/v1/live/sessions"
        assert kwargs["headers"] == {"Authorization": "Bearer secret-one"}
        assert kwargs["redirects"] == 0
        body = kwargs["json_body"]
        assert body["transport"] == {"type": "webrtc", "sdp": offer.sdp}
        session = body["session"]
        assert session["audio"]["output"]["voice"] == "willow"
        assert session["delegation"] == {"type": "client"}
        assert session["instructions"].endswith("Speak French")
        assert session["input"] == [
            {"role": "user", "type": "message", "content": [{"type": "input_text", "text": "Hi"}]},
            {"role": "assistant", "type": "message", "content": [{"type": "output_text", "text": "Hello!"}]}]
        if attempts == 1:
            raise HttpError(403, "secret-one", b"secret-two", url)
        if attempts == 2:
            return Response(200, {}, b'{"session":{"key":"secret-one"}}', url)
        payload = {"transport": {"type": "webrtc", "sdp": answer}, "token": "secret-two"}
        return Response(200, {}, json.dumps(payload).encode(), url)

    monkeypatch.setattr(Http, "post", post)
    app = assembly.start(Home.at(tmp_path))
    try:
        call = Call(Connection(send=lambda text: None), app.services)
        assert voice.status(call, m.Empty()).available
        for match in ("403", "WebRTC"):
            with pytest.raises(Fail, match=match) as failure:
                voice.session(call, offer)
            assert "secret" not in str(failure.value)
        assert voice.session(call, offer) == vt.LiveVoiceAnswer(sdp=answer)
    finally:
        app.close()
