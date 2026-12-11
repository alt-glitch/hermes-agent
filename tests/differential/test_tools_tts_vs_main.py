"""text_to_speech answers as `main`'s does and sends each vendor the same request.

Every case runs `main`'s `text_to_speech_tool` (in `main`'s environment, its own home) and ours against the
same recording stand-in, pointed at through the base-URL config keys and variables both read. Compared:
each request's method, path, query, the headers that carry auth, the JSON body; and the result, with each
side's output directory written as `<OUT>`. Cases where the rewrite differs on purpose are listed in
`INTENDED`.

A case may name the extras it runs with. `main` then gets the packages its extras pin (elevenlabs, mistralai,
edge-tts, KittenTTS with main's misaki fork), installed once with uv beside `main`'s checkout and added after
its own site-packages (`main_extras`); ours gets the same extras from its provisioner. ElevenLabs and Mistral
are replayed against the stand-in (`main`'s SDKs reach it through their base-URL settings). Edge runs for real
against Microsoft's service (no account needed) and KittenTTS runs for real on the CPU; for those the file's
container, codec and duration are compared (Edge's bytes differ between two identical requests).

Not reachable: NeuTTS (`neutts[all]==1.4.1` requires Python < 3.14 and both trees run 3.14, so `main`'s own
extra is empty here; only the refusal is compared).
"""

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from main_tree import CHECKOUT, launcher, requires_main, venv
from tests.integration.test_tools_tts import Packages, StandIn, audio, context, needs_ffmpeg

from hermes.tools.media.tts import spoken_text, text_to_speech

pytestmark = [pytest.mark.platforms("linux"), requires_main, needs_ffmpeg]

# The local engines' model weights and Piper's voices, shared by both sides and kept between runs.
HF_HOME = (CHECKOUT.parent / "tmp" / "main-extras" / "hf") if CHECKOUT is not None else Path("hf")
PIPER_VOICES = HF_HOME.with_name("piper-voices")
_PIPER_VOICE = "en_US-lessac-medium"


def piper_voice() -> Path:
    """The default Piper voice, downloaded once with piper's own downloader. Both sides then find it in
    `tts.piper.voices_dir` and run no download (`main` would run its downloader in a child interpreter that
    lacks the extra packages it was given)."""
    if not (PIPER_VOICES / f"{_PIPER_VOICE}.onnx.json").is_file():
        PIPER_VOICES.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, "-m", "piper.download_voices", _PIPER_VOICE, "--download-dir",
                        str(PIPER_VOICES)], check=True, timeout=600, env={**os.environ, "HF_HOME": str(HF_HOME)})
    return PIPER_VOICES

# `main`'s pins for the packages behind its speech extras, grouped as they are installed beside it.
MAIN_EXTRAS: dict[str, tuple[str, ...]] = {
    "sdk": ("elevenlabs==1.59.0", "mistralai==2.10.1", "edge-tts==7.3.1"),
    "whisper": ("faster-whisper==1.2.1", "av==18.1.0"),
    "kittentts": (
        "kittentts @ https://github.com/KittenML/KittenTTS/releases/download/0.8.1/kittentts-0.8.1-py3-none-any.whl",
        "misaki[en] @ git+https://github.com/NousResearch/misaki.git@f03fd2be7346952a83d3d4845c217fc7667f322d",
        "soundfile==0.14.0"),
    "piper": ("piper-tts==1.8.0",),
}
# Our extra -> the group that gives `main` the same engine.
FOR_MAIN = {"edge-tts": "sdk", "tts-premium": "sdk", "mistral": "sdk", "stt-whisper": "whisper",
            "kittentts": "kittentts", "piper": "piper"}
# main's own override: misaki lists spacy-curated-transformers, whose fitting release caps Python below 3.14.
_OVERRIDES = "spacy-curated-transformers; sys_platform == 'never'\n"


def main_extras(group: str) -> Path:
    """A directory holding `group`'s packages for `main`'s interpreter, every package `main` already has kept
    at its version; built with uv on first use (under `<main's parent>/tmp/main-extras`) and reused."""
    assert CHECKOUT is not None
    wanted = MAIN_EXTRAS[group]
    digest = hashlib.sha256(repr(wanted).encode()).hexdigest()[:10]
    where = CHECKOUT.parent / "tmp" / "main-extras" / f"{group}-{digest}"
    if (where / "site").is_dir():
        return where
    python = venv() / "bin" / "python"
    building = where.with_name(where.name + ".building")
    shutil.rmtree(building, ignore_errors=True)
    building.mkdir(parents=True)
    frozen = subprocess.run(["uv", "pip", "freeze", "--python", str(python)], capture_output=True, text=True,
                            check=True).stdout
    (building / "constraints.txt").write_text("".join(f"{line}\n" for line in frozen.splitlines()
                                                      if "==" in line and " @ " not in line))
    (building / "overrides.txt").write_text(_OVERRIDES)
    subprocess.run(["uv", "pip", "install", "-q", "--python", str(python), "--target", str(building / "site"),
                    "-c", str(building / "constraints.txt"), "--override", str(building / "overrides.txt"), *wanted],
                   check=True, timeout=3000)
    shutil.rmtree(where, ignore_errors=True)
    building.rename(where)
    return where


def main_path(installed: tuple[str, ...]) -> dict[str, str]:
    """The environment that gives `main` the packages behind *installed* (our extra names)."""
    groups = sorted({FOR_MAIN[name] for name in installed if name in FOR_MAIN})
    return {"HERMES_TEST_MAIN_SITES": os.pathsep.join(str(main_extras(g) / "site") for g in groups)}


# Put first in every `main` script: the extra packages come after main's own site-packages.
MAIN_SITES = r'''
import os, site
for _site in filter(None, os.environ.get("HERMES_TEST_MAIN_SITES", "").split(os.pathsep)):
    site.addsitedir(_site)
'''

_MAIN = MAIN_SITES + r'''
import json, sys
from tools.tts_tool import text_to_speech_tool
args = json.load(sys.stdin)
print(json.dumps(json.loads(text_to_speech_tool(text=args.get("text", ""), **{k: args.get(k) for k in (
    "output_path", "speed", "instructions", "voice_id", "find_voices")}))))
'''
_KEYS = {"OPENAI_API_KEY": "sk-test", "XAI_API_KEY": "xk", "MINIMAX_API_KEY": "mk", "MINIMAX_GROUP_ID": "g7",
         "GEMINI_API_KEY": "gk", "DEEPINFRA_API_KEY": "dk"}
_MATTERS = ("authorization", "xi-api-key", "x-goog-api-key", "content-type")


def _main(home: Path, config: str, env: dict[str, str], args: dict[str, Any],
          installed: tuple[str, ...] = ()) -> dict[str, Any]:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(config + "security:\n  allow_lazy_installs: false\n")
    run_env = {**os.environ, **env, **main_path(installed), "BENCH_HOME": str(home), "BENCH_CWD": str(home),
               "HERMES_DISABLE_LAZY_INSTALLS": "1"}
    done = subprocess.run([str(launcher()), "python", "-c", _MAIN], input=json.dumps(args), capture_output=True,
                          text=True, env=run_env, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _ours(home: Path, config: str, env: dict[str, str], args: dict[str, Any],
          installed: tuple[str, ...] = ()) -> dict[str, Any]:
    ctx = context(home, config, env, platform=env.get("HERMES_SESSION_PLATFORM", "cli"), packages=Packages(*installed))
    return json.loads(text_to_speech(args, ctx))


def _requests(vendor: StandIn) -> list[dict[str, Any]]:
    out = []
    for seen in vendor.seen:
        body: Any = seen.body.decode("utf-8", "replace")
        if seen.headers.get("content-type", "").startswith("application/json") and seen.body:
            body = seen.json()
        out.append({"method": seen.method, "path": seen.path, "query": seen.query, "body": body,
                    "headers": {k: v.split(";")[0] for k, v in seen.headers.items() if k in _MATTERS}})
    vendor.seen.clear()
    return out


def _normal(result: dict[str, Any], out: Path, home: Path) -> dict[str, Any]:
    text = json.dumps(result).replace(str(out), "<OUT>").replace(str(home), "<HOME>")
    return json.loads(text)


def _cases(url: str) -> list[tuple[str, str, dict[str, str], dict[str, Any]]]:
    """(label, config, environment, arguments); `output_path` is filled in per side."""
    openai = f"tts:\n  provider: openai\n  openai:\n    base_url: {url}/v1\n"
    return [
        ("openai", openai, {}, {"text": "**Hello** there, see `x` at https://e.test/a."}),
        ("openai-options", openai + "    language: de\n    consent_attestation: yes-i-agree\n", {},
         {"text": "Hallo.", "speed": 9, "instructions": "Whisper."}),
        ("openai-telegram", openai, {"HERMES_SESSION_PLATFORM": "telegram"}, {"text": "Voice note."}),
        ("openai-opus-refused", openai.replace("/v1\n", "/refuses-opus\n"), {"HERMES_SESSION_PLATFORM": "telegram"},
         {"text": "Voice note."}),
        ("openai-long", openai + "    max_text_length: 40\n", {}, {
            "text": "One sentence is here. Another sentence follows it. A third one closes the paragraph."}),
        ("openai-401", openai.replace("/v1\n", "/denied\n"), {}, {"text": "x."}),
        ("openai-no-key", "tts:\n  provider: openai\n", {"OPENAI_API_KEY": ""}, {"text": "x."}),
        ("openai-keyless-local", openai, {"OPENAI_API_KEY": ""}, {"text": "x."}),
        ("xai", f"tts:\n  provider: xai\n  xai:\n    base_url: {url}/xai\n    speed: 3\n    sample_rate: 44100\n",
         {}, {"text": "Hi there.\n\nSecond paragraph."}),
        ("minimax", f"tts:\n  provider: minimax\n  minimax:\n    base_url: {url}/v1/t2a_v2\n", {}, {"text": "Hi."}),
        ("minimax-error", f"tts:\n  provider: minimax\n  minimax:\n    base_url: {url}/bad/t2a_v2\n", {},
         {"text": "Hi."}),
        ("gemini", f"tts:\n  provider: gemini\n  gemini:\n    base_url: {url}/g\n", {}, {"text": "Hi."}),
        ("gemini-403", f"tts:\n  provider: gemini\n  gemini:\n    base_url: {url}/g\n    model: m\n", {},
         {"text": "Hi."}),
        ("deepinfra", "tts:\n  provider: deepinfra\n", {"DEEPINFRA_BASE_URL": f"{url}/di"}, {"text": "Hi."}),
        ("command", "tts:\n  provider: mine\n  providers:\n    mine:\n      format: wav\n"
                    "      command: cat {input_path} > {output_path}\n", {}, {"text": "Hello `$(id)` there."}),
        ("empty", openai, {}, {"text": "  "}),
        ("cleaned-away", openai, {}, {"text": "```\nonly code\n```"}),
        ("traversal", openai, {}, {"text": "x", "output_path": "a/../b.mp3"}),
        ("directive", openai, {}, {"text": "x", "output_path": "MEDIA:/tmp/x.mp3"}),
        ("edge-missing", "tts:\n  provider: edge\n", {}, {"text": "Hi."}),
        ("piper-missing", "tts:\n  provider: piper\n", {}, {"text": "Hi."}),
        ("find-voices-wrong-provider", openai, {}, {"find_voices": {"query": "orc"}}),
        ("voice-id-ignored", openai, {}, {"text": "Hi.", "voice_id": "../../x"}),
        ("elevenlabs", f"tts:\n  provider: elevenlabs\n  elevenlabs:\n    base_url: {url}/el\n",
         {"ELEVENLABS_API_KEY": "ek"}, {"text": "Hello from **ElevenLabs**."}),
        ("elevenlabs-voice-telegram", f"tts:\n  provider: elevenlabs\n  elevenlabs:\n    base_url: {url}/el\n"
                                      "    voice_id: v0ice\n    model_id: eleven_flash_v2_5\n",
         {"ELEVENLABS_API_KEY": "ek", "HERMES_SESSION_PLATFORM": "telegram"}, {"text": "Voice note."}),
        ("elevenlabs-401", f"tts:\n  provider: elevenlabs\n  elevenlabs:\n    base_url: {url}/eldenied\n",
         {"ELEVENLABS_API_KEY": "ek"}, {"text": "Hi."}),
        ("mistral", f"tts:\n  provider: mistral\n  mistral:\n    base_url: {url}/mi\n", {"MISTRAL_API_KEY": "mk"},
         {"text": "Bonjour, **le monde**."}),
        ("mistral-telegram", f"tts:\n  provider: mistral\n  mistral:\n    base_url: {url}/mi\n    voice_id: v2\n",
         {"MISTRAL_API_KEY": "mk", "HERMES_SESSION_PLATFORM": "telegram"}, {"text": "Voice note."}),
        ("mistral-422", f"tts:\n  provider: mistral\n  mistral:\n    base_url: {url}/mibad\n",
         {"MISTRAL_API_KEY": "mk"}, {"text": "Hi."}),
        ("edge", "tts:\n  provider: edge\n", {}, {"text": "Hello there, this is a **test**."}),
        ("edge-voice-speed", "tts:\n  provider: edge\n  edge:\n    voice: en-GB-RyanNeural\n    speed: 1.25\n", {},
         {"text": "Good morning."}),
        ("edge-telegram", "tts:\n  provider: edge\n", {"HERMES_SESSION_PLATFORM": "telegram"}, {"text": "Voice note."}),
        ("kittentts", "tts:\n  provider: kittentts\n", {}, {"text": "Hello there, this is Kitten."}),
        ("kittentts-voice-telegram", "tts:\n  provider: kittentts\n  kittentts:\n    voice: Bella\n    speed: 1.2\n",
         {"HERMES_SESSION_PLATFORM": "telegram"}, {"text": "A voice note."}),
        ("neutts-missing", "tts:\n  provider: neutts\n", {}, {"text": "Hi."}),
        ("piper", f"tts:\n  provider: piper\n  piper:\n    voices_dir: {PIPER_VOICES}\n", {},
         {"text": "Hello there, this is Piper."}),
        ("piper-knobs-telegram", f"tts:\n  provider: piper\n  piper:\n    voices_dir: {PIPER_VOICES}\n"
                                 "    length_scale: 1.3\n    noise_scale: 0\n    noise_w_scale: 0\n",
         {"HERMES_SESSION_PLATFORM": "telegram"}, {"text": "A voice note."}),
    ]


# label -> the extras (our names) the case runs with; `main` gets the packages behind them.
INSTALLED: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(("elevenlabs", "elevenlabs-voice-telegram", "elevenlabs-401"), ("tts-premium",)),
    **dict.fromkeys(("mistral", "mistral-telegram", "mistral-422"), ("mistral",)),
    **dict.fromkeys(("edge", "edge-voice-speed", "edge-telegram"), ("edge-tts",)),
    **dict.fromkeys(("kittentts", "kittentts-voice-telegram"), ("kittentts",)),
    **dict.fromkeys(("piper", "piper-knobs-telegram"), ("piper",)),
}


# Piper's default noise makes each run's length differ (1.66 s and 1.54 s, then 1.63 s and 1.68 s, for one
# text on one side): its duration is not compared; `piper-knobs-telegram` turns the noise off and compares it.
RANDOM_LENGTH = frozenset({"piper"})

# label -> why the rewrite differs on purpose.
INTENDED: dict[str, str] = {
    "openai-keyless-local": "SPK-1: main's STT accepts a keyless private base_url (a local OpenAI-compatible "
                            "server) and its TTS refuses the same block; the one shared resolver accepts it on both.",
}


def _routes(vendor: StandIn) -> None:
    mp3, ogg, pcm = audio("mp3"), audio("ogg"), audio("wav")[44:]

    def speech(seen: Any) -> tuple[int, dict[str, str], bytes]:
        return 200, {"Content-Type": "audio/ogg" if seen.json()["response_format"] == "opus" else "audio/mpeg"}, (
            ogg if seen.json()["response_format"] == "opus" else mp3)
    vendor.route("POST", "/v1/audio/speech", speech)
    vendor.route("POST", "/refuses-opus/audio/speech", lambda seen: (
        (400, {}, b'{"error": {"message": "response_format: literal_error opus"}}')
        if seen.json()["response_format"] == "opus" else (200, {"Content-Type": "audio/mpeg"}, mp3)))
    vendor.route("POST", "/denied/audio/speech", (401, {}, b'{"error": {"message": "Incorrect API key"}}'))
    vendor.route("POST", "/xai/tts", (200, {"Content-Type": "audio/mpeg"}, mp3))
    vendor.route("POST", "/v1/t2a_v2", (200, {}, json.dumps({"base_resp": {"status_code": 0},
                                                              "data": {"audio": mp3.hex()}}).encode()))
    vendor.route("POST", "/bad/t2a_v2", (200, {}, b'{"base_resp": {"status_code": 1004, "status_msg": "bad key"}}'))
    vendor.route("POST", "/g/v1beta/models/gemini-2.5-flash-preview-tts:generateContent", (200, {}, json.dumps(
        {"candidates": [{"content": {"parts": [{"inlineData": {"data": base64.b64encode(pcm).decode()}}]}}]})
        .encode()))
    vendor.route("POST", "/g/v1beta/models/m:generateContent", (403, {}, b'{"error": {"message": "denied"}}'))
    vendor.route("GET", "/di/models", (200, {}, json.dumps({"data": [
        {"id": "hexgrad/Kokoro-82M", "metadata": {"tags": ["tts"]}}]}).encode()))
    vendor.route("POST", "/di/audio/speech", (200, {"Content-Type": "audio/mpeg"}, mp3))

    def elevenlabs(seen: Any) -> tuple[int, dict[str, str], bytes]:
        opus = seen.query["output_format"][0].startswith("opus")
        return 200, {"Content-Type": "audio/ogg" if opus else "audio/mpeg"}, ogg if opus else mp3
    for voice in ("pNInz6obpgDQGcFmaJgB", "v0ice"):
        vendor.route("POST", f"/el/v1/text-to-speech/{voice}", elevenlabs)
    vendor.route("POST", "/eldenied/v1/text-to-speech/pNInz6obpgDQGcFmaJgB", (401, {}, json.dumps(
        {"detail": {"status": "invalid_api_key", "message": "Invalid API key"}}).encode()))
    vendor.route("POST", "/mi/v1/audio/speech", lambda seen: (200, {}, json.dumps({"audio_data": base64.b64encode(
        ogg if seen.json()["response_format"] == "opus" else mp3).decode()}).encode()))
    vendor.route("POST", "/mibad/v1/audio/speech", (422, {}, json.dumps(
        {"detail": [{"loc": ["body", "voice_id"], "msg": "unknown voice", "type": "value_error"}]}).encode()))


def _facts(result: dict[str, Any], out: Path) -> dict[str, Any] | None:
    """The written file's container, codec, channels, rate and duration (ffprobe), when the call wrote one."""
    path = Path(str(result.get("file_path") or "").replace("<OUT>", str(out)))
    if not result.get("success") or not path.is_file():
        return None
    probe = subprocess.run([str(shutil.which("ffprobe")), "-v", "error", "-show_entries",
                            "format=format_name,duration:stream=codec_name,channels,sample_rate", "-of", "json",
                            str(path)], capture_output=True, text=True, check=False)
    if probe.returncode != 0:   # a command provider may write anything (the `command` case writes the text)
        return {"not audio": path.read_bytes().hex()}
    found = json.loads(probe.stdout)
    stream = found["streams"][0]
    return {"format": found["format"]["format_name"], "codec": stream["codec_name"], "channels": stream["channels"],
            "rate": stream["sample_rate"], "seconds": round(float(found["format"]["duration"]), 2)}


def test_text_to_speech_as_main(tmp_path: Path) -> None:
    piper_voice()
    differences = []
    with StandIn() as vendor:
        _routes(vendor)
        for label, config, env, args in _cases(vendor.url):
            env = {**_KEYS, "HF_HOME": str(HF_HOME), **env}
            sides = {}
            for side, runner in (("main", _main), ("ours", _ours)):
                home, out = tmp_path / side / label / "home", tmp_path / side / label / "out"
                call = {**args, "output_path": args.get("output_path", str(out / "speech.mp3"))}
                result = _normal(runner(home, config, env, call, INSTALLED.get(label, ())), out, home)
                facts = _facts(result, out)
                if facts is not None and label in RANDOM_LENGTH:
                    facts.pop("seconds")
                sides[side] = (result, _requests(vendor), facts)
            if label in INTENDED:
                assert not sides["main"][0]["success"] and sides["ours"][0]["success"], label
                assert sides["ours"][1][0]["headers"]["authorization"] == "Bearer not-needed"
            elif sides["main"] != sides["ours"]:
                differences.append(f"{label}:\n  main: {json.dumps(sides['main'])[:2500]}\n"
                                   f"  ours: {json.dumps(sides['ours'])[:2500]}")
    assert not differences, "\n".join(differences)


_SPOKEN_MAIN = r'''
import json, sys
from speech.synthesis.text_normalize import prepare_spoken_text
print(json.dumps([prepare_spoken_text(t, max_chars=None) for t in json.load(sys.stdin)]))
'''


def test_spoken_text_as_main(tmp_path: Path) -> None:
    """The cleaner over `main`'s identifier corpus and Markdown samples (reasoning tags excluded: SPK-2)."""
    corpus = json.loads((Path(os.environ["HERMES_MAIN"]) / "tests/fixtures/identifier_speech_corpus.json")
                        .read_text())
    texts = [row[0] for key in ("identifier_tokens", "pass_through_tokens") for row in corpus[key]]
    assert len(texts) >= 13
    texts += ["# Weather\nIt is 11-17°C, ~5 km/h wind, A$50, 20%.\n- one\n- two: done",
              "| a | b |\n|---|---|\n| 1 | 2 |", "See [the docs](https://x.test/a_(b)) and ![img](p.png).",
              "Use `rm -rf` then ~~old~~ **bold** _it_ → next… \U0001F600", "MEDIA:/Users/me/file.xlsx. Then",
              "Version v2.1.0-beta.3 of meta-llama/Llama-3.3-70B, sha256:e3b0c44298fc1c149afbf4c8996fb924 done",
              "⚠️ File-mutation verifier: 2 files\n  • a.py\n  • b.py\nAll good.",
              "Here is the list:", "final score 3:2", "user@example.com wrote 2026/06/02 and.or"]
    home = tmp_path / "home"
    home.mkdir()
    done = subprocess.run([str(launcher()), "python", "-c", _SPOKEN_MAIN], input=json.dumps(texts),
                          capture_output=True, text=True, timeout=120, check=False,
                          env={**os.environ, "BENCH_HOME": str(home), "BENCH_CWD": str(home)})
    assert done.returncode == 0, done.stderr[-2000:]
    theirs = json.loads(done.stdout.strip().splitlines()[-1])
    mismatched = [(t, a, b) for t, a, b in zip(texts, theirs, [spoken_text(t) for t in texts], strict=True) if a != b]
    assert not mismatched, "\n".join(f"{t!r}\n  main: {a!r}\n  ours: {b!r}" for t, a, b in mismatched)
