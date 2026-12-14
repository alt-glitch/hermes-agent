"""The bot's lifecycle (`main`'s `process_manager`): one active meeting at a time.

The meeting is recorded in `<profile>/workspace/meetings/.active.json` (`pid, pid_start_time, meeting_id, out_dir,
url, started_at, session_id, log_path, mode`), where the previous Hermes kept it, so tool calls across turns (and
an upgraded profile with a call still running) find the bot. The bot is a detached Python child reached through
files only (`<meeting-id>/status.json`, `transcript.txt`, `say_queue.jsonl`), so the agent loop never blocks.
"""

import contextlib
import json
import os
import re
import signal
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from hermes_plugin import Plugin

from . import procs
from .jsonfile import atomic_json_write, read_json, say_queue_lock
from .meet_bot import _is_safe_meet_url, _meeting_id_from_url

NO_ACTIVE = {"ok": False, "reason": "no active meeting"}

# The bot runs as its own interpreter, where the plugin is not an importable package: the child mounts the plugin
# folder as the package `google_meet_plugin` (its `__init__` is not run) and runs `meet_bot` as `__main__`.
BOT_BOOTSTRAP = (
    "import runpy, sys, types; pkg = types.ModuleType('google_meet_plugin'); pkg.__path__ = [sys.argv[1]]; "
    "sys.modules['google_meet_plugin'] = pkg; runpy.run_module('google_meet_plugin.meet_bot', run_name='__main__')"
)
_PYTHON_RE = re.compile(r"python(?:\d+(?:\.\d+)*)?w?(?:\.exe)?")
# Settings the bot reads from its environment (`main` passed the profile's own HERMES_MEET_* variables through).
_BOT_SETTINGS = (("realtime_model", "HERMES_MEET_REALTIME_MODEL"), ("realtime_voice", "HERMES_MEET_REALTIME_VOICE"),
                 ("realtime_instructions", "HERMES_MEET_REALTIME_INSTRUCTIONS"),
                 ("lobby_timeout", "HERMES_MEET_LOBBY_TIMEOUT"))


def root(plugin: Plugin) -> Path:
    return plugin.home / "workspace" / "meetings"


def auth_state_path(plugin: Plugin) -> Path:
    return root(plugin) / "auth.json"


class Meetings:
    """The profile's meetings folder and its one active bot."""

    def __init__(self, plugin: Plugin) -> None:
        self.plugin = plugin
        self.root = root(plugin)
        self.active_file = self.root / ".active.json"

    def read_active(self) -> dict[str, Any] | None:
        data = read_json(self.active_file)
        return data if isinstance(data, dict) else None

    def _bot_argv(self) -> list[str]:
        return [*self.plugin.python_child().argv, "-c", BOT_BOOTSTRAP, str(self.plugin.root.resolve())]

    def _is_recorded_bot(self, pid: int, record: dict[str, Any]) -> bool:
        """Whether *pid* is still the bot *record* started. A record with a start fingerprint fails closed when the
        live value differs or cannot be read; an older record must match the exact bot argv (this plugin's
        bootstrap, or the core-era `-m plugins.google_meet.meet_bot`)."""
        if not procs.pid_alive(pid):
            return False
        recorded = record.get("pid_start_time")
        if recorded is not None:
            return type(recorded) is int and procs.start_time(pid) == recorded
        argv = procs.argv(pid)
        if not argv or _PYTHON_RE.fullmatch(Path(argv[0]).name.lower()) is None:
            return False
        return argv[1:] in (self._bot_argv()[1:], ["-m", "plugins.google_meet.meet_bot"])

    def start(self, url: str, *, out_dir: Path | None = None, headed: bool = False, auth_state: str | None = None,
              guest_name: str = "Hermes Agent", duration: str | None = None, session_id: str | None = None,
              mode: str = "transcribe", realtime_api_key: str | None = None) -> dict[str, Any]:
        """Start the bot for *url*, stopping a running one first (one active meeting)."""
        if not _is_safe_meet_url(url):
            return {"ok": False, "error": "refusing: only https://meet.google.com/ URLs are allowed. got: " + repr(url)}
        if procs.pid_alive(int((self.read_active() or {}).get("pid", 0))):
            self.stop(reason="replaced by new meet_join")
        meeting_id = _meeting_id_from_url(url)
        out = out_dir or (self.root / meeting_id)
        out.mkdir(parents=True, exist_ok=True)
        for name in ("transcript.txt", "status.json"):  # a previous run of this meeting id
            with contextlib.suppress(OSError):
                (out / name).unlink()
        child = self.plugin.python_child()
        settings = self.plugin.settings
        env = {**child.environ, "HERMES_MEET_URL": url, "HERMES_MEET_OUT_DIR": str(out),
               "HERMES_MEET_GUEST_NAME": guest_name,
               "_HERMES_MEET_CAPTION_LANGUAGE": str(settings.get("caption_language") or "").strip()}
        chromium = self.plugin.program("chromium")
        if chromium is not None:
            env["_HERMES_MEET_CHROMIUM"] = str(chromium)
        for key, var in _BOT_SETTINGS:
            if value := str(settings.get(key) or "").strip():
                env[var] = value
        for value, var in ((headed and "1", "HERMES_MEET_HEADED"), (auth_state, "HERMES_MEET_AUTH_STATE"),
                           (duration, "HERMES_MEET_DURATION"), (mode, "HERMES_MEET_MODE")):
            if value:
                env[var] = value
        # The realtime key is resolved here, in the profile that joins (`main`'s 99533f70b1): the detached child
        # gets the environment, not the profile's secrets.
        key = realtime_api_key or self.plugin.secret("HERMES_MEET_REALTIME_KEY") or self.plugin.secret("OPENAI_API_KEY")
        if key:
            env["HERMES_MEET_REALTIME_KEY"] = key
        log_path = out / "bot.log"
        with open(log_path, "ab", buffering=0) as log:
            # Detached: reached through files across turns, stopped by meet_leave (pid in .active.json).
            process = subprocess.Popen(self._bot_argv(), stdin=subprocess.DEVNULL, stdout=log,
                                       stderr=subprocess.STDOUT, env=env, start_new_session=True, close_fds=True)
        record = {"pid": process.pid, "pid_start_time": procs.start_time(process.pid), "meeting_id": meeting_id,
                  "out_dir": str(out), "url": url, "started_at": time.time(), "session_id": session_id,
                  "log_path": str(log_path), "mode": mode}
        atomic_json_write(self.active_file, record)
        return {"ok": True, **record}

    def status(self) -> dict[str, Any]:
        active = self.read_active()
        if not active:
            return dict(NO_ACTIVE)
        pid = int(active.get("pid", 0))
        alive = self._is_recorded_bot(pid, active) if pid else False
        bot = read_json(Path(active.get("out_dir", "")) / "status.json")
        return {"ok": True, "alive": alive, "pid": pid, "meetingId": active.get("meeting_id"), "url": active.get("url"),
                "startedAt": active.get("started_at"), "outDir": active.get("out_dir"),
                "sessionId": active.get("session_id"), **(bot if isinstance(bot, dict) else {})}

    def transcript(self, last: int | None = None) -> dict[str, Any]:
        active = self.read_active()
        if not active:
            return dict(NO_ACTIVE)
        path = Path(active.get("out_dir", "")) / "transcript.txt"
        if not path.is_file():
            return {"ok": True, "meetingId": active.get("meeting_id"), "lines": [], "total": 0, "path": str(path)}
        lines = [line for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines() if line.strip()]
        return {"ok": True, "meetingId": active.get("meeting_id"), "lines": lines[-last:] if last else lines,
                "total": len(lines), "path": str(path)}

    def enqueue_say(self, text: str) -> dict[str, Any]:
        """Append a `say` request to `<out_dir>/say_queue.jsonl`; refused with no meeting or a transcribe-only bot."""
        text = (text or "").strip()
        if not text:
            return {"ok": False, "reason": "text is required"}
        active = self.read_active()
        if not active:
            return dict(NO_ACTIVE)
        if active.get("mode") != "realtime":
            return {"ok": False, "reason": ("active meeting is in transcribe mode — pass mode='realtime' "
                                            "to meet_join to enable agent speech")}
        out_dir = Path(active.get("out_dir", ""))
        if not out_dir.is_dir():
            return {"ok": False, "reason": f"out_dir missing: {out_dir}"}
        queue = out_dir / "say_queue.jsonl"
        entry = {"id": uuid.uuid4().hex[:12], "text": text}
        with say_queue_lock(queue), queue.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
        return {"ok": True, "meetingId": active.get("meeting_id"), "enqueued_id": entry["id"], "queue_path": str(queue)}

    def stop(self, *, reason: str = "requested") -> dict[str, Any]:
        """SIGTERM the active bot (SIGKILL after 10 s), then clear the active record."""
        active = self.read_active()
        if not active:
            return dict(NO_ACTIVE)
        pid = int(active.get("pid", 0))
        out_dir = active.get("out_dir")
        if self._is_recorded_bot(pid, active):
            _signal(pid, signal.SIGTERM)
            deadline = time.monotonic() + 10.0
            while self._is_recorded_bot(pid, active):
                if time.monotonic() >= deadline:
                    _signal(pid, signal.SIGKILL)
                    break
                time.sleep(0.5)
        self.active_file.unlink(missing_ok=True)
        return {"ok": True, "reason": reason, "meetingId": active.get("meeting_id"),
                "transcriptPath": str(Path(out_dir) / "transcript.txt") if out_dir else None}


def _signal(pid: int, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, sig)
