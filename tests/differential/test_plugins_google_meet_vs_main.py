"""The google-meet port against `main`'s plugin (hermes-official-plugins@b108680 google-meet 0.4.1): the same tool
calls in a `hermes -z` turn, through `main` (its plugin installed in the profile) and through this tree (the shipped
port serving that same folder), must give the model the same results and leave the same files.

Both sides import a stand-in `playwright` (version 1.64.0, so the port's pin is met and `main`'s check passes)
whose `sync_api` records the bot's environment in `env.json` and then waits for a signal: the bot is a real child
started the way each side starts it, alive until something stops it. No browser runs.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot

OFFICIAL = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins"))
PLUGIN = "google-meet"
URL = "https://meet.google.com/abc-defg-hij"

pytestmark = [
    pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine"),
    pytest.mark.skipif(not (OFFICIAL / PLUGIN / "plugin.yaml").is_file(),
                       reason="no checkout of hermes-official-plugins (HERMES_OFFICIAL_PLUGINS)"),
    pytest.mark.skipif(sys.platform not in ("linux", "darwin"), reason="the plugin runs on Linux and macOS only"),
]

STAND_IN = '''\
"""A stand-in for Playwright's sync API: the bot's environment, then a wait for SIGTERM, then the import fails."""
import json, os, signal
names = sorted(k for k in os.environ if "MEET" in k or k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "HERMES_HOME"))
out = os.environ.get("HERMES_MEET_OUT_DIR", ".")
with open(os.path.join(out, "env.json"), "w") as handle:
    json.dump({k: os.environ[k] for k in names}, handle)
signal.pause()
raise ImportError("stand-in stopped")
'''


@pytest.fixture
def stand_in(tmp_path: Path) -> Path:
    root = tmp_path / "playwright-stand-in"
    (root / "playwright").mkdir(parents=True)
    (root / "playwright" / "__init__.py").write_text("")
    (root / "playwright" / "sync_api.py").write_text(STAND_IN)
    info = root / "playwright-1.64.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: playwright\nVersion: 1.64.0\n")
    (info / "RECORD").write_text("")
    return root


def _calls(*steps: tuple[str, dict[str, Any]]) -> list[dict]:
    return [*({"tool_calls": [{"name": name, "arguments": args}]} for name, args in steps), {"text": "Done."}]


def _run(tmp_path: Path, side: str, steps: list[dict], stand_in: Path, *, seed: Any = None, config: str = "",
         dotenv: str = "") -> dict[str, Any]:
    home = tmp_path / side / "home"

    def prepare(work: Path) -> None:
        shutil.copytree(OFFICIAL / PLUGIN, work.parent / "home" / "plugins" / PLUGIN,
                        ignore=shutil.ignore_patterns("tests", "__pycache__", ".pytest_cache"))
        if seed is not None:
            seed(work.parent / "home" / "workspace" / "meetings")

    def configured(home: Path, _port: int) -> None:
        if dotenv:
            with (home / ".env").open("a") as handle:
                handle.write(dotenv)

    # main's tool-loop note after repeated refusals is core's guard, which this tree does not have yet (plans/core-v1.md
    # "From plugin-api"): off on both sides, so the plugin's answers are what is compared.
    config = f"tool_loop_guardrails:\n  warnings_enabled: false\nplugins:\n  enabled: [{PLUGIN}]\n{config}"
    code, out, requests = oneshot.invoke(side, tmp_path, "Meet.", steps, config, prepare, clock=stand_in,
                                         configured=configured)
    if side == "main":
        _stop_gateway(home)
    assert code == 0, (side, out[-3000:])
    results = [m["content"] for m in requests[-1]["messages"] if m["role"] == "tool"]
    assert len(results) == len(steps) - 1, (side, out[-3000:])
    return {"results": [json.loads(r) for r in results], "home": home, "out": out}


def _stop_gateway(home: Path) -> None:
    """`main`'s `-z` runs its turn in a gateway it starts for the profile, which stays up (idle exit after 600 s):
    stopped here (pid and start time from its own state file), so nothing is left running."""
    state = home / "gateway_state.json"
    if not state.is_file():
        return
    record = json.loads(state.read_text())
    pid = record.get("pid")
    if pid and _alive(pid) and Path(f"/proc/{pid}/stat").is_file() and _start_time(pid) == record.get("start_time"):
        os.kill(pid, signal.SIGTERM)
        if not _wait_exited(pid):
            os.kill(pid, signal.SIGKILL)


def _shape(value: Any, home: Path) -> Any:
    """Per-run values (pids, clocks, the queue entry id) and each side's own home as placeholders."""
    text = json.dumps(value, sort_keys=True).replace(str(home), "$HERMES_HOME")
    text = re.sub(r'"(pid|pid_start_time|started_at|startedAt|joinAttemptedAt)": [0-9.]+', r'"\1": 0', text)
    text = re.sub(r'"(enqueued_id|id)": "[0-9a-f]{12}"', r'"\1": "$ID"', text)
    text = re.sub(r'"local-[0-9a-f]{64}"', '"$SESSION"', text)
    return json.loads(text)


def _stop_leftover(home: Path) -> None:
    """A bot the side left running (its stand-in waits for a signal) is stopped here, never left behind."""
    meetings = home / "workspace" / "meetings"
    for record in (meetings / ".active.json", *meetings.glob("*/status.json")):
        pid = json.loads(record.read_text()).get("pid") if record.is_file() else None
        if pid and _alive(pid):
            os.kill(pid, signal.SIGKILL)
            _wait_exited(pid)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    state = Path(f"/proc/{pid}/stat")
    return not (state.is_file() and state.read_text().rsplit(")", 1)[1].split()[0] == "Z")


def _wait_for(condition: Callable[[], bool], seconds: float = 60.0) -> bool:
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def _wait_exited(pid: int, seconds: float = 20.0) -> bool:
    deadline = time.monotonic() + seconds
    while _alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


NOTHING = _calls(
    ("meet_status", {}), ("meet_transcript", {}), ("meet_transcript", {"last": 3}), ("meet_leave", {}),
    ("meet_say", {"text": "hello"}), ("meet_say", {"text": "   "}),
    ("meet_join", {}), ("meet_join", {"url": "https://evil.example/abc-defg-hij"}),
    ("meet_join", {"url": URL, "mode": "loud"}), ("meet_join", {"url": URL, "use_saved_auth": "yes"}),
    ("meet_join", {"url": URL, "use_saved_auth": True}), ("meet_join", {"url": URL, "use_saved_auth": True,
                                                                        "node": "mac"}),
    ("meet_join", {"url": URL, "node": "mac"}), ("meet_status", {"node": "auto"}),
)


def _refusal(result: dict[str, Any]) -> str:
    """Hermes' own argument check refused the call before the plugin ran. Each build words what follows the first
    sentence its own way (main inlines the schema in the text; this tree returns it as fields): the sentence that
    names the problem is compared."""
    return result["error"].split(" The tool was NOT invoked")[0]


def _same(main: dict[str, Any], ours: dict[str, Any]) -> None:
    for index, (theirs, mine) in enumerate(zip(_shape(main["results"], main["home"]),
                                               _shape(ours["results"], ours["home"]), strict=True)):
        if "The tool was NOT invoked" in str(theirs.get("error")):
            assert _refusal(mine) == _refusal(theirs), index
        else:
            assert mine == theirs, index


def test_no_meeting_and_refused_joins_answer_as_on_main(tmp_path: Path, stand_in: Path) -> None:
    main = _run(tmp_path, "main", NOTHING, stand_in)
    ours = _run(tmp_path, "ours", NOTHING, stand_in)
    _same(main, ours)
    assert [i for i, r in enumerate(main["results"]) if "NOT invoked" in str(r.get("error"))] == [6, 8, 9]
    assert main["results"][0] == {"success": False, "ok": False, "reason": "no active meeting"}
    assert "only https://meet.google.com/ URLs" in main["results"][7]["error"]
    assert "run `hermes meet auth` first" in main["results"][10]["error"]
    assert not (ours["home"] / "workspace" / "meetings" / ".active.json").exists()


def _seed_meeting(mode: str, pid: int, start: int | None) -> Any:
    def seed(root: Path) -> None:
        out = root / "abc-defg-hij"
        out.mkdir(parents=True)
        (out / "transcript.txt").write_text("[10:00:01] Ada: hello\n\n[10:00:02] Bob: hi there\n[10:00:03] Ada: "
                                            "agenda?\n")
        (out / "status.json").write_text(json.dumps({"inCall": True, "transcriptLines": 3, "captionsOn": True}))
        record = {"pid": pid, "meeting_id": "abc-defg-hij", "out_dir": str(out), "url": URL, "started_at": 1.0,
                  "session_id": "someone-else", "log_path": str(out / "bot.log"), "mode": mode}
        if start is not None:
            record["pid_start_time"] = start
        (root / ".active.json").write_text(json.dumps(record))
    return seed


def _start_time(pid: int) -> int:
    return int(Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()[19])


SEEDED = _calls(
    ("meet_status", {}), ("meet_transcript", {}), ("meet_transcript", {"last": 2}),
    ("meet_transcript", {"last": 0}), ("meet_transcript", {"last": "x"}), ("meet_say", {"text": "Thanks all"}),
    ("meet_leave", {}), ("meet_status", {}),
)


@pytest.mark.skipif(not Path("/proc/self/stat").is_file(), reason="the recorded start time is read from /proc")
@pytest.mark.parametrize("mode", ["transcribe", "realtime"])
def test_a_recorded_meeting_is_read_spoken_to_and_left_as_on_main(tmp_path: Path, stand_in: Path, mode: str) -> None:
    """The recorded bot is a live process with the recorded start time: both sides read it as alive and stop it at
    meet_leave. A say in a transcribe meeting is refused; in realtime it is queued."""
    sides = {}
    for side in ("main", "ours"):
        bot = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], start_new_session=True)
        try:
            sides[side] = _run(tmp_path, side, SEEDED, stand_in, seed=_seed_meeting(mode, bot.pid,
                                                                                 _start_time(bot.pid)))
            assert bot.wait(timeout=20) == -signal.SIGTERM   # meet_leave stopped it
        finally:
            bot.kill()
            bot.wait()
    main, ours = sides["main"], sides["ours"]
    _same(main, ours)
    assert main["results"][0]["alive"] is True and main["results"][7] == {"success": False, "ok": False,
                                                                          "reason": "no active meeting"}
    queues = [(s["home"] / "workspace/meetings/abc-defg-hij/say_queue.jsonl") for s in (main, ours)]
    if mode == "realtime":
        assert [_shape([json.loads(x) for x in q.read_text().splitlines()], Path("/")) for q in queues] == \
            [[{"id": "$ID", "text": "Thanks all"}]] * 2
    else:
        assert not any(q.exists() for q in queues)


def test_a_reused_pid_is_never_signalled(tmp_path: Path, stand_in: Path) -> None:
    """A record whose pid now belongs to another process (its start time differs) reads as not alive and is not
    stopped; the record is still cleared at meet_leave (`main`'s pid-reuse guard)."""
    steps = _calls(("meet_status", {}), ("meet_leave", {}))
    sides = {}
    for side in ("main", "ours"):
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], start_new_session=True)
        try:
            sides[side] = _run(tmp_path, side, steps, stand_in,
                               seed=_seed_meeting("transcribe", other.pid, _start_time(other.pid) - 1))
            assert other.poll() is None
        finally:
            other.kill()
            other.wait()
    assert _shape(sides["ours"]["results"], sides["ours"]["home"]) == \
        _shape(sides["main"]["results"], sides["main"]["home"])
    assert sides["main"]["results"][0]["alive"] is False


def test_a_join_starts_the_bot_with_mains_environment_and_a_one_shot_run_hands_it_over(
        tmp_path: Path, stand_in: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """meet_join starts the bot (the stand-in records its environment and waits); the one-shot run ends and the bot
    stays in the call. The bot sees the caption language, the guest name, the duration, the realtime key the profile holds,
    and no other credential."""
    steps = _calls(("meet_join", {"url": URL + "?authuser=1", "guest_name": "Notes Bot", "duration": "30m",
                                  "mode": "realtime"}), ("meet_status", {}))
    config = f"  entries:\n    {PLUGIN}:\n      settings:\n        caption_language: German\n"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-not-for-the-bot")
    sides = {}
    for side in ("main", "ours"):
        sides[side] = _run(tmp_path, side, steps, stand_in, config=config,
                           dotenv="HERMES_MEET_REALTIME_KEY=sk-meet-realtime\nHERMES_MEET_REALTIME_VOICE=verse\n")
    main, ours = sides["main"], sides["ours"]
    meeting = "workspace/meetings/abc-defg-hij"
    for run in (main, ours):
        assert _wait_for((run["home"] / meeting / "env.json").is_file), "the bot never started"
    # Both builds hand a one-shot run's call over: the bot is still in the meeting after the run, its record kept
    # for a later meet_status/meet_leave (main: -z ran in its gateway, which did not finalize the conversation).
    records = [json.loads((s["home"] / "workspace/meetings/.active.json").read_text()) for s in (main, ours)]
    alive = [_alive(record["pid"]) for record in records]
    for run in (main, ours):
        _stop_leftover(run["home"])
    assert alive == [True, True]
    assert _shape(records[1], ours["home"]) == _shape(records[0], main["home"])
    joined = [s["results"][0] for s in (main, ours)]
    assert _shape(joined[1], ours["home"]) == _shape(joined[0], main["home"])
    assert joined[0]["success"] is True and joined[0]["meeting_id"] == "abc-defg-hij"
    envs = [json.loads((s["home"] / meeting / "env.json").read_text()) for s in (main, ours)]
    for env in envs:
        env.pop("_HERMES_MEET_CHROMIUM", None)   # where each side found Chromium (main asked inside the bot)
    assert _shape(envs[1], ours["home"]) == _shape(envs[0], main["home"])
    assert envs[0]["HERMES_MEET_REALTIME_KEY"] == "sk-meet-realtime" and "ANTHROPIC_API_KEY" not in envs[0]
