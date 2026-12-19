"""The Gemini API key provider (`gemini`) of the google port, through the real `hermes` process and a stand-in for
Google (tests/integration/google_standin.py: an HTTPS proxy answering Google's hosts with its own CA).

main's google plugin registered `gemini` (hermes-official-plugins@b108680 google/api_key.py, client.py): the key
from GOOGLE_API_KEY before GEMINI_API_KEY (or a `hermes auth add gemini` row), Interactions for Gemini 3+ and the
`-latest` aliases on AI Studio's host (`providers.gemini.gemini_api` decides), generateContent otherwise and for side
tasks, a larger output budget at xhigh and above on Gemini 4 (long decode), and a free-tier key refused by setup.
Without the plugin, `gemini` is a provider that left core (main's words).
"""

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.google_standin import StandIn, call_reply

HERMES = Path(sys.executable).with_name("hermes")
GOOGLE_KEY = "AIzaSyGOOGLEgoogleGOOGLEgoogleGOOGLE5678"
GEMINI_KEY = "AIzaSyGEMINIgeminiGEMINIgeminiGEMINI1234"


@pytest.fixture
def google() -> Iterator[StandIn]:
    standin = StandIn()
    try:
        yield standin
    finally:
        standin.close()


def run(home: Path, google: StandIn, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("HERMES_", "GOOGLE_", "GEMINI_")) and k.lower() not in ("https_proxy", "http_proxy")}
    env.update(google.env(), HOME=str(home.parent), HERMES_HOME=str(home), NO_COLOR="1", COLUMNS="160",
               HERMES_DISABLE_LAZY_INSTALLS="1")
    return subprocess.run([str(HERMES), *args], env=env, input=stdin, capture_output=True, text=True, timeout=180,
                          check=False, cwd=home.parent)


def home_with(tmp_path: Path, model: str = "gemini-3.8-flash", *, env: str = "", extra: str = "",
              plugin: bool = True) -> Path:
    home = tmp_path / "home"
    home.mkdir(parents=True)
    listed = "plugins:\n  enabled: [google]\n" if plugin else ""
    (home / "config.yaml").write_text(f"{listed}model:\n  provider: gemini\n  default: {model}\n{extra}")
    if env:
        (home / ".env").write_text(env)
    return home


def turn(home: Path, google: StandIn, *args: str) -> subprocess.CompletedProcess[str]:
    done = run(home, google, "-z", "Hello", *args)
    assert done.returncode == 0, done.stdout + done.stderr
    return done


def test_google_api_key_wins_and_gemini_3_goes_to_interactions(tmp_path: Path, google: StandIn) -> None:
    google.api_keys = {GOOGLE_KEY}
    home = home_with(tmp_path, env=f"GEMINI_API_KEY={GEMINI_KEY}\nGOOGLE_API_KEY={GOOGLE_KEY}\n")
    assert turn(home, google).stdout.strip() == "Hello from Gemini."
    sent = google.requests[-1]
    assert sent["path"] == "/v1beta/interactions" and sent["headers"]["x-goog-api-key"] == GOOGLE_KEY
    assert sent["body"]["model"] == "gemini-3.8-flash"


def test_older_models_and_the_setting_go_to_generate_content(tmp_path: Path, google: StandIn) -> None:
    google.api_keys = {GEMINI_KEY}
    home = home_with(tmp_path, "gemini-2.5-flash", env=f"GEMINI_API_KEY={GEMINI_KEY}\n")
    assert turn(home, google).stdout.strip() == "Hello from Gemini."
    assert google.requests[-1]["path"] == "/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse"
    forced = home_with(tmp_path / "forced", extra="providers:\n  gemini:\n    gemini_api: generate_content\n",
                       env=f"GEMINI_API_KEY={GEMINI_KEY}\n")
    turn(forced, google)
    assert google.requests[-1]["path"] == "/v1beta/models/gemini-3.8-flash:streamGenerateContent?alt=sse"


def test_xhigh_on_gemini_4_asks_for_the_long_decode_budget(tmp_path: Path, google: StandIn) -> None:
    google.api_keys = {GEMINI_KEY}
    home = home_with(tmp_path, "gemini-4-hydrogen", env=f"GEMINI_API_KEY={GEMINI_KEY}\n",
                     extra="agent:\n  reasoning_effort: xhigh\n")
    turn(home, google)
    body = google.requests[-1]["body"]
    assert body["generation_config"]["max_output_tokens"] == 262_144
    assert body["generation_config"]["thinking_level"] == "xhigh"


def test_auth_add_gemini_takes_a_key_and_the_turn_uses_it(tmp_path: Path, google: StandIn) -> None:
    google.api_keys = {GOOGLE_KEY}
    home = home_with(tmp_path)
    added = run(home, google, "auth", "add", "google", stdin=GOOGLE_KEY + "\n")
    assert added.returncode == 0, added.stdout + added.stderr
    assert "Paste your API key:" in added.stdout + added.stderr
    rows = json.loads((home / "auth.json").read_text())["credential_pool"]["gemini"]
    assert [(r["auth_type"], r["access_token"]) for r in rows] == [("api_key", GOOGLE_KEY)]
    assert turn(home, google).stdout.strip() == "Hello from Gemini."


def test_a_tool_call_comes_back_with_its_signature(tmp_path: Path, google: StandIn) -> None:
    google.api_keys = {GEMINI_KEY}
    home = home_with(tmp_path, env=f"GEMINI_API_KEY={GEMINI_KEY}\n")
    google.replies = [call_reply("terminal", {"command": "echo hi"}, signature="sig-key-call")]
    turn(home, google, "--yolo")
    again = google.requests[-1]["body"]
    assert "sig-key-call" in json.dumps(again)


def test_without_the_plugin_gemini_says_it_left_core(tmp_path: Path, google: StandIn) -> None:
    home = home_with(tmp_path, env=f"GEMINI_API_KEY={GEMINI_KEY}\n", plugin=False)
    done = run(home, google, "-z", "Hello")
    said = done.stdout + done.stderr
    assert "Google (Gemini & Google AI Ultra) moved out of core into the 'google' plugin" in said
    assert google.requests == []


@pytest.mark.parametrize("spelling", ["gemini", "google"])
def test_gemini_serves_a_fallback(tmp_path: Path, google: StandIn, spelling: str) -> None:
    """`fallback_providers: [gemini]` (or main's alias `google`) resolves through the plugin as it did through
    main's: the fallback gets the turn when the main provider fails."""
    from tests.e2e import fake_provider

    google.api_keys = {GEMINI_KEY}
    broken = fake_provider.serve([{"status": 500, "body": {"error": "down"}}] * 6, tmp_path / "broken.jsonl")
    try:
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.yaml").write_text(
            "plugins:\n  enabled: [google]\n"
            f"model:\n  provider: custom\n  default: m\n  base_url: http://127.0.0.1:{broken.server_address[1]}/v1\n"
            f"fallback_providers:\n- provider: {spelling}\n  model: gemini-3.8-flash\n")
        (home / ".env").write_text(f"GEMINI_API_KEY={GEMINI_KEY}\nOPENAI_API_KEY=sk-x\n")
        done = run(home, google, "-z", "Hello")
    finally:
        broken.shutdown()
        broken.server_close()
    assert "Hello from Gemini." in done.stdout, done.stdout + done.stderr
    paths = [r["path"].split("?")[0] for r in google.requests]
    assert "/v1beta/interactions" in paths


def test_hermes_model_on_a_new_home_offers_gemini(tmp_path: Path, google: StandIn) -> None:
    """A new home's first `hermes model` runs the default-plugin pass first (main's installer had put google in every
    home before its wizard ran), so the provider menu offers the port's Gemini; picking it asks for the key."""
    from tests.e2e.repl_pty import Terminal

    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "GOOGLE_", "GEMINI_"))}
    env.update(google.env(), HOME=str(tmp_path), HERMES_HOME=str(home), NO_COLOR="1", TERM="xterm-256color")
    with Terminal.spawn([str(HERMES), "model"], env=env, cwd=tmp_path, columns=120, lines=60) as term:
        term.wait_text("Select provider", timeout=60)
        term.wait_text("Gemini API key", timeout=10)
        term.press("esc")
        term.wait_exit(30)
    assert "google" in (home / "config.yaml").read_text()


def test_an_openai_compatible_gemini_base_is_refused_plainly(tmp_path: Path, google: StandIn) -> None:
    """main handed `GEMINI_BASE_URL=.../openai` to its OpenAI client; the port speaks the native API only and says
    so in one plain message naming the fix (REASONS: Gemini on an OpenAI-compatible base). Nothing is sent."""
    google.api_keys = {GEMINI_KEY}
    home = home_with(tmp_path, env=f"GEMINI_API_KEY={GEMINI_KEY}\n"
                                   "GEMINI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai\n")
    done = run(home, google, "-z", "Hello")
    said = done.stdout + done.stderr
    assert "is not Gemini's native API" in said and "custom endpoint" in said, said
    assert "Traceback" not in said
    assert google.requests == []
