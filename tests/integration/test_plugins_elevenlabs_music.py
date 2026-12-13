"""The ElevenLabs Music port (`plugins/elevenlabs-music`) through the real plugin host, at the plugin boundary.

What the differential test against `main` cannot reach through `hermes -z` is here: a chat app's short wait (the job
id and the wake instructions, then the song from the job tool), a job that outlives the plugin's close, the library
methods the desktop calls (`tracks.list`, `tracks.get`, `tracks.audio`), and a strict setting's refusal as the model
reads it. Each holds `main`'s behaviour: music_tools.py `_pending`/`job_view`, jobs.py, dashboard/plugin_api.py,
elevenlabs_api.py `read_settings`.
"""

import json
import os
import shutil
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.integration.elevenlabs_standin import ElevenLabsStandIn, mp3, song

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.plugins import Plugins
from hermes.plugins.bindings.rpc import PluginRpcError, call_rpc
from hermes.plugins.bindings.tools import tool_specs
from hermes.tools.registry.types import ConversationState, ToolContext

SOURCE = Path(__file__).resolve().parents[2] / "plugins" / "elevenlabs-music"
PLUGIN = "elevenlabs-music"


@pytest.fixture
def standin() -> Iterator[ElevenLabsStandIn]:
    server = ElevenLabsStandIn(mp3(40))
    yield server
    if server.gate is not None:
        server.gate.set()
    server.close()


def install(home: Path, url: str, **settings: object) -> dict[str, str]:
    shutil.copytree(SOURCE, home / "plugins" / PLUGIN, ignore=shutil.ignore_patterns("__pycache__"))
    lines = "".join(f"        {key}: {json.dumps(value)}\n" for key, value in {"api_base_url": url, **settings}.items())
    (home / "config.yaml").write_text(f"plugins:\n  enabled: [{PLUGIN}]\n  entries:\n    {PLUGIN}:\n      settings:\n"
                                      + lines)
    return {"HOME": str(home), "PATH": os.environ.get("PATH", ""), "ELEVENLABS_API_KEY": "sk_standin"}


class Conversation:
    """The music tools as a conversation on *platform* calls them (the host's own tool binding)."""

    def __init__(self, home: Path, environ: dict[str, str], platform: str = "cli") -> None:
        self.plugins = Plugins.open(Home.at(home), environ)
        specs, _clashes = tool_specs(self.plugins)
        self.tools = {spec.name: spec for spec in specs}
        self.ctx = ToolContext(home=Home.at(home), cwd=home, environ=environ,
                               config=ConfigStore(home).load(lookup=environ.get), session_id="s1",
                               platform=platform, state=ConversationState())

    def __call__(self, name: str, **args: object) -> dict[str, Any]:
        return json.loads(self.tools[name].handler(args, self.ctx))


def test_in_a_chat_app_a_long_song_returns_the_job_and_the_wake_then_the_song(tmp_path: Path,
                                                                            standin: ElevenLabsStandIn) -> None:
    body, headers = song({"song_metadata": {"title": "Slow Burn"}}, mp3(50))
    standin.reply(200, body, headers)
    standin.gate = gate = threading.Event()
    chat = Conversation(tmp_path, install(tmp_path, standin.url, chat_app_wait_seconds=0), platform="telegram")
    try:
        started = chat("elevenlabs_music_compose", prompt="slow burn soul")
        assert started["status"] == "running" and len(started["job_id"]) == 12
        assert f'echo elevenlabs music job {started["job_id"]}", background=true, notify=true' in started["next_step"]
        asked = chat("elevenlabs_music_job", job_id=started["job_id"], wait_seconds=0)
        assert "do not arm another wake" in asked["next_step"]  # the user asking mid-job: the first wake delivers it
        gate.set()
        done = chat("elevenlabs_music_job", job_id=started["job_id"], wait_seconds=60)
    finally:
        gate.set()
        chat.plugins.close()
    assert done["title"] == "Slow Burn" and done["job_id"] == started["job_id"]
    assert Path(done["file_path"]).read_bytes() == mp3(50) and done["media_tag"] == f"MEDIA:{done['file_path']}"


def test_a_job_running_when_the_plugin_closes_finishes_and_a_later_process_reads_it(
        tmp_path: Path, standin: ElevenLabsStandIn) -> None:
    body, headers = song({"song_metadata": {"title": "Afterglow"}}, mp3(30))
    standin.reply(200, body, headers)
    standin.gate = gate = threading.Event()
    environ = install(tmp_path, standin.url, chat_app_wait_seconds=0)
    first = Conversation(tmp_path, environ, platform="discord")
    started = first("elevenlabs_music_compose", prompt="afterglow")
    first.plugins.close()
    gate.set()
    later = Conversation(tmp_path, environ, platform="discord")
    try:
        done = later("elevenlabs_music_job", job_id=started["job_id"], wait_seconds=60)
    finally:
        later.plugins.close()
    assert done["title"] == "Afterglow"


def test_a_strict_setting_is_refused_in_the_words_main_used(tmp_path: Path, standin: ElevenLabsStandIn) -> None:
    cli = Conversation(tmp_path, install(tmp_path, standin.url, store_for_editing="yes"))
    try:
        refused = cli("elevenlabs_music_compose", prompt="a jingle")
    finally:
        cli.plugins.close()
    assert refused == {"error": "plugins.entries.elevenlabs-music.settings.store_for_editing must be true or false "
                                "(got 'yes')"}
    assert standin.requests == []


def test_a_relative_file_is_the_conversations_and_its_stems_land_in_the_library(tmp_path: Path,
                                                                              standin: ElevenLabsStandIn) -> None:
    from tests.integration.elevenlabs_standin import archive

    (tmp_path / "take.wav").write_bytes(b"RIFF" + bytes(40))
    standin.reply(200, archive({"vocals.wav": b"RIFF" + bytes(60), "drums.flac": b"fLaC" + bytes(20)}),
                  {"content-type": "application/zip"})
    cli = Conversation(tmp_path, install(tmp_path, standin.url))
    try:
        split = cli("elevenlabs_music_stems", file_path="take.wav")
        listed = call_rpc(cli.plugins, PLUGIN, "tracks.list", {})
    finally:
        cli.plugins.close()
    assert [s["stem"] for s in split["stems"]] == ["vocals", "drums"]
    assert standin.requests[0]["body"]["files"][0]["name"] == "take.wav"
    assert standin.requests[0]["query"] == {"output_format": ["mp3_44100_128"]}
    assert listed["totals"]["stem"]["count"] == 2 and {t["stem"] for t in listed["tracks"]} == {"vocals", "drums"}


def _real_mp3() -> bytes:
    """One second of a tone, encoded by ffmpeg (the conversion decodes it); the stand-in's frames otherwise."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        return mp3(40)
    return subprocess.run([ffmpeg, "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1",
                           "-f", "mp3", "-"], capture_output=True, check=True, timeout=30).stdout


def test_the_library_methods_answer_as_the_dashboard_routes_did(tmp_path: Path, standin: ElevenLabsStandIn) -> None:
    audio = _real_mp3()
    body, headers = song({"song_metadata": {"title": "Tide"}, "composition_plan": {"chunks": [
        {"text": "[Verse]\nwaves", "duration_ms": 4000, "positive_styles": ["folk"]}]},
        "words_timestamps": [{"text": "waves", "start_ms": 0, "end_ms": 300}]}, audio)
    standin.reply(200, body, headers)
    cli = Conversation(tmp_path, install(tmp_path, standin.url))
    plugins = cli.plugins
    try:
        made = cli("elevenlabs_music_compose", prompt="folk tide")
        listed = call_rpc(plugins, PLUGIN, "tracks.list", {"limit": 10})
        one = call_rpc(plugins, PLUGIN, "tracks.get", {"id": made["track_id"]})
        original = call_rpc(plugins, PLUGIN, "tracks.audio", {"id": made["track_id"]})
        refusals = []
        for method, params in (("tracks.get", {"id": "nope"}), ("tracks.get", {"id": "ffffffffffff"}),
                               ("tracks.audio", {"id": made["track_id"], "format": "aiff"}),
                               ("tracks.list", {"limit": 0})):
            with pytest.raises(PluginRpcError) as refused:
                call_rpc(plugins, PLUGIN, method, params)
            refusals.append(str(refused.value))
        os.link(made["file_path"], tmp_path / "backup.mp3")  # a backup tool's hard link: never served
        with pytest.raises(PluginRpcError, match="another hard link"):
            call_rpc(plugins, PLUGIN, "tracks.audio", {"id": made["track_id"]})
        (tmp_path / "backup.mp3").unlink()
        converted = (call_rpc(plugins, PLUGIN, "tracks.audio", {"id": made["track_id"], "format": "wav"})
                     if shutil.which("ffmpeg") else None)
    finally:
        plugins.close()
    assert listed["readable"] == listed["total"] == 1 and listed["tracks"][0]["exists"] is True
    assert listed["totals"]["song"]["count"] == 1
    assert one["track"]["title"] == "Tide" and one["words"][0]["text"] == "waves" and one["plan"]["chunks"]
    assert original["path"] == made["file_path"] and original["mime"] == "audio/mpeg"
    assert original["bytes"] == len(audio)
    assert refusals == ["track id must be 12 hex characters", "no track with that id in this profile",
                        "format must be original or one of flac, mp3, ogg, wav",
                        "limit must be a whole number from 1 to 5000"]
    if converted is not None:
        path = Path(converted["path"])
        assert path.parent.name == "converted" and path.read_bytes()[:4] == b"RIFF"
        assert converted["file_name"].endswith(".wav") and converted["mime"] == "audio/wav"
