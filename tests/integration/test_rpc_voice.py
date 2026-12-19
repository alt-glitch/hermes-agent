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


class _ElevenLabs:
    """A local stand-in for ElevenLabs' `GET /v1/voices`, answering `status` with `body`; records the keys it saw."""

    def __init__(self) -> None:
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.status, self.body, self.keys = 200, b"{}", []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                outer.keys.append((self.path, self.headers.get("xi-api-key")))
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(outer.body)))
                self.end_headers()
                self.wfile.write(outer.body)

            def log_message(self, *_: object) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join()


def test_the_voice_picker_lists_the_elevenlabs_accounts_voices_and_never_the_key(tmp_path: Path) -> None:
    """main /api/audio/elevenlabs/voices: the profile's key asks `GET /v1/voices`; labels are "Name (category)";
    no key is not available; a refused key is `unauthorized` (main answers 200 with that, never an error)."""
    stand_in = _ElevenLabs()
    client = Client(tmp_path)
    try:
        (tmp_path / "config.yaml").write_text(f"tts:\n  elevenlabs:\n    base_url: {stand_in.url}\n")
        assert client.ok("voice.elevenlabs_voices") == {"available": False, "voices": [], "error": ""}
        assert stand_in.keys == []
        (tmp_path / ".env").write_text("ELEVENLABS_API_KEY=el-secret-1\n")
        stand_in.body = json.dumps({"voices": [
            {"voice_id": "v1", "name": "Rachel", "category": "premade"}, {"voice_id": "v2", "name": "Mine"},
            {"name": "no id"}, "junk"]}).encode()
        listed = client.ok("voice.elevenlabs_voices")
        assert listed == {"available": True, "error": "", "voices": [
            {"voice_id": "v1", "label": "Rachel (premade)"}, {"voice_id": "v2", "label": "Mine"}]}
        assert stand_in.keys == [("/v1/voices", "el-secret-1")]
        assert "el-secret-1" not in json.dumps(listed) and "el-secret-1" not in json.dumps(client.events)
        stand_in.status = 401
        assert client.ok("voice.elevenlabs_voices") == {"available": False, "voices": [], "error": "unauthorized"}
        stand_in.status, stand_in.body = 500, b"oops"
        assert client.ok("voice.elevenlabs_voices")["error"] == "unreachable"
    finally:
        client.close()
        stand_in.close()
