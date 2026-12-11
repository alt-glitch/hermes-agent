"""The Spotify plugin (`plugins/spotify`) under plugin API 1, end to end against a local Spotify stand-in.

The plugin is installed into a fresh home with the real `hermes plugins install`; `hermes spotify login`
runs as a real process and a test plays the browser (it opens the authorize URL the command prints; the
stand-in redirects to the loopback listener with a code); the tools are called by the scripted model
through the real `hermes -z`; `/spotify` is answered through the host's slash binding. Nothing of the
plugin or the host is mocked: the stand-in is a real HTTP server the plugin is pointed at by its
`api_base_url` / `accounts_base_url` settings (their variable fallbacks).
"""
from __future__ import annotations

import json
import os
import socket
import ssl
import stat
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.request import HTTPSHandler, build_opener

import pytest
from tests.e2e import fake_provider
from tests.integration.spotify_standin import DEVICES, TRACKS, SpotifyStandIn

HERMES = Path(sys.executable).with_name("hermes")
SOURCE = Path(__file__).resolve().parents[2] / "plugins" / "spotify"
CLIENT_ID = "cid-123"
TOOLS = ("spotify_playback", "spotify_devices", "spotify_queue", "spotify_search", "spotify_playlists",
         "spotify_albums", "spotify_library")


@pytest.fixture
def standin() -> Iterator[SpotifyStandIn]:
    server = SpotifyStandIn()
    yield server
    server.close()


@pytest.fixture
def home(tmp_path: Path, standin: SpotifyStandIn) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    installed = hermes(home, standin, "plugins", "install", str(SOURCE), "--enable")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    return home


def env_for(home: Path, standin: SpotifyStandIn, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("HERMES_", "SSH_", "SPOTIFY_")) and k not in ("DISPLAY", "WAYLAND_DISPLAY", "BROWSER")}
    env.update(HERMES_HOME=str(home), NO_COLOR="1", TZ="UTC", HERMES_SPOTIFY_API_BASE_URL=standin.api,
               HERMES_SPOTIFY_ACCOUNTS_BASE_URL=standin.url, **extra)
    return env


def hermes(home: Path, standin: SpotifyStandIn, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(HERMES), *args], env=env_for(home, standin, **extra), cwd=home.parent,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, check=False)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def auth_file(home: Path) -> Path:
    return home / "auth.json"


def stored(home: Path) -> dict[str, Any]:
    """The login as Hermes' credential store holds it (`providers.spotify`, where `main` keeps it too)."""
    if not auth_file(home).exists():
        return {}
    return json.loads(auth_file(home).read_text()).get("providers", {}).get("spotify", {})


def store(home: Path, state: dict[str, Any]) -> None:
    document = json.loads(auth_file(home).read_text()) if auth_file(home).exists() else {"version": 1}
    document.setdefault("providers", {})["spotify"] = state
    auth_file(home).write_text(json.dumps(document))


def old_tokens_file(home: Path) -> Path:
    return home / "plugin-data" / "spotify" / "tokens.json"


def login(home: Path, standin: SpotifyStandIn, *, scheme: str = "http", callback_state: str | None = None,
          typed_client_id: str | None = None) -> tuple[subprocess.CompletedProcess[str], bytes]:
    """`hermes spotify login`, with the test as the browser: open the printed authorize URL and follow the
    stand-in's redirect to the loopback listener. *callback_state* replaces the `state` the browser brings
    back (a forged callback). With *typed_client_id* no `--client-id` is given and the id is typed at the
    first-run prompt instead. Returns the finished command and the page the listener answered."""
    redirect = f"{scheme}://127.0.0.1:{free_port()}/spotify/callback"
    argv = [str(HERMES), "spotify", "login", "--no-browser", "--timeout", "30"]
    argv += [] if typed_client_id else ["--client-id", CLIENT_ID]
    proc = subprocess.Popen(argv, env=env_for(home, standin, HERMES_SPOTIFY_REDIRECT_URI=redirect),
                            cwd=home.parent, stdin=subprocess.PIPE if typed_client_id else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert proc.stdout is not None
        if typed_client_id and proc.stdin is not None:
            proc.stdin.write(typed_client_id + "\n")
            proc.stdin.close()
        printed = []
        for line in proc.stdout:
            printed.append(line)
            if line.startswith(f"{standin.url}/authorize?"):
                break
        else:
            errors = proc.stderr.read() if proc.stderr else ""
            raise AssertionError("no authorize URL printed: " + "".join(printed) + errors)
        authorize = line.strip()
        if callback_state is not None:
            authorize = authorize.replace("state=", f"state={callback_state}&ignored=", 1)
        cert = home / "plugin-data" / "spotify" / "loopback-tls" / "cert.pem"
        # The browser trusts nothing but the listener's own certificate, and checks it names 127.0.0.1.
        context = ssl.create_default_context(cafile=str(cert)) if scheme == "https" else None
        with build_opener(HTTPSHandler(context=context)).open(authorize, timeout=30) as reply:
            page = reply.read()
        out, err = proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    return subprocess.CompletedProcess(argv, proc.returncode, "".join(printed) + out, err), page


def logged_in(home: Path, standin: SpotifyStandIn) -> dict[str, Any]:
    done, _ = login(home, standin)
    assert done.returncode == 0, done.stdout + done.stderr
    return stored(home)


def test_installs_validates_and_passes_doctor(home: Path, standin: SpotifyStandIn) -> None:
    validated = hermes(home, standin, "plugins", "validate", str(SOURCE))
    assert validated.returncode == 0 and validated.stdout.endswith("Validation passed.\n"), validated.stdout
    doctor = hermes(home, standin, "plugins", "doctor", "spotify", "--ci")
    assert doctor.returncode == 0 and "OK:" in doctor.stdout, doctor.stdout + doctor.stderr
    assert "7 tools, 1 commands, 1 cli commands" in doctor.stdout
    shown = hermes(home, standin, "plugins", "show", "spotify").stdout
    assert "Status: enabled" in shown and "Tools: " + ", ".join(TOOLS) in shown


def test_the_schemas_the_model_sees_are_the_previous_ones() -> None:
    from hermes_plugin import load_manifest

    manifest = load_manifest(SOURCE)
    assert [(t.name, t.toolset) for t in manifest.tools] == [(name, "spotify") for name in TOOLS]
    playback = manifest.tools[0].parameters
    assert list(playback) == ["type", "properties", "required"]
    assert list(playback["properties"]) == [
        "action", "device_id", "market", "context_uri", "uris", "offset", "position_ms", "state", "volume_percent",
        "limit", "after", "before"]
    assert playback["properties"]["state"] == {
        "description": "For set_repeat use track/context/off. For set_shuffle use boolean-like true/false.",
        "oneOf": [{"type": "string"}, {"type": "boolean"}]}
    library = manifest.tools[6]
    assert library.description == ("List, save, or remove the user's saved Spotify tracks or albums. Use `kind` "
                                   "to select which.")
    assert library.parameters["required"] == ["kind", "action"]
    assert [s.env for s in manifest.settings if s.env] == [
        "HERMES_SPOTIFY_CLIENT_ID", "HERMES_SPOTIFY_REDIRECT_URI", "HERMES_SPOTIFY_API_BASE_URL",
        "HERMES_SPOTIFY_ACCOUNTS_BASE_URL"]


def test_login_status_logout(home: Path, standin: SpotifyStandIn) -> None:
    assert hermes(home, standin, "spotify", "status").stdout == "spotify: logged out\n"

    done, page = login(home, standin)
    assert done.returncode == 0, done.stdout + done.stderr
    assert b"You can close this tab" in page
    assert f"Client ID: {CLIENT_ID}\n" in done.stdout
    assert done.stdout.rstrip().endswith(f"Spotify login successful!\n  Auth state: {auth_file(home)}\n"
                                         "  Provider state saved under providers.spotify\n"
                                         "  Docs: https://hermes-agent.nousresearch.com/docs/user-guide/features/spotify")
    exchange = [r["body"] for r in standin.seen("POST", "/api/token")]
    assert [b["grant_type"] for b in exchange] == ["authorization_code"]  # and the PKCE verifier matched
    assert stat.S_IMODE(auth_file(home).stat().st_mode) == 0o600
    state = stored(home)
    assert state["client_id"] == CLIENT_ID and state["access_token"] in standin.access
    assert state["refresh_token"].startswith("rt-") and state["auth_type"] == "oauth_pkce"
    assert "ugc-image-upload" in state["scope"].split()
    assert not old_tokens_file(home).exists()

    status = hermes(home, standin, "spotify", "status").stdout.splitlines()
    assert status[:3] == ["spotify: logged in", "  auth_type: oauth_pkce", f"  client_id: {CLIENT_ID}"]
    assert status[3].startswith("  redirect_uri: http://127.0.0.1:") and f"  api_base_url: {standin.api}" in status

    assert hermes(home, standin, "spotify", "logout").stdout == "Logged out of Spotify.\n"
    assert stored(home) == {}
    assert hermes(home, standin, "spotify", "logout").stdout == "No auth state found for Spotify.\n"
    assert hermes(home, standin, "spotify", "status").stdout == "spotify: logged out\n"


def test_a_forged_callback_is_refused(home: Path, standin: SpotifyStandIn) -> None:
    done, _ = login(home, standin, callback_state="forged")
    assert done.returncode == 1 and done.stderr == "Spotify authorization failed: state mismatch.\n"
    assert stored(home) == {} and not standin.seen("POST", "/api/token")


def test_login_without_a_client_id_and_no_terminal_is_cancelled(home: Path, standin: SpotifyStandIn) -> None:
    done = hermes(home, standin, "spotify", "login", "--no-browser")
    assert done.returncode == 1 and done.stderr == "Spotify setup cancelled.\n"
    assert "Spotify first-time setup" in done.stdout


def test_the_first_run_wizard_keeps_the_typed_client_id_as_a_setting(home: Path, standin: SpotifyStandIn) -> None:
    done, _ = login(home, standin, typed_client_id="cid-typed")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Spotify first-time setup" in done.stdout and "Client ID: cid-typed\n" in done.stdout
    assert "Saved the Client ID to the plugin's settings" in done.stdout
    assert "client_id: cid-typed" in (home / "config.yaml").read_text()
    assert stored(home)["client_id"] == "cid-typed"
    assert 'client_id (string) = "cid-typed"' in hermes(home, standin, "plugins", "config", "spotify").stdout


def test_an_https_redirect_is_served_with_a_self_signed_certificate(home: Path, standin: SpotifyStandIn) -> None:
    done, page = login(home, standin, scheme="https")
    assert done.returncode == 0, done.stdout + done.stderr
    assert b"You can close this tab" in page
    tls = home / "plugin-data" / "spotify" / "loopback-tls"
    assert stat.S_IMODE((tls / "key.pem").stat().st_mode) == 0o600
    assert stored(home)["redirect_uri"].startswith("https://127.0.0.1:")


def oneshot(home: Path, standin: SpotifyStandIn, log: Path,
            steps: list[dict]) -> tuple[subprocess.CompletedProcess[str], list]:
    server = fake_provider.serve(steps, log)
    try:
        port = server.server_address[1]
        config = home / "config.yaml"
        before = config.read_text() if config.exists() else ""
        config.write_text(before + f"model:\n  provider: custom\n  default: fake-model\n"
                                   f"  base_url: http://127.0.0.1:{port}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        proc = hermes(home, standin, "-z", "What is playing?")
    finally:
        server.shutdown()
        server.server_close()
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line] if log.exists() else []
    return proc, bodies


def catalog(body: dict) -> str:
    return next((t["function"]["description"] for t in body["tools"] if t["function"]["name"] == "tool_search"), "")


def test_the_model_calls_the_tools_and_an_expired_token_is_refreshed(home: Path, standin: SpotifyStandIn,
                                                                     tmp_path: Path) -> None:
    first = logged_in(home, standin)
    # main's toolset table has `spotify` off by default: the user turns it on, as with main's plugin
    # (`hermes tools enable spotify`, whose command is not wired in this build: its function is).
    import dataclasses

    from hermes.core.config.store import ConfigStore
    from hermes.core.home import Home
    from hermes.plugins import Plugins
    from hermes.plugins.bindings.tools import plugin_toolsets
    from hermes.tools import toolsets

    table = toolsets.Table.load()
    table = dataclasses.replace(table, plugins=(*table.plugins, *plugin_toolsets(Plugins.open(Home.at(home), {}))))
    said = toolsets.change(ConfigStore(home), table, "cli", ["spotify"], enable=True)
    assert "Unknown" not in said and "spotify" in (home / "config.yaml").read_text().split("platform_toolsets")[-1]
    standin.revoke(first["access_token"])  # Spotify now answers 401 to it: one refresh, then the retry
    steps = [
        {"tool_calls": [{"name": "spotify_devices", "arguments": {"action": "list"}},
                        {"name": "spotify_playback", "arguments": {"action": "get_currently_playing"}}]},
        {"tool_calls": [{"name": "spotify_search", "arguments": {"query": "hey", "types": ["track"]}},
                        {"name": "spotify_queue", "arguments": {"action": "add", "uri": "spotify:track:hj02"}}]},
        {"tool_calls": [{"name": "spotify_playback", "arguments": {"action": "set_repeat", "state": "loop"}},
                        {"name": "spotify_queue", "arguments": {"action": "add", "uri": "spotify:album:white"}}]},
        {"text": "Blackbird is playing."},
    ]
    proc, bodies = oneshot(home, standin, tmp_path / "requests.jsonl", steps)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "Blackbird is playing.\n"
    assert all(name in catalog(bodies[0]) for name in TOOLS)

    answers = [m["content"] for m in bodies[-1]["messages"] if m["role"] == "tool"]
    assert [json.loads(a) for a in answers] == [
        {"devices": DEVICES},
        {"item": TRACKS["bb01"], "progress_ms": 42000, "is_playing": True, "device": DEVICES[0]},
        {"tracks": {"items": [TRACKS["hj02"]], "total": 1}},
        {"success": True, "action": "add", "uri": "spotify:track:hj02",
         "result": {"success": True, "status_code": 204, "empty": True}},
        {"error": "state must be one of: track, context, off"},
        {"error": "Spotify can only queue a track or an episode, got album."},
    ]

    refreshes = [r["body"] for r in standin.seen("POST", "/api/token") if r["body"]["grant_type"] == "refresh_token"]
    assert refreshes == [{"grant_type": "refresh_token", "refresh_token": first["refresh_token"],
                          "client_id": CLIENT_ID}]
    devices = standin.seen("GET", "/v1/me/player/devices")
    assert devices[0]["bearer"] == first["access_token"] and devices[1]["bearer"] != first["access_token"]
    after = stored(home)
    assert after["access_token"] == devices[1]["bearer"] and after["refresh_token"] == first["refresh_token"]
    assert stat.S_IMODE(auth_file(home).stat().st_mode) == 0o600


def test_without_a_login_the_tools_are_not_offered(home: Path, standin: SpotifyStandIn, tmp_path: Path) -> None:
    proc, bodies = oneshot(home, standin, tmp_path / "requests.jsonl", [{"text": "Hi."}])
    assert proc.returncode == 0, proc.stderr
    assert not any(name in catalog(bodies[0]) for name in TOOLS)


def slash(home: Path, standin: SpotifyStandIn, args: str) -> str | None:
    from hermes.core.home import Home
    from hermes.plugins.bindings.slash import run
    from hermes.plugins.runtime.host import Plugins

    plugins = Plugins.open(Home.at(home), env_for(home, standin))
    try:
        return run(plugins, "spotify", args)
    finally:
        plugins.close()


def test_the_slash_command(home: Path, standin: SpotifyStandIn) -> None:
    assert slash(home, standin, "np") == "Spotify not configured — run `hermes spotify login`"
    first = logged_in(home, standin)
    assert slash(home, standin, "") == "Usage: /spotify play [query] | pause | skip | np | queue <track>"

    # An access token about to expire is refreshed before the call, without a 401 first.
    store(home, {**stored(home), "expires_at": "2020-01-01T00:00:00+00:00"})
    assert slash(home, standin, "np") == "▶ Blackbird — The Beatles · 0:42 / 2:18 · Kitchen Sonos"
    refreshed = stored(home)
    assert refreshed["access_token"] != first["access_token"]
    assert standin.seen("GET", "/v1/me/player/currently-playing")[-1]["bearer"] == refreshed["access_token"]
    assert stat.S_IMODE(auth_file(home).stat().st_mode) == 0o600

    assert slash(home, standin, "queue hey jude") == "Queued: Hey Jude — The Beatles"
    assert slash(home, standin, "skip") == "Skipped · next: Hey Jude — The Beatles"

    # The default device is a setting now (it was `spotify.default_device_name` in config.yaml).
    configured = hermes(home, standin, "config", "set", "plugins.entries.spotify.settings.default_device_name", "Phone")
    assert configured.returncode == 0, configured.stderr
    assert slash(home, standin, "pause") == "Paused"
    assert standin.seen("PUT", "/v1/me/player/pause")[-1]["query"] == {"device_id": "dev-phone"}


def test_a_login_made_under_the_previous_hermes_carries_over(home: Path, standin: SpotifyStandIn) -> None:
    """`main`'s plugin kept the login in `auth.json` `providers.spotify`; this port reads and refreshes the same
    entry (the previous Hermes then sees the refresh), and leaves the rest of the store as it was."""
    first = logged_in(home, standin)
    document = json.loads(auth_file(home).read_text())
    document["active_provider"] = "nous"
    document["providers"]["nous"] = {"access_token": "kept-as-is"}
    document["providers"]["spotify"] = {**first, "expires_at": "2020-01-01T00:00:00+00:00"}
    auth_file(home).write_text(json.dumps(document))

    assert slash(home, standin, "np") == "▶ Blackbird — The Beatles · 0:42 / 2:18 · Kitchen Sonos"

    after = json.loads(auth_file(home).read_text())
    assert after["providers"]["spotify"]["access_token"] != first["access_token"]
    assert after["providers"]["nous"] == {"access_token": "kept-as-is"} and after["active_provider"] == "nous"


def test_a_login_the_previous_port_kept_in_its_data_folder_moves_into_the_store(home: Path,
                                                                                 standin: SpotifyStandIn) -> None:
    first = logged_in(home, standin)
    auth_file(home).unlink()
    old_tokens_file(home).write_text(json.dumps(first))

    assert slash(home, standin, "np") == "▶ Blackbird — The Beatles · 0:42 / 2:18 · Kitchen Sonos"

    assert stored(home)["refresh_token"] == first["refresh_token"]
    assert not old_tokens_file(home).exists()
