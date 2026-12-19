"""The google port's Gemini API key provider (`gemini`) against `main`'s google plugin (hermes-official-plugins@b108680
google 1.0.2, run by `main` through b.sh), both against the stand-in Google (tests/integration/google_standin.py).

- Without the plugin: the same words, stream and exit code for a turn on `provider: gemini`.
- With it: the same key (GOOGLE_API_KEY before GEMINI_API_KEY), API (Interactions for Gemini 3+, generateContent
  for 2.x), model and generation settings (the long-decode budget at xhigh) in the request.
- `hermes auth add gemini`: the same prompt and the same pool row; each build then uses the other's row.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from tests.differential.test_plugins_google_ai_ultra_vs_main import google as google
from tests.differential.test_plugins_google_ai_ultra_vs_main import mains_home, run
from tests.integration.google_standin import StandIn, call_reply, content_call_reply, text_reply

GOOGLE_KEY = "AIzaSyGOOGLEgoogleGOOGLEgoogleGOOGLE5678"
GEMINI_KEY = "AIzaSyGEMINIgeminiGEMINIgeminiGEMINI1234"


def home_for(root: Path, model: str, *, plugin: bool = True, extra: str = "", env: str = "") -> Path:
    home = mains_home(root)
    listed = "plugins:\n  enabled: [google]\n" if plugin else "plugins:\n  disabled: [google]\n"
    (home / "config.yaml").write_text(f"{listed}model:\n  provider: gemini\n  default: {model}\n{extra}")
    if env:
        (home / ".env").write_text(env)
    return home


def sent(google: StandIn) -> dict[str, Any]:
    """The plugin's part of the last request: where it went, the key, the model and the generation settings."""
    last = google.requests[-1]
    body = last["body"]
    generation = body.get("generation_config") or body.get("generationConfig") or {}
    return {"path": last["path"].split("?")[0], "key": last["headers"].get("x-goog-api-key"),
            "model": body.get("model", ""), "generation": generation}


def test_without_the_plugin_a_turn_says_gemini_left_core(tmp_path: Path, google: StandIn) -> None:
    done = {}
    for side in ("main", "ours"):
        home = home_for(tmp_path / side, "gemini-3.8-flash", plugin=False, env=f"GEMINI_API_KEY={GEMINI_KEY}\n")
        got = run(side, home, google, "-z", "Hello")
        done[side] = (got.returncode, got.stdout)
    assert done["ours"] == done["main"]
    assert "moved out of core into the 'google' plugin" in done["main"][1]
    assert google.requests == []


@pytest.mark.parametrize("model, extra", [
    ("gemini-3.8-flash", ""),
    ("gemini-2.5-flash", ""),
    ("gemini-3.8-flash", "providers:\n  gemini:\n    gemini_api: generate_content\n"),
    ("gemini-4-hydrogen", "agent:\n  reasoning_effort: xhigh\n"),
])
def test_a_turn_sends_what_main_sends(tmp_path: Path, google: StandIn, model: str, extra: str) -> None:
    google.api_keys = {GOOGLE_KEY, GEMINI_KEY}
    seen = {}
    for side in ("main", "ours"):
        home = home_for(tmp_path / side, model, extra=extra,
                        env=f"GEMINI_API_KEY={GEMINI_KEY}\nGOOGLE_API_KEY={GOOGLE_KEY}\n")
        done = run(side, home, google, "-z", "Hello")
        assert done.returncode == 0, (side, done.stdout + done.stderr)
        assert done.stdout.strip() == "Hello from Gemini.", side
        seen[side] = sent(google)
    assert seen["ours"] == seen["main"]
    assert seen["main"]["key"] == GOOGLE_KEY


def test_auth_add_gemini_stores_mains_row_and_each_build_uses_the_others(tmp_path: Path, google: StandIn) -> None:
    google.api_keys = {GOOGLE_KEY}
    rows = {}
    for side in ("main", "ours"):
        home = home_for(tmp_path / side, "gemini-3.8-flash")
        done = run(side, home, google, "auth", "add", "gemini", "--api-key", GOOGLE_KEY, "--label", "studio")
        assert done.returncode == 0, (side, done.stdout + done.stderr)
        stored = json.loads((home / "auth.json").read_text())["credential_pool"]["gemini"]
        rows[side] = [{k: r.get(k) for k in ("label", "auth_type", "source", "access_token", "priority")}
                      for r in stored]
    assert rows["ours"] == rows["main"]
    for side, other in (("main", "ours"), ("ours", "main")):
        home = tmp_path / other / "home"
        done = run(side, home, google, "-z", "Hello")
        assert done.returncode == 0 and done.stdout.strip() == "Hello from Gemini.", (side, done.stdout + done.stderr)
        assert google.requests[-1]["headers"]["x-goog-api-key"] == GOOGLE_KEY


@pytest.mark.parametrize("model, reply", [("gemini-3.8-flash", call_reply), ("gemini-2.5-flash", content_call_reply)])
def test_a_tool_call_round_trip_sends_what_main_sends(tmp_path: Path, google: StandIn, model: str,
                                                       reply: Any) -> None:
    """The model's signed call goes back on the next request as main's plugin sent it (Interactions for Gemini 3+,
    generateContent for 2.x): the thought signature on the call, the call's id and the tool's answer to it."""
    google.api_keys = {GEMINI_KEY}
    seen = {}
    for side in ("main", "ours"):
        home = home_for(tmp_path / side, model, env=f"GEMINI_API_KEY={GEMINI_KEY}\n")
        google.replies = [reply("terminal", {"command": "echo hi"}, signature="sig-key-call")]
        done = run(side, home, google, "-z", "Hello", "--yolo")
        assert done.returncode == 0, (side, done.stdout + done.stderr)
        body = google.requests[-1]["body"]
        seen[side] = {k: v for k, v in body.items() if k in ("input", "contents", "previous_interaction_id")}
    assert seen["ours"] == seen["main"]
    assert "sig-key-call" in json.dumps(seen["main"])


def test_a_side_task_on_gemini_sends_what_main_sends(tmp_path: Path, google: StandIn) -> None:
    """`auxiliary.vision.provider: gemini` with no model of its own describes an image attached to a text-only main
    model: the same request to Google as main's (main's plugin's default_aux_model, gemini-3.6-flash)."""
    from PIL import Image
    from tests.e2e import fake_provider

    google.api_keys = {GEMINI_KEY}
    red = tmp_path / "red.png"
    Image.new("RGB", (3, 2), (200, 0, 0)).save(red, format="PNG")
    seen = {}
    for side in ("main", "ours"):
        served = fake_provider.serve([{"text": "Seen."}], tmp_path / f"{side}.jsonl")
        try:
            home = home_for(tmp_path / side, "m", env=f"GEMINI_API_KEY={GEMINI_KEY}\nOPENAI_API_KEY=sk-x\n")
            (home / "config.yaml").write_text(
                "plugins:\n  enabled: [google]\n"
                f"model:\n  provider: custom\n  default: m\n  base_url: http://127.0.0.1:{served.server_address[1]}/v1\n"
                "auxiliary:\n  vision:\n    provider: gemini\n")
            before = len(google.requests)
            done = run(side, home, google, "chat", "-q", "and this?", "--image", str(red))
        finally:
            served.shutdown()
            served.server_close()
        assert done.returncode == 0, (side, done.stdout + done.stderr)
        seen[side] = [(r["path"].split("?")[0], r["headers"].get("x-goog-api-key"), r["body"].get("model"))
                      for r in google.requests[before:]]
    assert seen["ours"] == seen["main"]
    assert seen["main"] == [("/v1beta/interactions", GEMINI_KEY, "gemini-3.6-flash")]


def test_vision_analyze_on_gemini_sends_what_main_sends(tmp_path: Path, google: StandIn) -> None:
    """The vision_analyze tool with `auxiliary.vision.provider: gemini`: the tool's side model reaches Google
    through the plugin with the same request as main's."""
    from PIL import Image
    from tests.e2e import fake_provider

    google.api_keys = {GEMINI_KEY}
    red = tmp_path / "red.png"
    Image.new("RGB", (3, 2), (200, 0, 0)).save(red, format="PNG")
    seen = {}
    for side in ("main", "ours"):
        served = fake_provider.serve([
            {"tool_calls": [{"name": "vision_analyze", "arguments": {"image_url": str(red), "question": "Colour?"}}]},
            {"text": "Done."}], tmp_path / f"{side}.jsonl")
        try:
            home = home_for(tmp_path / side, "m", env=f"GEMINI_API_KEY={GEMINI_KEY}\nOPENAI_API_KEY=sk-x\n")
            (home / "config.yaml").write_text(
                "plugins:\n  enabled: [google]\n"
                f"model:\n  provider: custom\n  default: m\n  base_url: http://127.0.0.1:{served.server_address[1]}/v1\n"
                "auxiliary:\n  vision:\n    provider: gemini\n")
            before = len(google.requests)
            done = run(side, home, google, "-z", "Look at the picture.", "--yolo")
        finally:
            served.shutdown()
            served.server_close()
        assert done.returncode == 0, (side, done.stdout + done.stderr)
        seen[side] = [(r["path"].split("?")[0], r["headers"].get("x-goog-api-key"), r["body"].get("model"))
                      for r in google.requests[before:]]
    assert seen["ours"] == seen["main"]
    assert seen["main"] == [("/v1beta/interactions", GEMINI_KEY, "gemini-3.6-flash")]


def test_a_profile_description_on_gemini_sends_what_main_sends(tmp_path: Path, google: StandIn) -> None:
    """`hermes profile describe default --auto` on a profile whose model is gemini: the side task reaches Google
    through the plugin as main's did (it was refused here: the side task resolved against the shipped table)."""
    google.api_keys = {GEMINI_KEY}
    seen = {}
    for side in ("main", "ours"):
        home = home_for(tmp_path / side, "gemini-3.8-flash", env=f"GEMINI_API_KEY={GEMINI_KEY}\n")
        google.replies = [text_reply('{"description": "Routes general coding work."}')]
        before = len(google.requests)
        done = run(side, home, google, "profile", "describe", "default", "--auto")
        seen[side] = (done.returncode, done.stdout, [(r["path"].split("?")[0], r["headers"].get("x-goog-api-key"),
                                                      r["body"].get("model")) for r in google.requests[before:]])
    assert seen["ours"] == seen["main"]
    assert seen["main"][2] and seen["main"][2][0][2] == "gemini-3.8-flash"


def test_doctor_checks_a_side_task_on_gemini_as_main_does(tmp_path: Path, google: StandIn) -> None:
    """`hermes doctor`'s auxiliary routing row for `auxiliary.vision.provider: gemini` (served by the plugin)."""
    rows = {}
    for side in ("main", "ours"):
        home = home_for(tmp_path / side, "gemini-3.8-flash", extra="auxiliary:\n  vision:\n    provider: gemini\n",
                        env=f"GEMINI_API_KEY={GEMINI_KEY}\n")
        done = run(side, home, google, "doctor")
        rows[side] = [line.strip() for line in done.stdout.splitlines() if "auxiliary" in line]
    assert rows["ours"] == rows["main"]
    assert any("vision→gemini@generativelanguage.googleapis.com" in line for line in rows["main"]), rows["main"]


ERRORS = {
    "invalid key": (400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "API key not valid. Please "
                                    "pass a valid API key.", "details": [{
                                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                                        "reason": "API_KEY_INVALID"}]}}),
    "free tier spent": (429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "You exceeded your "
                                        "current quota. Quota exceeded for metric: generativelanguage.googleapis.com/"
                                        "generate_content_free_tier_requests, limit: 20"}}),
    "no such model": (404, {"error": {"code": 404, "status": "NOT_FOUND",
                                      "message": "models/gemini-2.5-flash is not found for API version v1beta."}}),
    "permission": (403, {"error": {"code": 403, "status": "PERMISSION_DENIED",
                                   "message": "Generative Language API has not been used in project 123 before."}}),
}


# A model Google does not serve: `main` retried the 404 three times and called it "temporarily unavailable"; here
# the first paragraph names the model and the fix (REASONS.md, "Gemini 404"). Google's words and the closing as main.
NO_SUCH_MODEL = "Model '{model}' isn't available on Gemini API key. Pick a different model with /model (or `hermes " \
                "model` in a terminal)."


@pytest.mark.parametrize("model", ["gemini-2.5-flash", "gemini-3.8-flash"])
@pytest.mark.parametrize("case", sorted(ERRORS))
def test_googles_refusals_reach_the_user_as_main_words_them(tmp_path: Path, google: StandIn, model: str,
                                                              case: str) -> None:
    """A refusal from Google on generateContent (2.x) or Interactions (3+): the same exit code and words as main's:
    the reason's own lead (a 400 that rejects the key is a key problem), then Google's whole one-liner with its fix
    after "Provider said:" (main's GeminiAPIError summary, not "HTTP <status>: " and a 300-character cut)."""
    google.api_keys = {GEMINI_KEY}
    seen = {}
    for side in ("main", "ours"):
        home = home_for(tmp_path / side, model, env=f"GEMINI_API_KEY={GEMINI_KEY}\n",
                        extra="fallback_providers: []\n")
        google.replies = [ERRORS[case]] * 8
        done = run(side, home, google, "-z", "Hello")
        seen[side] = (done.returncode, done.stdout.strip())
    if case == "no such model":
        code, text = seen["main"]
        lead, rest = text.split("\n\n", 1)
        assert lead.startswith("Gemini API key didn't answer after 3 attempts"), lead
        seen["main"] = (code, f"{NO_SUCH_MODEL.format(model=model)}\n\n{rest}")
    assert "Provider said: Gemini HTTP" in seen["main"][1]
    assert seen["ours"] == seen["main"]
