"""The ElevenLabs sound effects port (`plugins/elevenlabs-sound-effects`) installed fresh, end to end.

`hermes plugins install <port> --enable` into a new home, then one real `hermes -z` turn per case with the
scripted model and a loopback ElevenLabs stand-in. What the differential test against `main` cannot reach
is here: the bundled skill's script resolves, settings `main` read raw are validated by plugin API 1,
and the endpoint and key refusals that need their own profile.
"""

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.e2e import fake_provider
from tests.integration.elevenlabs_standin import ElevenLabsStandIn, mp3

HERMES = Path(sys.executable).with_name("hermes")
SOURCE = Path(__file__).resolve().parents[2] / "plugins" / "elevenlabs-sound-effects"
PLUGIN = "elevenlabs-sound-effects"
TOOL = "elevenlabs_sound_effect"
SKILL = "elevenlabs-sound-effects:elevenlabs-sound-design"


@pytest.fixture
def standin() -> Iterator[ElevenLabsStandIn]:
    server = ElevenLabsStandIn(mp3(40))
    yield server
    server.close()


def hermes(home: Path, *args: str, key: str = "sk_standin") -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "ELEVENLABS_"))}
    env.update(HERMES_HOME=str(home), NO_COLOR="1", TZ="UTC", ELEVENLABS_API_KEY=key)
    return subprocess.run([str(HERMES), *args], env=env, cwd=home.parent, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=180, check=False)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    installed = hermes(home, "plugins", "install", str(SOURCE), "--enable")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    return home


def turn(home: Path, tmp_path: Path, settings: dict[str, str], steps: list[dict], *,
         key: str = "sk_standin") -> list[str]:
    """Run one turn; the tool messages the model got back."""
    log = tmp_path / "requests.jsonl"
    log.unlink(missing_ok=True)
    server = fake_provider.serve(steps, log)
    try:
        lines = [f"        {name}: {value}" for name, value in settings.items()]
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"plugins:\n  enabled: [{PLUGIN}]\n  entries:\n    {PLUGIN}:\n      settings:\n" + "\n".join(lines) + "\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        proc = hermes(home, "-z", "Make a sound.", key=key)
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    return [m["content"] for m in bodies[-1]["messages"] if m["role"] == "tool"]


def call(**arguments: object) -> list[dict]:
    return [{"tool_calls": [{"name": TOOL, "arguments": arguments}]}, {"text": "Done."}]


def test_the_bundled_skill_names_a_script_that_exists(home: Path, tmp_path: Path,
                                                     standin: ElevenLabsStandIn) -> None:
    steps = [{"tool_calls": [{"name": "skill_view", "arguments": {"name": SKILL}}]}, {"text": "Read it."}]
    [shown] = turn(home, tmp_path, {"api_base_url": standin.url}, steps)
    text = json.loads(shown)["content"]
    script = next(line.split('"')[1] for line in text.splitlines() if "sfx_tool.py\" probe" in line)
    assert Path(script).is_file() and Path(script).parent.name == "scripts", script
    assert "${HERMES_SKILL_DIR}" not in text


def test_a_hand_edited_format_outside_the_choices_falls_back_to_the_default(home: Path, tmp_path: Path,
                                                                          standin: ElevenLabsStandIn) -> None:
    # `main` refused the call ("output_format is 'wav_96000'; use one of ..."); plugin API 1 validates settings
    # against the manifest's choices and hands the plugin the default instead. Nothing is saved under a wrong
    # extension either way.
    [result] = turn(home, tmp_path, {"api_base_url": standin.url, "output_format": "wav_96000",
                                     "sound_model": "eleven_text_to_sound_v1"}, call(prompt="a coin pickup blip"))
    assert json.loads(result)["output_format"] == "mp3_44100_128"
    assert standin.requests[0]["query"] == {"output_format": ["mp3_44100_128"]}
    assert standin.requests[0]["body"]["model_id"] == "eleven_text_to_sound_v2"


@pytest.mark.parametrize(("base_url", "expected"), [
    ("https://api.elevenlabs.io:99999", "api_base_url must be an https URL"),
    ("ftp://api.elevenlabs.io", "api_base_url must be an https URL"),
    ("http://10.0.0.5:8080", "http is allowed only for localhost"),
])
def test_an_endpoint_that_would_leak_the_key_is_refused(home: Path, tmp_path: Path, base_url: str,
                                                        expected: str) -> None:
    [result] = turn(home, tmp_path, {"api_base_url": base_url}, call(prompt="rain"))
    assert expected in json.loads(result)["error"]


def test_a_key_with_characters_no_key_has_is_refused_before_sending(home: Path, tmp_path: Path,
                                                                   standin: ElevenLabsStandIn) -> None:
    [result] = turn(home, tmp_path, {"api_base_url": standin.url}, call(prompt="rain"), key="sk_ключ")
    assert json.loads(result) == {"error": "ELEVENLABS_API_KEY contains characters an API key cannot have; "
                                           "re-enter the key."}
    assert standin.requests == []
