"""text_to_speech answers as `main`'s does and sends each vendor the same request.

Every case runs `main`'s `text_to_speech_tool` (in `main`'s environment, its own home) and ours against the
same recording stand-in, pointed at through the base-URL config keys and variables both read. Compared:
each request's method, path, query, the headers that carry auth, the JSON body; and the result, with each
side's output directory written as `<OUT>`. Cases where the rewrite differs on purpose are listed in
`INTENDED`.

Not reachable this way: ElevenLabs and Mistral (`main`'s environment lacks their SDKs, so `main` refuses
before any request; ours is checked against the stand-in in tests/integration), Edge (a websocket to
Microsoft that edge-tts cannot be pointed elsewhere; neither environment has edge-tts, so only the
refusal is compared), the local engines (not installed on either side; refusals compared).
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main
from tests.integration.test_tools_tts import StandIn, audio, context, needs_ffmpeg

from hermes.tools.media.tts import spoken_text

pytestmark = [pytest.mark.platforms("linux"), requires_main, needs_ffmpeg]

_MAIN = r'''
import json, sys
from tools.tts_tool import text_to_speech_tool
args = json.load(sys.stdin)
print(json.dumps(json.loads(text_to_speech_tool(text=args.get("text", ""), **{k: args.get(k) for k in (
    "output_path", "speed", "instructions", "voice_id", "find_voices")}))))
'''
_KEYS = {"OPENAI_API_KEY": "sk-test", "XAI_API_KEY": "xk", "MINIMAX_API_KEY": "mk", "MINIMAX_GROUP_ID": "g7",
         "GEMINI_API_KEY": "gk", "DEEPINFRA_API_KEY": "dk"}
_MATTERS = ("authorization", "xi-api-key", "x-goog-api-key", "content-type")


def _main(home: Path, config: str, env: dict[str, str], args: dict[str, Any]) -> dict[str, Any]:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(config + "security:\n  allow_lazy_installs: false\n")
    run_env = {**os.environ, **env, "BENCH_HOME": str(home), "BENCH_CWD": str(home),
               "HERMES_DISABLE_LAZY_INSTALLS": "1"}
    done = subprocess.run([str(launcher()), "python", "-c", _MAIN], input=json.dumps(args), capture_output=True,
                          text=True, env=run_env, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _ours(home: Path, config: str, env: dict[str, str], args: dict[str, Any]) -> dict[str, Any]:
    from hermes.tools.media.tts import text_to_speech

    ctx = context(home, config, env, platform=env.get("HERMES_SESSION_PLATFORM", "cli"))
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
    ]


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


def test_text_to_speech_as_main(tmp_path: Path) -> None:
    differences = []
    with StandIn() as vendor:
        _routes(vendor)
        for label, config, env, args in _cases(vendor.url):
            env = {**_KEYS, **env}
            sides = {}
            for side, runner in (("main", _main), ("ours", _ours)):
                home, out = tmp_path / side / label / "home", tmp_path / side / label / "out"
                call = {**args, "output_path": args.get("output_path", str(out / "speech.mp3"))}
                result = _normal(runner(home, config, env, call), out, home)
                sides[side] = (result, _requests(vendor))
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
