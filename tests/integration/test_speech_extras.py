"""The optional speech paths use the same provisioner as real profile RPC calls."""

import importlib.resources
import tomllib
from pathlib import Path

from pm.environments.project import Project

ROOT = Path(__file__).resolve().parents[2]


def test_speech_extras_are_installable_from_the_locked_project() -> None:
    project = Project.load(ROOT)
    locked = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
    release = next(p for p in locked if p["name"] == "hermes-agent")
    packages = {p["name"]: p["version"] for p in locked}
    for extra, anchor in {
        "edge-tts": "edge_tts", "piper": "piper", "stt-whisper": "faster_whisper", "silk": "pilk",
        "wake-openwakeword": "pyopen_wakeword", "wake-porcupine": "pvporcupine", "wake-sherpa": "sherpa_onnx",
        "audio-io": "sounddevice",
    }.items():
        assert anchor in project.anchors_of(extra)
        assert extra in release["metadata"]["provides-extras"]
        required = {row["name"] for row in release["optional-dependencies"][extra]}
        _, requirements = project.expand(frozenset({extra}))
        for requirement in requirements:
            name, version = requirement.partition(";")[0].split("==")
            assert name in required and packages[name] == version
    voice, _ = project.expand(frozenset({"voice"}))
    assert {"stt-whisper", "audio-io"} <= voice
    assert "audio-io" not in project.expand(frozenset({"wake-openwakeword"}))[0]
    model = importlib.resources.files("hermes.tools.media.wake").joinpath("hey_hermes.tflite")
    assert model.read_bytes()[4:8] == b"TFL3"


def test_unsupported_platforms_can_use_the_client_microphone_without_whisper() -> None:
    project = Project.load(ROOT)
    for platform, system, machine in [("win32", "Windows", "ARM64"), ("darwin", "Darwin", "x86_64")]:
        env = {"sys_platform": platform, "platform_machine": machine, "platform_system": system}
        for blocked in ("stt-whisper", "piper", "wake-openwakeword"):
            assert not project.supported(blocked, env)
        assert project.supported("wake-sherpa", env)
        assert project.supported("edge-tts", env)
        assert project.supported("voice", env)
