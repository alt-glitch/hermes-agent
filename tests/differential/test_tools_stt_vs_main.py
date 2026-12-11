"""transcribe() answers as `main`'s `transcribe_audio` does and sends each vendor the same request.

Each case runs `main`'s function (in `main`'s environment, its own home) and ours against one recording
stand-in, reached through the base-URL keys and variables both read (STT_OPENAI_BASE_URL, GROQ_BASE_URL,
XAI_STT_BASE_URL, `stt.elevenlabs.base_url`, DEEPINFRA_BASE_URL). Compared: method, path, the auth headers,
the multipart fields (the file by name and bytes), and the result dict.

A case may name the extras it runs with (`INSTALLED`): `main` gets the packages its extras pin beside its
checkout (`main_extras` in the TTS comparison), ours gets them from its provisioner. Mistral is replayed: its
SDK has no base-URL setting on `main`'s STT path, so `main`'s process points the SDK's own server table at
the stand-in, and ours reads `stt.mistral.base_url`. faster-whisper runs for real on the CPU (the `tiny`
model, downloaded once into a cache both sides share) over NeuTTS's reference recording, and the
transcripts must be equal.
"""

import json
import os
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main
from tests.differential.test_tools_tts_vs_main import HF_HOME, MAIN_SITES, main_path
from tests.integration.test_tools_tts import Packages, Seen, StandIn, audio, context, needs_ffmpeg

from hermes.tools.media.stt import transcribe

pytestmark = [pytest.mark.platforms("linux"), requires_main, needs_ffmpeg]

_SPEECH = Path(__file__).parents[2] / "src/hermes/tools/media/tts/neutts_samples/jo.wav"
_MAIN = MAIN_SITES + r'''
if os.environ.get("HERMES_TEST_MISTRAL_SERVER"):
    from mistralai.client import sdkconfiguration
    sdkconfiguration.SERVERS[sdkconfiguration.SERVER_GLOBAL] = os.environ["HERMES_TEST_MISTRAL_SERVER"]
import json, sys
from speech.transcription.transcriber import transcribe_audio
print(json.dumps(transcribe_audio(json.load(sys.stdin))))
'''
_MATTERS = ("authorization", "xi-api-key")


def _main(home: Path, config: str, env: dict[str, str], clip: str, installed: tuple[str, ...] = ()) -> dict[str, Any]:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(config + "security:\n  allow_lazy_installs: false\n")
    run_env = {**os.environ, **env, **main_path(installed), "BENCH_HOME": str(home), "BENCH_CWD": str(home),
               "HERMES_DISABLE_LAZY_INSTALLS": "1"}
    done = subprocess.run([str(launcher()), "python", "-c", _MAIN], input=json.dumps(clip), capture_output=True,
                          text=True, env=run_env, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _ours(home: Path, config: str, env: dict[str, str], clip: str, installed: tuple[str, ...] = ()) -> dict[str, Any]:
    return transcribe(clip, context(home, config, env, packages=Packages(*installed))).to_dict()


def _requests(vendor: StandIn) -> list[dict[str, Any]]:
    out = []
    for seen in vendor.seen:
        fields: Any = seen.body.decode("utf-8", "replace")
        if seen.headers.get("content-type", "").startswith("multipart/"):
            fields = {k: (v if isinstance(v, str) else [v[0], len(v[1]), v[1][:4].hex()]) for k, v in
                      seen.form().items()}
        out.append({"method": seen.method, "path": seen.path, "query": seen.query, "fields": fields,
                    "headers": {k: v for k, v in seen.headers.items() if k in _MATTERS}})
    vendor.seen.clear()
    return out


def _routes(vendor: StandIn) -> None:
    def openai(seen: Seen) -> tuple[int, dict[str, str], bytes]:
        if seen.form()["model"] == "whisper-1":
            return 200, {"Content-Type": "text/plain"}, b"  plain words \n"
        return 200, {}, b'{"text": "json words"}'

    def picky(seen: Seen) -> tuple[int, dict[str, str], bytes]:
        if seen.form()["file"][0].endswith(".ogg"):
            return 400, {}, b'{"error": {"message": "Unsupported file format", "type": "invalid_request_error"}}'
        return 200, {}, b'{"text": "after transcode"}'
    vendor.route("POST", "/oa/audio/transcriptions", openai)
    vendor.route("POST", "/picky/audio/transcriptions", picky)
    vendor.route("POST", "/groq/audio/transcriptions", (200, {"Content-Type": "text/plain"}, b"groq words"))
    vendor.route("POST", "/x/stt", (200, {}, b'{"text": " grok words ", "language": "en", "duration": 0.5}'))
    vendor.route("POST", "/xbad/stt", (403, {}, b'{"error": {"message": "spending limit reached"}}'))
    vendor.route("POST", "/el/speech-to-text", (200, {}, b'{"text": "scribe words"}'))
    vendor.route("POST", "/elsilent/speech-to-text", (200, {}, b'{"text": ""}'))
    vendor.route("GET", "/di/models", (200, {}, json.dumps({"data": [
        {"id": "chat-x", "metadata": {"tags": ["chat"]}}, {"id": "openai/whisper-large-v3-turbo",
                                                          "metadata": {"tags": ["stt"]}}]}).encode()))
    vendor.route("POST", "/di/audio/transcriptions", (200, {}, b'{"text": "deep words"}'))
    vendor.route("POST", "/mi/v1/audio/transcriptions", (200, {}, json.dumps({
        "model": "voxtral-mini-2507", "text": " voxtral words ", "language": "en", "segments": [],
        "usage": {"prompt_audio_seconds": 1, "prompt_tokens": 4, "total_tokens": 9, "completion_tokens": 5}})
        .encode()))
    vendor.route("POST", "/mibad/v1/audio/transcriptions", (401, {}, b'{"message": "Unauthorized"}'))


def _cases(url: str, tool: Path) -> list[tuple[str, str, dict[str, str], str]]:
    """(label, config, environment, which clip)."""
    oa = {"OPENAI_API_KEY": "sk-test", "STT_OPENAI_BASE_URL": f"{url}/oa"}
    return [
        ("openai-whisper", "stt:\n  provider: openai\n", oa, "ogg"),
        ("openai-json-prompt", "stt:\n  provider: openai\n  language: ''\n  prompt: Names Zyx Qua\n  openai:\n"
                               "    model: gpt-4o-transcribe\n", oa, "ogg"),
        ("openai-config-base", f"stt:\n  openai:\n    base_url: {url}/oa\n    language: fr\n",
         {"OPENAI_API_KEY": "sk-test"}, "ogg"),
        ("openai-retranscode", f"stt:\n  provider: openai\n  openai:\n    base_url: {url}/picky\n"
                               "    model: gpt-4o-mini-transcribe\n", {"OPENAI_API_KEY": "sk-test"}, "ogg"),
        ("groq", "stt:\n  provider: groq\n", {"GROQ_API_KEY": "gk", "GROQ_BASE_URL": f"{url}/groq"}, "ogg"),
        ("groq-openai-model", "stt:\n  provider: groq\n  groq:\n    model: whisper-1\n",
         {"GROQ_API_KEY": "gk", "GROQ_BASE_URL": f"{url}/groq"}, "ogg"),
        ("xai", "stt:\n  provider: xai\n", {"XAI_API_KEY": "xk", "XAI_STT_BASE_URL": f"{url}/x"}, "ogg"),
        ("xai-auto-language", "stt:\n  provider: xai\n  language: ''\n  xai:\n    diarize: true\n",
         {"XAI_API_KEY": "xk", "XAI_STT_BASE_URL": f"{url}/x"}, "ogg"),
        ("xai-403", f"stt:\n  provider: xai\n  xai:\n    base_url: {url}/xbad\n", {"XAI_API_KEY": "xk"}, "ogg"),
        ("elevenlabs", f"stt:\n  provider: elevenlabs\n  elevenlabs:\n    base_url: {url}/el\n"
                       "    language_code: spa\n    tag_audio_events: true\n", {"ELEVENLABS_API_KEY": "ek"}, "ogg"),
        ("elevenlabs-silence", f"stt:\n  provider: elevenlabs\n  elevenlabs:\n    base_url: {url}/elsilent\n",
         {"ELEVENLABS_API_KEY": "ek"}, "ogg"),
        ("deepinfra", "stt:\n  provider: deepinfra\n", {"DEEPINFRA_API_KEY": "dk", "DEEPINFRA_BASE_URL": f"{url}/di"},
         "ogg"),
        ("autodetect-elevenlabs-before-deepinfra", f"stt:\n  elevenlabs:\n    base_url: {url}/el\n",
         {"ELEVENLABS_API_KEY": "ek", "DEEPINFRA_API_KEY": "dk"}, "ogg"),
        ("command", "stt:\n  provider: mine\n  providers:\n    mine:\n      language: fr\n"
                    "      command: \"printf '%s %s' {language} {format} > {output_path}\"\n", {}, "ogg"),
        ("command-fails", "stt:\n  provider: bad\n  providers:\n    bad:\n      command: echo nope >&2; exit 4\n", {},
         "ogg"),
        ("local-command", "stt:\n  provider: local_command\n  local:\n    language: de\n",
         {"HERMES_LOCAL_STT_COMMAND": f"{tool} {{input_path}} {{output_dir}} {{language}} {{model}}"}, "wav"),
        ("explicit-groq-no-key", "stt:\n  provider: groq\n", {}, "ogg"),
        ("explicit-openai-no-key", "stt:\n  provider: openai\n", {"OPENAI_API_KEY": ""}, "ogg"),
        ("unregistered", "stt:\n  provider: whatever\n", {}, "ogg"),
        ("disabled", "stt:\n  enabled: false\n", {}, "ogg"),
        ("nothing-configured", "", {"OPENAI_API_KEY": ""}, "ogg"),
        ("unsupported-format", "", {}, "xyz"),
        ("missing", "", {}, "missing"),
        ("mistral", f"stt:\n  provider: mistral\n  mistral:\n    base_url: {url}/mi\n",
         {"MISTRAL_API_KEY": "mk", "HERMES_TEST_MISTRAL_SERVER": f"{url}/mi"}, "ogg"),
        ("mistral-language-prompt", f"stt:\n  provider: mistral\n  language: fr\n  prompt: Zyx\n  mistral:\n"
                                    f"    base_url: {url}/mi\n    model: voxtral-small-latest\n",
         {"MISTRAL_API_KEY": "mk", "HERMES_TEST_MISTRAL_SERVER": f"{url}/mi"}, "ogg"),
        ("mistral-401", f"stt:\n  provider: mistral\n  mistral:\n    base_url: {url}/mibad\n",
         {"MISTRAL_API_KEY": "mk", "HERMES_TEST_MISTRAL_SERVER": f"{url}/mibad"}, "ogg"),
        ("mistral-autodetected", f"stt:\n  mistral:\n    base_url: {url}/mi\n",
         {"MISTRAL_API_KEY": "mk", "HERMES_TEST_MISTRAL_SERVER": f"{url}/mi", "OPENAI_API_KEY": ""}, "ogg"),
        ("local", "stt:\n  provider: local\n  local:\n    model: tiny\n", {}, "speech"),
        ("local-language-prompt", "stt:\n  provider: local\n  language: en-US\n  prompt: Jo\n  local:\n"
                                  "    model: tiny\n    vad: false\n", {}, "speech"),
        ("local-silence", "stt:\n  provider: local\n  local:\n    model: tiny\n", {}, "wav"),
    ]


# label -> the extras (our names) the case runs with; `main` gets the packages behind them.
INSTALLED: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(("mistral", "mistral-language-prompt", "mistral-401", "mistral-autodetected"), ("mistral",)),
    **dict.fromkeys(("local", "local-language-prompt", "local-silence"), ("stt-whisper",)),
}


# label -> why the rewrite differs on purpose. Only the Authorization header may differ in these.
INTENDED = {
    label: "SPK-1: main's STT sends the keyless placeholder `not-needed` to a private base_url even when "
           "OPENAI_API_KEY is set, while its TTS sends the key; the one resolver both paths now share sends the "
           "configured key first and the placeholder only when no key exists (the keyless rule's intent, #25193)."
    for label in ("openai-config-base", "openai-retranscode")}
# label -> why `main` fails where ours transcribes.
MAIN_FAILS = {
    "mistral-language-prompt": "main passes stt.prompt to mistralai 2.10.1's transcriptions.complete(), which has "
                               "no `prompt` parameter: every Mistral transcription fails with TypeError while a "
                               "prompt is set. Ours sends it as the `prompt` field, as 52eb8eb533 documents.",
}


def _without_auth(side: tuple[dict[str, Any], list[dict[str, Any]]]) -> Any:
    return side[0], [{k: v for k, v in r.items() if k != "headers"} for r in side[1]]


def test_transcribe_as_main(tmp_path: Path) -> None:
    clips = {"ogg": tmp_path / "voice note.ogg", "wav": tmp_path / "note.wav", "xyz": tmp_path / "note.xyz",
             "missing": tmp_path / "gone.ogg", "speech": _SPEECH}
    clips["ogg"].write_bytes(audio("ogg"))
    clips["wav"].write_bytes(audio("wav"))
    clips["xyz"].write_bytes(b"x")
    tool = tmp_path / "fake-whisper"
    tool.write_text('#!/bin/sh\nprintf "heard %s %s" "$3" "$4" > "$2/out.txt"\n')
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    differences = []
    with StandIn() as vendor:
        _routes(vendor)
        for label, config, env, which in _cases(vendor.url, tool):
            env = {"PATH": os.environ["PATH"], "HERMES_LOCAL_STT_LANGUAGE": "", "HF_HOME": str(HF_HOME), **env}
            sides = {}
            for side, runner in (("main", _main), ("ours", _ours)):
                result = runner(tmp_path / side / label, config, env, str(clips[which]), INSTALLED.get(label, ()))
                sides[side] = (result, _requests(vendor))
            if label in MAIN_FAILS:
                assert sides["main"] == ({"success": False, "transcript": "",
                                          "error": "Mistral transcription failed: TypeError"}, []), label
                assert sides["ours"][0]["success"] and sides["ours"][1][0]["fields"]["prompt"] == "Zyx", label
            elif label in INTENDED:
                assert {h["authorization"] for h in (r["headers"] for r in sides["main"][1])} == {"Bearer not-needed"}
                assert _without_auth(sides["main"]) == _without_auth(sides["ours"]), label
            elif sides["main"] != sides["ours"]:
                differences.append(f"{label}:\n  main: {json.dumps(sides['main'])[:2000]}\n"
                                   f"  ours: {json.dumps(sides['ours'])[:2000]}")
    assert not differences, "\n".join(differences)
