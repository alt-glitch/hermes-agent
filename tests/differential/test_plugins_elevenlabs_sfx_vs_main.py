"""ElevenLabs sound effects across the upgrade, against `main`: a profile with the official plugin installed
(`<profile>/plugins/elevenlabs-sound-effects`, the previous plugin API, as `main` installs it) and enabled
runs one `hermes -z` turn through `main` and through this tree, where the shipped port stands in for that
folder. The model calls `elevenlabs_sound_effect` once per case; a loopback stand-in plays ElevenLabs.

Both sides must offer the same tool (schema byte for byte) only while the key is set, send ElevenLabs the
same requests, refuse the same bad calls before any request, answer each call with the same JSON (paths,
ids and times aside), write the same audio files and append the same `sounds.jsonl` records.

The previous-API folder is the official plugin's code (`HERMES_OFFICIAL_PLUGINS`, a checkout of
NousResearch/hermes-official-plugins); the test is skipped without it.
"""

import json
import os
import re
import shutil
from pathlib import Path

import pytest
from tests.differential import mains_gateway, oneshot
from tests.integration.elevenlabs_standin import ElevenLabsStandIn, mp3, opus, wav

OFFICIAL = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins"))
PLUGIN = "elevenlabs-sound-effects"
TOOL = "elevenlabs_sound_effect"
pytestmark = [pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine"),
              pytest.mark.skipif(not (OFFICIAL / PLUGIN / "plugin.yaml").is_file(),
                                 reason="no checkout of hermes-official-plugins (HERMES_OFFICIAL_PLUGINS)")]

KEY = "sk_standin_0123456789abcdef"
MAIN_DATA = "agent-plugin-elevenlabs-sound-effects-3de37d3f"
_ID = re.compile(r"[0-9a-f]{12}")
_STAMP = re.compile(r"_\d{8}_\d{6}_")


def _settings_block(url: str, output_format: str | None) -> str:
    lines = ["plugins:", f"  enabled: [{PLUGIN}]", "  entries:", f"    {PLUGIN}:", "      settings:",
             f"        api_base_url: {url}"]
    if output_format:
        lines.append(f"        output_format: {output_format}")
    return "\n".join(lines) + "\n"


def _calls(*arguments: dict) -> list[dict]:
    """First the schema, as the model loads it (`tool_describe`), then one call per case."""
    describe = {"tool_calls": [{"name": "tool_describe", "arguments": {"names": [TOOL]}}]}
    return [describe, *({"tool_calls": [{"name": TOOL, "arguments": a}]} for a in arguments), {"text": "Done."}]


def _normalize(text: str, home: Path, url: str = "$ELEVENLABS") -> str:
    text = text.replace(url, "$ELEVENLABS").replace(str(home.resolve()), "$HERMES_HOME")
    text = text.replace(str(home), "$HERMES_HOME")
    return _ID.sub("<id>", _STAMP.sub("_<stamp>_", text))


def _run(tmp_path: Path, side: str, steps: list[dict], replies: list[tuple], audio: bytes,
         output_format: str | None, monkeypatch: pytest.MonkeyPatch, *, key: str | None = KEY,
         base_url: str | None = None) -> dict:
    standin = ElevenLabsStandIn(audio)
    for reply in replies:
        standin.reply(*reply)
    if key is None:
        monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    else:
        monkeypatch.setenv("ELEVENLABS_API_KEY", key)

    def prepare(work: Path) -> None:
        shutil.copytree(OFFICIAL / PLUGIN, work.parent / "home" / "plugins" / PLUGIN,
                        ignore=shutil.ignore_patterns("tests", "__pycache__", ".pytest_cache", "node_modules"))

    try:
        code, _out, requests = oneshot.invoke(side, tmp_path, "Make me some sounds.", steps,
                                              _settings_block(base_url or standin.url, output_format), prepare)
    finally:
        standin.close()
        if side == "main":
            mains_gateway.stop(tmp_path / side / "home")
    assert code == 0, side
    home = tmp_path / side / "home"
    # The plugin's tool is loaded on demand on both sides: the model finds it in tool_search's catalog.
    offered = next(r["tools"] for r in requests if r.get("tools"))
    catalog = next(t["function"]["description"] for t in offered if t["function"]["name"] == "tool_search")
    # The tool's own JSON; a note the agent loop appends after repeated failures is the agent's, not the plugin's.
    results = [json.JSONDecoder().raw_decode(_normalize(m["content"], home, standin.url))[0]
               for m in requests[-1]["messages"] if m["role"] == "tool"]
    audio_dir = home / "cache" / "generated" / "audio"
    made = sorted(audio_dir.iterdir()) if audio_dir.is_dir() else []
    files = {_normalize(p.name, home): p.read_bytes() for p in made}
    # `main` keeps a plugin's data in `plugin-data/agent-plugin-<slug>-<sha256(id)[:8]>/`, plugin API 1 in
    # `plugin-data/<id>/` (requested of the host under "From ports (elevenlabs-sound-effects)"); the records match.
    log = home / "plugin-data" / (MAIN_DATA if side == "main" else PLUGIN) / "sounds.jsonl"
    rows = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    for row in rows:
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", row.pop("created_at")), row
        assert row.pop("session_id"), row  # each side's own session id
        row["id"] = "<id>"
        row["file_name"] = _normalize(row["file_name"], home)
    mode = log.stat().st_mode & 0o777 if log.exists() else None
    return {"catalog": catalog, "results": results, "requests": standin.requests, "files": files, "rows": rows,
            "mode": mode}


def _both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: list[dict], replies: list[tuple] = (),
          audio: bytes = b"", output_format: str | None = None, **kw) -> tuple[dict, dict]:
    main = _run(tmp_path, "main", steps, list(replies), audio, output_format, monkeypatch, **kw)
    ours = _run(tmp_path, "ours", steps, list(replies), audio, output_format, monkeypatch, **kw)
    return main, ours


SCHEMA_REFUSED = {2, 3, 4, 5, 6}


def test_mp3_calls_and_refusals_match_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    steps = _calls(
        {"prompt": "heavy wooden door creaking open in a stone hall", "duration_seconds": 2.0},
        {"prompt": "a beep that lasts 2 seconds"},
        {"prompt": "x" * 451},
        {"prompt": "rain", "duration_seconds": "abc"},
        {"prompt": "rain", "duration_seconds": 31},
        {"prompt": "rain", "loop": "maybe"},
        {"prompt": "rain", "model": "eleven_text_to_sound_v9"},
        {"prompt": "  "},
        {"prompt": "90s hip-hop drum loop, 90 BPM", "loop": True, "prompt_influence": 0.7,
         "model": "eleven_text_to_sound_v3"},
        {"prompt": "glass shattering"},
        {"prompt": "coin pickup blip"},
        {"prompt": "laser zap"},
        {"prompt": "thunder crack"},
        {"prompt": "cat purring"},
        {"prompt": "door slam"},
        {"prompt": "footsteps on gravel"},
        {"prompt": "bubbling cauldron"},
    )
    replies = [
        (200, mp3(98), {"content-type": "audio/mpeg"}),
        (200, mp3(40, delay=0, padding=0), {"content-type": "audio/mpeg", "character-cost": "100"}),
        (401, {"detail": {"status": "invalid_api_key", "message": "Invalid API key"}}),
        (401, {"detail": {"status": "missing_permissions", "message": "The API key you used is missing the "
                          "permission sound_generation to execute this operation."}}),
        (401, {"detail": {"status": "quota_exceeded", "message": "This request exceeds your quota."}}),
        (429, b"Too many concurrent requests", {"content-type": "text/plain"}),
        (422, {"detail": [{"loc": ["body", "duration_seconds"], "msg": "ensure this value is less than 30"}]}),
        (200, b"<html>maintenance</html>", {"content-type": "text/html; charset=utf-8"}),
        (200, b"", {"content-type": "audio/mpeg"}),
        (200, b"ID3", {"content-type": "audio/mpeg", "content-length": str(60 * 1024 * 1024)}),
    ]
    main, ours = _both(tmp_path, monkeypatch, steps, replies)
    assert TOOL in main["catalog"] and ours["catalog"] == main["catalog"]
    assert len(main["results"]) == 18
    assert json.dumps(ours["results"][0]) == json.dumps(main["results"][0])  # the schema, key order included
    assert '"maxLength": 450' in json.dumps(main["results"][0])
    main["results"], ours["results"] = main["results"][1:], ours["results"][1:]
    # Calls 2-6 break the schema. Each build's argument check refuses them before the plugin runs, in its own
    # words (the tool dispatcher's, not this plugin's); no request leaves either side (compared below).
    for index, (theirs, mine) in enumerate(zip(main["results"], ours["results"], strict=True)):
        if index in SCHEMA_REFUSED:
            assert "The tool was NOT invoked" in theirs["error"] and "error" in mine, index
        else:
            assert mine == theirs, index
    assert main["results"][0]["success"] and "length_note" in main["results"][0]
    assert all("error" in r for r in main["results"][1:8]), main["results"][1:8]
    assert ours["requests"] == main["requests"]
    assert [r["body"]["model_id"] for r in main["requests"][:2]] == ["eleven_text_to_sound_v2",
                                                                     "eleven_text_to_sound_v3"]
    assert ours["files"] == main["files"] and len(main["files"]) == 2
    assert ours["rows"] == main["rows"] and len(main["rows"]) == 2
    assert ours["mode"] == main["mode"] == 0o600


@pytest.mark.parametrize(("output_format", "audio"),
                         [("wav_48000", wav(1.5)), ("opus_48000_128", opus(48000, offset=312))])
def test_wav_and_opus_sounds_match_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, output_format: str,
                                        audio: bytes) -> None:
    steps = _calls({"prompt": "rain on a tin roof", "duration_seconds": 1.5, "loop": True})
    reply = (200, audio, {"content-type": "audio/x", "character-cost": "45"})
    main, ours = _both(tmp_path, monkeypatch, steps, [reply],
                       output_format=output_format)
    assert main["results"][1]["success"], main["results"]
    assert ours["results"] == main["results"]
    assert ours["requests"] == main["requests"] and main["requests"][0]["query"] == {"output_format": [output_format]}
    assert ours["files"] == main["files"] and ours["rows"] == main["rows"]


def test_without_a_key_neither_side_offers_the_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, ours = _both(tmp_path, monkeypatch, [{"text": "No sounds today."}], key=None)
    assert TOOL not in main["catalog"] and ours["catalog"] == main["catalog"]


def test_a_cleartext_endpoint_is_refused_before_the_key_leaves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    steps = _calls({"prompt": "rain"})
    main, ours = _both(tmp_path, monkeypatch, steps, base_url="http://sfx.example.com")
    assert ours["results"] == main["results"]
    assert "http is allowed only for localhost" in main["results"][1]["error"]
