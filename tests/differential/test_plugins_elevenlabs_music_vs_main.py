"""ElevenLabs Music across the upgrade, against `main`: a profile with the official plugin installed
(`<profile>/plugins/elevenlabs-music`, the previous plugin API, as `main` installs it) and enabled runs one
`hermes -z` turn through `main` and through this tree, where the shipped port stands in for that folder. The
model calls the music tools; a loopback stand-in plays ElevenLabs.

Both sides must offer the same eight tools (schemas byte for byte) only while the key is set, send ElevenLabs the
same requests (multipart forms compared by fields and file digests), refuse the same bad calls and settings before
any request, answer each call with the same JSON (paths, ids, times aside), write the same audio files and append the
same `tracks.jsonl` records.

Each profile starts with the library and job records the previous plugin left (a stored song, a running, a finished
and a failed job) in `main`'s data folder `plugin-data/agent-plugin-elevenlabs-music-cb9c7304/`: the port opens it in
place, so stems by `track_id`, edit parents, the "already stored" refusal and the job tool read the same records.

The previous-API folder is the official plugin's code (`HERMES_OFFICIAL_PLUGINS`, a checkout of
NousResearch/hermes-official-plugins); the test is skipped without it.
"""

import json
import os
import re
import shutil
import time
from pathlib import Path

import pytest
from tests.differential import mains_gateway, oneshot
from tests.integration.elevenlabs_standin import ElevenLabsStandIn, archive, mp3, opus, song

OFFICIAL = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins"))
PLUGIN = "elevenlabs-music"
TOOLS = ["elevenlabs_music_compose", "elevenlabs_music_compose_plan", "elevenlabs_music_draft_plan",
         "elevenlabs_music_upload", "elevenlabs_music_stems", "elevenlabs_music_from_video",
         "elevenlabs_music_finetunes", "elevenlabs_music_job"]
pytestmark = [pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine"),
              pytest.mark.skipif(not (OFFICIAL / PLUGIN / "plugin.yaml").is_file(),
                                 reason="no checkout of hermes-official-plugins (HERMES_OFFICIAL_PLUGINS)")]

KEY = "sk_standin_0123456789abcdef"
MAIN_DATA = "agent-plugin-elevenlabs-music-cb9c7304"
STORED, PLAIN = "a1b2c3d4e5f6", "0a0b0c0d0e0f"
RUNNING, DONE, FAILED, LOST = "111111111111", "222222222222", "333333333333", "444444444444"
_ID = re.compile(r"(?<![0-9a-f])[0-9a-f]{12}(?![0-9a-f])")
_STAMP = re.compile(r"_\d{8}_\d{6}_")


def _seed(home: Path) -> None:
    """What the previous plugin left in the profile: two songs (one stored at ElevenLabs) and four job records."""
    audio = home / "cache" / "generated" / "audio"
    audio.mkdir(parents=True)
    data = home / "plugin-data" / MAIN_DATA
    (data / "jobs").mkdir(parents=True)
    rows = []
    for track, title, song_id, stored in ((STORED, "Night Drive", "song_stored_42", True),
                                         (PLAIN, "Morning", None, False)):
        name = f"music_{title.lower().replace(' ', '-')}_20261201_101010_{track}.mp3"
        (audio / name).write_bytes(mp3(30))
        rows.append({"id": track, "created_at": "2026-12-01T10:10:10+00:00", "kind": "song",
                     "tool": "elevenlabs_music_compose", "title": title, "prompt": f"{title} synthwave",
                     "model": "music_v2_5", "length_seconds": 0.8, "output_format": "mp3_44100_128",
                     "file_name": name, "bytes": len(mp3(30)), "song_id": song_id, "stored_for_editing": stored})
    (data / "tracks.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    now = time.time()
    jobs = {RUNNING: {"status": "running", "started": now - 30, "process": "elsewhere"},
            DONE: {"status": "done", "started": now - 300,
                   "result": {"success": True, "track_id": STORED, "title": "Night Drive"}},
            FAILED: {"status": "failed", "started": now - 300, "error": "ElevenLabs returned HTTP 500: boom"},
            LOST: {"status": "running", "started": now - 5000, "process": "gone"}}
    for job_id, extra in jobs.items():
        record = {"id": job_id, "kind": "song", "label": f"label {job_id[:3]}",
                  "created_at": "2026-12-13T00:00:00+00:00",
                  "est_seconds": 60, "session_id": None, "result": None, "error": None, **extra}
        (data / "jobs" / f"{job_id}.json").write_text(json.dumps(record))


def _settings_block(url: str, settings: dict[str, object]) -> str:
    lines = ["plugins:", f"  enabled: [{PLUGIN}]", "  entries:", f"    {PLUGIN}:", "      settings:"]
    lines += [f"        {key}: {json.dumps(value)}" for key, value in {"api_base_url": url, **settings}.items()]
    return "\n".join(lines) + "\n"


def _calls(*calls: tuple[str, dict]) -> list[dict]:
    return [*({"tool_calls": [{"name": name, "arguments": args}]} for name, args in calls), {"text": "Done."}]


def _normalize(text: str, home: Path, work: Path, url: str) -> str:
    for raw, token in ((url, "$ELEVENLABS"), (str(home.resolve()), "$HERMES_HOME"), (str(home), "$HERMES_HOME"),
                       (str(work.resolve()), "$WORK"), (str(work), "$WORK")):
        text = text.replace(raw, token)
    text = re.sub(r'("estimated_seconds_left": )-?[0-9]+', r"\g<1>0", text)
    text = re.sub(r"about [0-9]+ s", "about N s", re.sub(r"sleep [0-9]+ &&", "sleep N &&", text))
    return _ID.sub("<id>", _STAMP.sub("_<stamp>_", text))


def _work_files(work: Path) -> None:
    (work / "mine.mp3").write_bytes(mp3(20))
    (work / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + bytes(2000))


def _run(tmp_path: Path, side: str, steps: list[dict], replies: list[tuple], settings: dict[str, object],
         monkeypatch: pytest.MonkeyPatch, *, key: str | None = KEY) -> dict:
    standin = ElevenLabsStandIn(mp3(40))
    for reply in replies:
        standin.reply(*reply)
    if key is None:
        monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    else:
        monkeypatch.setenv("ELEVENLABS_API_KEY", key)

    def prepare(work: Path) -> None:
        shutil.copytree(OFFICIAL / PLUGIN, work.parent / "home" / "plugins" / PLUGIN,
                        ignore=shutil.ignore_patterns("tests", "__pycache__", ".pytest_cache", "node_modules", "src",
                                                      "desktop", "dashboard"))
        _seed(work.parent / "home")
        _work_files(work)

    try:
        code, _out, requests = oneshot.invoke(side, tmp_path, "Make me some music.", steps,
                                              _settings_block(standin.url, settings), prepare)
    finally:
        standin.close()
        if side == "main":
            mains_gateway.stop(tmp_path / side / "home")
    assert code == 0, side
    home, work = tmp_path / side / "home", tmp_path / side / "work"
    offered = next(r["tools"] for r in requests if r.get("tools"))
    catalog = next(t["function"]["description"] for t in offered if t["function"]["name"] == "tool_search")
    results = [json.JSONDecoder().raw_decode(_normalize(m["content"], home, work, standin.url))[0]
               for m in requests[-1]["messages"] if m["role"] == "tool"]
    audio_dir = home / "cache" / "generated" / "audio"
    files = {_normalize(p.name, home, work, standin.url): p.read_bytes() for p in sorted(audio_dir.iterdir())
             if p.is_file()}
    data = home / "plugin-data" / MAIN_DATA
    assert not (home / "plugin-data" / PLUGIN).exists(), "the port must open main's folder in place"
    rows = [json.loads(line) for line in (data / "tracks.jsonl").read_text().splitlines()]
    for row in rows[2:]:  # the seeded two stay as they were
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", row.pop("created_at")), row
        assert row.pop("session_id"), row  # each side's own session id
        row["id"] = "<id>"
        row["file_name"] = _normalize(row["file_name"], home, work, standin.url)
    details = sorted(json.dumps(json.loads(p.read_text()), sort_keys=True) for p in (data / "details").glob("*.json"))
    requests_made = json.loads(_normalize(json.dumps(standin.requests), home, work, standin.url))
    return {"catalog": catalog, "results": results, "requests": requests_made, "files": files, "rows": rows,
            "details": details, "mode": (data / "tracks.jsonl").stat().st_mode & 0o777}


def _both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: list[dict], replies: list[tuple] = (),
          settings: dict[str, object] | None = None, **kw) -> tuple[dict, dict]:
    main = _run(tmp_path, "main", steps, list(replies), settings or {}, monkeypatch, **kw)
    ours = _run(tmp_path, "ours", steps, list(replies), settings or {}, monkeypatch, **kw)
    return main, ours


PLAN = {"chunks": [{"text": "[Verse]\nneon lights", "duration_ms": 10000, "positive_styles": ["synthwave"],
                    "negative_styles": []},
                   {"text": "[Chorus]\ndrive all night", "duration_ms": 8000, "positive_styles": ["synthwave", "pop"],
                    "negative_styles": ["metal"]}]}
WORDS = [{"text": "neon", "start_ms": 0, "end_ms": 400}]


SCHEMA_REFUSED = {16}


def test_songs_plans_stems_uploads_scores_and_jobs_match_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    edit = [{"song_id": "song_stored_42", "range": {"start_ms": 0, "end_ms": 5000}},
            {"text": "[Bridge]\nhold on", "duration_ms": 6000, "positive_styles": ["synthwave"]},
            {"text": "[Outro]\nfade", "duration_ms": 4000, "positive_styles": ["ambient"]}]
    steps = _calls(
        ("tool_describe", {"names": TOOLS}),
        ("elevenlabs_music_compose", {"prompt": "synthwave night drive, 100 BPM", "length_seconds": 18}),
        ("elevenlabs_music_compose_plan", {"chunks": edit, "seed": 7}),
        ("elevenlabs_music_draft_plan", {"prompt": "a lullaby", "length_seconds": 30}),
        ("elevenlabs_music_draft_plan", {"prompt": "keep the intro", "source_chunks": edit}),
        ("elevenlabs_music_finetunes", {"created_by": "self"}),
        ("elevenlabs_music_stems", {"track_id": PLAIN, "stems": "two"}),
        ("elevenlabs_music_upload", {"track_id": STORED}),
        ("elevenlabs_music_upload", {"file_path": "mine.mp3"}),
        ("elevenlabs_music_from_video", {"video_paths": ["clip.mp4"], "description": "tense chase",
                                         "tags": ["orchestral", "tense"], "add_sfx": True}),
        ("elevenlabs_music_job", {"job_id": RUNNING, "wait_seconds": 0}),
        ("elevenlabs_music_job", {"job_id": DONE}),
        ("elevenlabs_music_job", {"job_id": FAILED}),
        ("elevenlabs_music_job", {"job_id": LOST}),
        ("elevenlabs_music_job", {"job_id": "999999999999"}),
        ("elevenlabs_music_job", {"job_id": "not-an-id"}),
        ("elevenlabs_music_compose", {"prompt": "x", "model": "music_v1", "instrumental": "yes"}),
        ("elevenlabs_music_compose", {"prompt": "  "}),
        ("elevenlabs_music_compose_plan", {"chunks": [{"song_id": "song_stored_42",
                                                       "range": {"start_ms": 10, "end_ms": 20}}]}),
        ("elevenlabs_music_stems", {"track_id": PLAIN, "file_path": "mine.mp3"}),
        ("elevenlabs_music_stems", {"file_path": "missing.wav"}),
        ("elevenlabs_music_stems", {"track_id": "ffffffffffff"}),
        ("elevenlabs_music_from_video", {"video_paths": ["mine.mp3"]}),
        ("elevenlabs_music_compose", {"prompt": "bad key song"}),
        ("elevenlabs_music_compose", {"prompt": "not multipart"}),
    )
    first = song({"song_metadata": {"title": "Neon Highway", "description": "synthwave", "genres": ["synthwave"],
                                    "languages": ["en"], "is_explicit": False},
                  "composition_plan": PLAN, "words_timestamps": WORDS}, mp3(60))
    edited = song({"composition_plan": {"chunks": edit[:2]}}, mp3(50))
    replies = [
        (200, first[0], {**first[1], "song-id": "song_new_1"}),
        (200, edited[0], {**edited[1], "song-id": "song_new_2"}),
        (200, PLAN, {"content-type": "application/json"}),
        (200, {"chunks": [{"text": "[Intro]\nnew", "duration_ms": 5000, "positive_styles": ["ambient"]}]},
         {"content-type": "application/json"}),
        (200, {"finetunes": [{"id": "ft_1", "name": "Mine", "tags": ["x"], "model_id": "music_v2", "status": "ready",
                              "created_by": "self", "primary_genre": "pop", "secret": "dropped"}], "has_more": True},
         {"content-type": "application/json"}),
        (200, archive({"vocals.mp3": mp3(10), "accompaniment.mp3": mp3(12), "readme.txt": b"no"}),
         {"content-type": "application/zip"}),
        (200, {"song_id": "song_up_9", "composition_plan": PLAN, "words_timestamps": WORDS * 3},
         {"content-type": "application/json"}),
        (200, mp3(25), {"content-type": "audio/mpeg", "song-id": "song_score_3"}),
        (401, {"detail": {"status": "invalid_api_key", "message": "Invalid API key"}}),
        (200, b'{"not": "multipart"}', {"content-type": "application/json"}),
    ]
    main, ours = _both(tmp_path, monkeypatch, steps, replies)
    assert all(t in main["catalog"] for t in TOOLS) and ours["catalog"] == main["catalog"]
    assert len(main["results"]) == 25
    assert json.dumps(ours["results"][0]) == json.dumps(main["results"][0])  # the schemas, key order included
    for index, (theirs, mine) in enumerate(zip(main["results"][1:], ours["results"][1:], strict=True), start=1):
        if index in SCHEMA_REFUSED:  # each build's argument check refuses it before the plugin runs, in its own words
            assert "The tool was NOT invoked" in theirs["error"] and "The tool was NOT invoked" in mine["error"], index
        else:
            assert mine == theirs, index
    results = main["results"]
    assert results[1]["title"] == "Neon Highway" and results[1]["stored_for_editing"] is True
    assert results[2]["title"] == "Night Drive (edit)"  # the edit is listed under the stored song's title
    assert "note" in results[4] and results[6]["stems"][0]["stem"] in ("vocals", "accompaniment")
    assert "already stored" in results[7]["error"] and results[8]["elevenlabs_song_id"] == "song_up_9"
    assert results[10]["status"] == "running" and results[12]["error"].startswith("Music job <id> (label 333) failed")
    assert "was interrupted" in results[13]["error"] and "No music job" in results[14]["error"]
    assert "Invalid API key" in results[23]["error"] and "not the multipart reply" in results[24]["error"]
    assert ours["requests"] == main["requests"] and len(main["requests"]) == 10
    assert main["requests"][5]["body"]["fields"] == [["stem_variation_id", "two_stems_v1"]]
    assert ours["files"] == main["files"] and len(main["files"]) == 2 + 2 + 2 + 1
    assert ours["rows"] == main["rows"] and len(main["rows"]) == 2 + 2 + 2 + 1
    assert ours["details"] == main["details"] and ours["mode"] == main["mode"]


@pytest.mark.parametrize("settings", [
    {"output_format": "wav_44100"},
    {"chat_app_wait_seconds": 999},
    {"api_base_url": "http://music.example.com"},
])
def test_a_bad_setting_is_refused_before_anything_is_billed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                           settings: dict[str, object]) -> None:
    steps = _calls(("elevenlabs_music_compose", {"prompt": "a jingle"}))
    main, ours = _both(tmp_path, monkeypatch, steps, settings=settings)
    assert ours["results"] == main["results"] and "error" in main["results"][0]
    assert ours["requests"] == main["requests"] == []


def test_a_model_outside_the_choices_is_refused_naming_every_choice(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    # The same refusal; the port lists the choices in the settings picker's order (main listed its own constant's).
    steps = _calls(("elevenlabs_music_compose", {"prompt": "a jingle"}))
    main, ours = _both(tmp_path, monkeypatch, steps, settings={"music_model": "music_v9"})
    prefix = "plugins.entries.elevenlabs-music.settings.music_model is 'music_v9'; use one of "
    theirs, mine = main["results"][0]["error"], ours["results"][0]["error"]
    assert theirs.startswith(prefix) and mine.startswith(prefix)
    assert sorted(theirs[len(prefix):].split(", ")) == sorted(mine[len(prefix):].split(", "))
    assert ours["requests"] == main["requests"] == []


def test_an_opus_song_matches_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    body, headers = song({"song_metadata": {"title": "Låt för natten"}}, opus(48000 * 2))
    steps = _calls(("elevenlabs_music_compose", {"prompt": "ballad", "instrumental": True, "model": "music_v1"}))
    main, ours = _both(tmp_path, monkeypatch, steps, [(200, body, headers)],
                       settings={"output_format": "opus_48000_128"})
    assert main["results"][0]["success"] and main["results"][0]["length_seconds"] == 2.0
    assert "music_v1 songs cannot be edited" in main["results"][0]["editing_note"]
    assert ours["results"] == main["results"] and ours["requests"] == main["requests"]
    assert ours["files"] == main["files"] and ours["rows"] == main["rows"]


def test_without_a_key_neither_side_offers_the_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, ours = _both(tmp_path, monkeypatch, [{"text": "No music today."}], key=None)
    assert not any(t in main["catalog"] for t in TOOLS) and ours["catalog"] == main["catalog"]
