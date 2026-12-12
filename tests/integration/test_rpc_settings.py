"""The settings verbs through the real `python -m hermes.rpc --stdio` process against a temp home:
config and secrets on `config.yaml` and `.env`, profiles beside each other, skills and toolsets
switched the way `main` reads them, memory files, cron and kanban read from `main`'s files, path
completion, attachments a send can name, slash commands, the gateway's status."""

import base64
import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config.store import ConfigStore
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

REPO = Path(__file__).resolve().parents[2]


class Client:
    def __init__(self, home: Path) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC", HERMES_BUNDLED_SKILLS=str(home / "no-bundled-skills"))
        self.proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=home)
        self.next_id = 0
        self.events: list[dict[str, Any]] = []
        assert "result" in self.call("hello", {"protocol": 1, "client": "test"})

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.next_id += 1
        frame = {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}
        self.proc.stdin.write((json.dumps(frame) + "\n").encode())
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            assert line, self.proc.stderr.read().decode() if self.proc.stderr else "eof"
            message = json.loads(line)
            if message.get("method") == "event":
                self.events.append(message["params"]["event"])
                continue
            assert message["id"] == self.next_id
            return message

    def ok(self, method: str, params: dict[str, Any] | None = None) -> Any:
        reply = self.call(method, params)
        assert "result" in reply, reply
        return reply["result"]

    def until(self, method: str, ready: Callable[[Any], bool], params: dict[str, Any] | None = None,
              *, timeout: float = 10) -> Any:
        """Poll a background operation through the wire, failing promptly if its host exits."""
        deadline = time.monotonic() + timeout
        while True:
            result = self.ok(method, params)
            if ready(result):
                return result
            remaining = deadline - time.monotonic()
            assert remaining > 0, f"{method} did not reach the expected state in {timeout}s"
            try:
                code = self.proc.wait(timeout=min(0.05, remaining))
            except subprocess.TimeoutExpired:
                continue
            raise AssertionError(f"RPC process exited with code {code} while waiting for {method}")

    def fails(self, method: str, params: dict[str, Any] | None = None) -> str:
        reply = self.call(method, params)
        assert "error" in reply, reply
        return reply["error"]["data"]["kind"]

    def close(self) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.close()
        assert self.proc.wait(timeout=10) == 0


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


@pytest.fixture
def client(home: Path) -> Iterator[Client]:
    connection = Client(home)
    try:
        yield connection
    finally:
        connection.close()


def test_every_row_of_the_method_table_has_a_handler() -> None:
    from hermes.rpc import assembly, methods
    from hermes.rpc.handlers import table

    handlers = table()
    assembly._connection_verbs(handlers)
    assert {row.name for row in methods.METHODS} == handlers.names() | {methods.HELLO.name}


def test_config_round_trip_keeps_comments_refuses_stale_writes_and_tells_followers(home: Path) -> None:
    (home / "config.yaml").write_text("# my notes\ndisplay:\n  streaming: true  # keep me\nmy_plugin:\n  level: 3\n")
    client = Client(home)
    try:
        client.ok("session.follow", {"session": None})
        before = client.ok("config.get", {"keys": ["display.streaming", "my_plugin", "agent.max_turns"]})
        assert before["values"] == {"display.streaming": True, "my_plugin": {"level": 3}, "agent.max_turns": None}
        after = client.ok("config.set", {"changes": {"display.streaming": False, "agent.max_turns": 40},
                                         "revision": before["revision"]})
        assert after["values"] == {"display.streaming": False, "agent.max_turns": 40}
        assert after["revision"] != before["revision"]
        text = (home / "config.yaml").read_text()
        assert "# my notes" in text and "# keep me" in text and "level: 3" in text and "max_turns: 40" in text
        assert client.events[-1] == {"kind": "config.changed", "keys": ["display.streaming", "agent.max_turns"]}
        stale = client.call("config.set", {"changes": {"display.streaming": True}, "revision": before["revision"]})
        assert stale["error"]["data"] == {"kind": "conflict", "revision": after["revision"]}
        assert client.fails("config.set", {"changes": {"display.streaming": "yes"}}) == "invalid_params"
        whole = client.ok("config.get")["values"]
        assert whole["my_plugin"] == {"level": 3} and whole["display"]["streaming"] is False
        assert "_config_version" not in whole
        fields = {f["key"]: f for f in client.ok("config.schema")["fields"]}
        assert fields["display.streaming"]["type"] == "boolean" and fields["model.api_key"]["secret"] is True
    finally:
        client.close()


def test_a_secret_goes_to_env_and_is_never_sent_back(client: Client, home: Path) -> None:
    client.ok("config.set", {"changes": {"model.api_key": "sk-live-0123456789abcdef"}})
    assert "sk-live-0123456789abcdef" in (home / ".env").read_text()
    assert "sk-live" not in (home / "config.yaml").read_text()
    assert "api_key" not in json.dumps(client.ok("config.get")["values"]["model"])
    assert client.ok("config.get", {"keys": ["model.api_key"]})["values"] == {}
    entry = client.ok("secrets.set", {"name": "OPENROUTER_API_KEY", "value": "or-key-abcdefghijklmnop"})
    assert entry == {"name": "OPENROUTER_API_KEY", "present": True, "hint": "mnop"}
    listed = {s["name"]: s for s in client.ok("secrets.list")["secrets"]}
    assert listed["OPENROUTER_API_KEY"]["present"] and "or-key" not in json.dumps(listed)
    assert client.ok("secrets.set", {"name": "OPENROUTER_API_KEY", "value": None})["present"] is False
    assert "OPENROUTER_API_KEY" not in (home / ".env").read_text()
    assert client.fails("secrets.set", {"name": "BAD NAME", "value": "x"}) == "invalid_params"
    for name in ("HERMES_HOME", "Ld_Preload", "git_config_1"):
        assert client.fails("secrets.set", {"name": name, "value": "x"}) == "invalid_params"
        assert name not in (home / ".env").read_text()


def test_models_list_and_set_default_write_the_model_section(home: Path) -> None:
    (home / "config.yaml").write_text(
        "model:\n  default: local-model\n  provider: custom\n  base_url: http://127.0.0.1:9/v1\n"
        "providers:\n  lab:\n    base_url: https://lab.example/v1\n    models: [big, small]\n")
    client = Client(home)
    try:
        catalog = client.ok("models.list")
        assert catalog["current"] == {"provider": "custom", "model": "local-model"}
        rows = {p["id"]: p for p in catalog["providers"]}
        # The providers `main`'s picker lists, in its order, with their labels and key state
        # (`hermes.model.inventory(...).picker`); then the user's named endpoints.
        assert next(iter(rows)) == "nous" and len(rows) >= 49 and list(rows)[-1] == "custom:lab"
        assert rows["custom"]["name"] == "Custom endpoint" and rows["custom"]["configured"] is True
        assert rows["anthropic"]["configured"] is False and rows["anthropic"]["models"]
        assert "claude" in rows["anthropic"]["aliases"]
        assert rows["nous"]["auth_type"] == "oauth_device_code"
        assert rows["deepseek"]["auth_type"] == "api_key" and rows["deepseek"]["key_env"] == "DEEPSEEK_API_KEY"
        assert rows["alibaba"]["key_env"] == "DASHSCOPE_API_KEY"
        assert rows["custom:lab"]["key_env"] == "" and rows["custom:lab"]["auth_type"] == ""
        assert [x["id"] for x in rows["custom"]["models"]] == ["local-model"]
        assert [x["id"] for x in rows["custom:lab"]["models"]] == ["big", "small"]
        changed = client.ok("models.set_default", {"choice": {"provider": "custom:lab", "model": "big"}})
        assert changed["current"] == {"provider": "custom:lab", "model": "big"}
        model = ConfigStore(home).user()["model"]
        assert model == {"default": "big", "provider": "custom:lab"}
        refused = client.call("models.set_default", {"choice": {"provider": "nowhere", "model": "x"}})
        assert refused["error"]["data"]["kind"] == "not_found"
    finally:
        client.close()


def test_profiles_create_rename_delete_leave_the_others_alone(client: Client, home: Path) -> None:
    (home / "config.yaml").write_text("model:\n  default: m1\n  provider: custom\n")
    (home / "profile.yaml").write_text("display_name: Main desk\ndescription: Writes the reports.\n")
    assert client.ok("profiles.list") == {"profiles": [{"name": "default", "path": str(home), "active": True,
                                                         "model": "m1", "display_name": "Main desk",
                                                         "description": "Writes the reports.", "section": None,
                                                         "color": None, "shape": None, "avatar_revision": None,
                                                         "screen_auto_open": False,
                                                         "pinned": False, "groups": [], "revision": 0}],
                                           "serving": "default"}
    created = client.ok("profiles.create", {"name": "Work"})
    assert created == {"name": "work", "path": str(home / "profiles" / "work"), "active": False, "model": "m1",
                       "display_name": None, "description": None, "section": None, "pinned": False,
                       "groups": [], "revision": 0, "color": None, "shape": None, "avatar_revision": None,
                       "screen_auto_open": False}
    assert (home / "profiles" / "work" / ".env").exists() and (home / "profiles" / "work" / "memories").is_dir()
    client.ok("profiles.create", {"name": "keep"})
    (home / "profiles" / "keep" / "memories" / "MEMORY.md").write_text("mine")
    assert client.fails("profiles.create", {"name": "work"}) == "conflict"
    assert client.fails("profiles.create", {"name": "bad name!"}) == "invalid_params"
    assert client.ok("profiles.rename", {"name": "work", "to": "job"})["name"] == "job"
    assert client.ok("profiles.activate", {"name": "job"})["active"] is True
    assert (home / "active_profile").read_text().strip() == "job"
    assert client.ok("profiles.delete", {"name": "job"}) == {"deleted": True}
    assert client.ok("profiles.delete", {"name": "job"}) == {"deleted": False}
    assert not (home / "active_profile").exists()
    assert (home / "profiles" / "keep" / "memories" / "MEMORY.md").read_text() == "mine"
    assert [p["name"] for p in client.ok("profiles.list")["profiles"]] == ["default", "keep"]
    assert client.fails("profiles.delete", {"name": "default"}) == "invalid_params"
    assert client.fails("profiles.create", {"name": "x", "clone_from": "nobody"}) == "not_found"


def _tree(folder: Path) -> dict[str, tuple[int, bytes]]:
    """Every file below *folder*: its mode and bytes. Left out: the kernel's copy of the last config.yaml that
    parsed, which any later read of the profile keeps (`main` de2d6a1b93), not part of what a clone builds."""
    return {str(p.relative_to(folder)): (p.stat().st_mode & 0o777, p.read_bytes())
            for p in sorted(folder.rglob("*"))
            if p.is_file() and not str(p.relative_to(folder)).startswith("backups/config/config.yaml.good.")}


def test_a_clone_through_rpc_leaves_the_bots_behind_as_profile_create_clone_does(client: Client, home: Path) -> None:
    from hermes.core.config.migrations import CONFIG_VERSION

    client.ok("profiles.create", {"name": "src"})
    source = home / "profiles" / "src"
    (source / "config.yaml").write_text(f"_config_version: {CONFIG_VERSION}\nmodel:\n  provider: openrouter\n"
                                        "  default: m1\nplatforms:\n  telegram:\n    enabled: true\n"
                                        "display:\n  skin: mono\n")
    (source / ".env").write_text("OPENROUTER_API_KEY=sk-or-1\nTELEGRAM_BOT_TOKEN=123:abc\n"
                                 "TELEGRAM_ALLOWED_USERS=42\n")
    (source / "SOUL.md").write_text("I am the source.\n")
    (source / "skills" / "notes" / "jot").mkdir(parents=True)
    (source / "skills" / "notes" / "jot" / "SKILL.md").write_text("---\nname: jot\n---\nJot it down.\n")

    made = client.ok("profiles.create", {"name": "viarpc", "clone_from": "src"})
    assert made["name"] == "viarpc" and made["model"] == "m1"
    clone = home / "profiles" / "viarpc"
    assert (clone / ".env").read_text() == "OPENROUTER_API_KEY=sk-or-1\n"
    config = (clone / "config.yaml").read_text()
    assert "telegram" not in config and "platforms" not in config and "skin: mono" in config
    assert (clone / "SOUL.md").read_text() == "I am the source.\n"
    assert (clone / "skills" / "notes" / "jot" / "SKILL.md").exists()
    assert client.fails("profiles.create", {"name": "viarpc", "clone_from": "src"}) == "conflict"

    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), TZ="UTC", HERMES_BUNDLED_SKILLS=str(home / "no-bundled-skills"))
    done = subprocess.run([str(Path(sys.executable).parent / "hermes"), "profile", "create", "viacli",
                           "--clone-from", "src", "--no-alias"], env=env, cwd=home, capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Messaging channels were NOT cloned (telegram)" in done.stdout
    assert _tree(clone) == _tree(home / "profiles" / "viacli")


def _skill(home: Path, category: str, name: str, description: str) -> None:
    folder = home / "skills" / category / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n\nDo it.\n")


def test_skills_toggle_persists_in_skills_disabled_and_reaches_commands(client: Client, home: Path) -> None:
    from hermes.core.home import Home
    from hermes.tools.knowledge.skills import SkillSettings

    _skill(home, "notes", "daily-log", "Keep a daily log")
    listed = client.ok("skills.list")["skills"]
    assert listed == [{"name": "daily-log", "category": "notes", "description": "Keep a daily log", "enabled": True,
                       "source": "user", "available": True, "command": "/daily-log",
                       "usage": 0, "locked": False, "essential": False}]
    assert "Do it." in client.ok("skills.view", {"name": "daily-log"})["content"]
    assert any(c["name"] == "daily-log" for c in client.ok("commands.list")["commands"])
    assert client.ok("skills.enable", {"name": "daily-log", "enabled": False})["enabled"] is False
    config = ConfigStore(home).load(lookup=lambda _name: None)
    assert config.get("skills.disabled") == ["daily-log"]
    assert SkillSettings.parse(Home.at(home), config, {}).disabled_for(None) == {"daily-log"}
    assert not any(c["name"] == "daily-log" for c in client.ok("commands.list")["commands"])
    assert client.ok("skills.enable", {"name": "daily-log", "enabled": True})["enabled"] is True
    assert ConfigStore(home).user()["skills"]["disabled"] == []
    assert client.fails("skills.view", {"name": "nope"}) == "not_found"


def test_toolsets_switch_through_platform_toolsets(client: Client, home: Path) -> None:
    before = {t["name"]: t for t in client.ok("tools.list")["toolsets"]}
    assert before["web"]["enabled"] and before["web"]["tools"] == ["web_search", "web_extract"]
    assert client.ok("tools.enable", {"name": "web", "enabled": False})["enabled"] is False
    saved = ConfigStore(home).user()["platform_toolsets"]["cli"]
    assert "web" not in saved and "terminal" in saved
    assert {t["name"]: t["enabled"] for t in client.ok("tools.list")["toolsets"]}["web"] is False
    assert client.fails("tools.enable", {"name": "nonsense", "enabled": True}) == "not_found"


def test_memory_set_and_get(client: Client, home: Path) -> None:
    assert client.ok("memory.get") == {"memory": "", "user": ""}
    client.ok("memory.set", {"target": "user", "content": "Prefers short answers.\n"})
    assert client.ok("memory.set", {"target": "memory", "content": "Project uses uv."})["user"] == \
        "Prefers short answers.\n"
    assert (home / "memories" / "MEMORY.md").read_text() == "Project uses uv."


def test_cron_list_reads_mains_jobs_file(client: Client, home: Path) -> None:
    (home / "cron").mkdir()
    jobs = [{"id": "a1b2c3", "name": "Morning brief", "prompt": "Summarize the news",
             "schedule": {"kind": "cron", "expr": "0 9 * * *", "display": "0 9 * * *"}, "schedule_display": "0 9 * * *",
             "enabled": True, "state": "scheduled", "next_run_at": "2026-12-11T09:00:00+00:00",
             "last_run_at": "2026-12-10T09:00:00+00:00", "last_status": "ok", "deliver": "telegram"},
            {"id": "d4e5f6", "name": "Paused", "prompt": "x", "schedule": {"kind": "interval", "minutes": 30,
                                                                         "display": "every 30m"},
             "enabled": False, "state": "paused", "next_run_at": None, "last_status": "delivery_failed",
             "deliver": None}]
    (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs, "updated_at": "2026-12-10T09:00:00"}))
    listed = client.ok("cron.list")["jobs"]
    assert listed[0] == {"id": "a1b2c3", "name": "Morning brief", "schedule": "0 9 * * *",
                         "prompt": "Summarize the news", "enabled": True,
                         "next_run_at": dt.datetime(2026, 12, 11, 9, tzinfo=dt.UTC).timestamp(),
                         "last_run_at": dt.datetime(2026, 12, 10, 9, tzinfo=dt.UTC).timestamp(),
                         "last_status": "ok", "deliver": "telegram"}
    assert listed[1]["schedule"] == "every 30m" and listed[1]["enabled"] is False
    assert listed[1]["last_status"] == "error" and listed[1]["deliver"] == "local"
    assert client.fails("cron.run", {"id": "a1b2c3"}) == "unsupported"  # no scheduler serves this home


def test_cron_save_delete_and_run_write_mains_jobs_file(client: Client, home: Path) -> None:
    made = client.ok("cron.save", {"id": None, "name": "Brief", "schedule": "0 9 * * *", "prompt": "Summarize"})
    assert (made["name"], made["schedule"], made["prompt"], made["enabled"], made["deliver"]) == \
        ("Brief", "0 9 * * *", "Summarize", True, "local")
    assert made["next_run_at"] is not None
    stored = json.loads((home / "cron" / "jobs.json").read_text())["jobs"]
    assert [job["id"] for job in stored] == [made["id"]] and stored[0]["schedule"]["expr"] == "0 9 * * *"
    assert client.ok("cron.list")["jobs"] == [made]

    changed = client.ok("cron.save", {"id": made["id"], "name": "Evening", "schedule": "every 2h",
                                      "prompt": "Summarize", "enabled": False})
    assert (changed["id"], changed["name"], changed["schedule"], changed["enabled"]) == \
        (made["id"], "Evening", "every 120m", False)
    assert json.loads((home / "cron" / "jobs.json").read_text())["jobs"][0]["state"] == "paused"
    resumed = client.ok("cron.save", {**{k: changed[k] for k in ("id", "name", "prompt", "deliver")},
                                      "schedule": "every 2h", "enabled": True})
    assert resumed["enabled"] is True and resumed["next_run_at"] is not None
    assert client.fails("cron.save", {"id": "nope", "name": "x", "schedule": "every 2h", "prompt": "x"}) == "not_found"
    assert client.fails("cron.save", {"id": None, "name": "x", "schedule": "whenever", "prompt": "x"}) == \
        "invalid_params"

    assert client.fails("cron.run", {"id": made["id"]}) == "unsupported"  # nobody would run it
    (home / "cron" / "ticker_heartbeat").write_text(f"{dt.datetime.now(dt.UTC).timestamp()} {os.getpid()}")
    assert client.ok("cron.run", {"id": made["id"]}) == {"session": None}
    queued = json.loads((home / "cron" / "jobs.json").read_text())["jobs"][0]
    assert queued["manual_run_at"] == queued["next_run_at"]  # due now for the scheduler serving the home
    assert client.fails("cron.run", {"id": "nope"}) == "not_found"

    assert client.ok("cron.delete", {"id": made["id"]}) == {"deleted": True}
    assert client.ok("cron.delete", {"id": made["id"]}) == {"deleted": False}
    assert client.ok("cron.list")["jobs"] == []


def test_kanban_board_reads_a_fresh_board(client: Client, home: Path) -> None:
    assert client.ok("kanban.board") == {"board": "default", "columns": ["triage", "todo", "scheduled", "ready",
                                                                         "running", "blocked", "review", "done"],
                                         "tasks": []}
    statements = [s.strip() for s in (REPO / "contracts/db/kanban.db.sql").read_text().split(";\n") if s.strip()]
    with sqlite3.connect(home / "kanban.db") as db:
        for statement in sorted(statements, key=lambda s: "CREATE TABLE" not in s):
            db.execute(statement)
        db.execute("INSERT INTO tasks (id, title, body, status, priority, created_at) VALUES "
                   "('t1', 'Write tests', 'all of them', 'todo', 1, 100), ('t2', 'Old', NULL, 'archived', 0, 50)")
    db.close()
    board = client.ok("kanban.board", {"board": "default"})
    assert board["tasks"] == [{"id": "t1", "title": "Write tests", "status": "todo", "body": "all of them",
                               "assignee": None, "updated_at": 100.0, "tenant": None, "priority": 1,
                               "created_at": 100, "created_by": None, "started_at": None,
                               "last_heartbeat_at": None, "scheduled_until": None, "worker_pid": None,
                               "run": None, "consecutive_failures": 0, "last_failure_error": None,
                               "block_kind": None, "block_recurrences": 0, "goal": False, "model": None,
                               "comments": 0, "parents": 0, "children": 0, "finished_children": 0,
                               "files": 0, "latest_summary": None, "diagnostic": None}]
    assert client.fails("kanban.board", {"board": "elsewhere"}) == "not_found"
    def move(status: str) -> dict[str, str]:
        return {"board": board["board"], "task": "t1", "status": status}

    for column in ("running", "review", "scheduled", "done", "unknown"):
        assert client.fails("kanban.move", move(column)) == "invalid_params"
    assert client.fails("kanban.move", {**move("ready"), "board": "../board"}) == "invalid_params"
    assert client.fails("kanban.move", {**move("ready"), "task": "absent"}) == "not_found"
    assert client.ok("kanban.move", move("ready"))["status"] == "ready"
    assert client.fails("kanban.move", move("done")) == "conflict"
    assert client.ok("kanban.board")["tasks"][0]["status"] == "ready"
    assert client.ok("kanban.move", move("blocked"))["status"] == "blocked"
    with sqlite3.connect(home / "kanban.db") as db:
        events = db.execute("SELECT kind FROM task_events WHERE task_id='t1' ORDER BY id").fetchall()
    db.close()
    assert events == [("status",), ("completion_blocked_empty_result",), ("blocked",)]


def test_kanban_move_follows_the_displayed_board_across_a_switch(client: Client, home: Path) -> None:
    from hermes.core.units import epoch_seconds
    from hermes.kanban.boards import Boards
    from hermes.store.kanban import open_board
    from hermes.store.kanban_writes import BoardWriter

    boards = Boards.at(home, {})
    boards.write_meta("ops", {"name": "Ops"})
    boards.switch("ops")
    store = open_board(boards.database("ops", explicit=True))
    writer = BoardWriter(store.db)
    now = epoch_seconds(100)
    parent = writer.create("Prepare", now)
    child = writer.create("Deliver", now, parents=[parent])
    store.close()
    board = client.ok("kanban.board")
    assert board["board"] == "ops"
    boards.switch("default")
    move = {"board": board["board"], "task": child, "status": "ready"}
    refused = client.call("kanban.move", move)
    assert refused["error"]["data"]["kind"] == "conflict"
    assert parent in refused["error"]["message"]
    assert client.ok("kanban.move", {**move, "task": parent, "status": "archived"})["status"] == "archived"
    assert client.ok("kanban.board", {"board": "ops"})["tasks"][0]["status"] == "ready"
    assert client.ok("kanban.board")["tasks"] == []
    assert not (home / "kanban.db").exists()
    (boards.directory("ops") / "board.json").write_text('{"archived":true}')
    assert client.fails("kanban.move", {**move, "status": "blocked"}) == "not_found"
    assert not (home / "kanban.db").exists()


def test_files_complete_stays_in_the_typed_directory(client: Client, tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "main.py").write_text("")
    (root / "setup.cfg").write_text("")
    (root / ".env").write_text("")
    complete = lambda prefix: client.ok("files.complete", {"prefix": prefix, "cwd": str(root)})["items"]  # noqa: E731
    assert complete("s") == ["setup.cfg", "src/"]
    assert complete("src/m") == ["src/main.py"]
    assert complete("") == ["setup.cfg", "src/"]
    assert complete(".e") == [".env"]
    assert complete("nowhere/x") == []
    assert complete(f"{root}/sr") == [f"{root}/src/"]
    assert client.fails("files.complete", {"prefix": "x", "cwd": "relative"}) == "invalid_params"


def test_an_uploaded_attachment_can_be_named_by_a_send(client: Client, home: Path, tmp_path: Path) -> None:
    data = base64.b64encode(b"\x89PNG fake").decode()
    attachment = client.ok("attachments.put", {"name": "../shot.png", "mime": "image/png", "data": data})
    assert attachment["name"] == "shot.png" and attachment["size"] == 9 and attachment["mime"] == "image/png"
    assert (home / "attachments" / attachment["id"] / "shot.png").read_bytes() == b"\x89PNG fake"
    source = tmp_path / "notes.txt"
    source.write_text("hello")
    from_path = client.ok("attachments.add_path", {"path": str(source)})
    assert from_path["name"] == "notes.txt" and from_path["mime"] == "text/plain" and from_path["size"] == 5
    receipt = client.ok("turn.send", {"session": "s-new", "request": "r1", "text": "look",
                                      "attachments": [attachment["id"], from_path["id"]],
                                      "create": {"source": "desktop"}})
    assert receipt["status"] == "started" and receipt["request"] == "r1"
    missing = client.call("turn.send", {"session": "s-two", "request": "r2", "text": "x",
                                        "attachments": ["0" * 32], "create": {"source": "desktop"}})
    assert missing["error"]["data"]["kind"] == "not_found"
    assert client.fails("attachments.put", {"name": "a", "mime": "x", "data": "@@@"}) == "invalid_params"


def test_a_recording_becomes_text_through_the_profiles_stt_settings(home: Path) -> None:
    """`voice.transcribe` runs the profile's `stt.*` choice as the gateway's voice notes do (here a
    command provider that prints the recording); nothing is left behind in the home."""
    (home / "config.yaml").write_text("stt:\n  provider: echoer\n  providers:\n    echoer:\n"
                                      "      command: cat {input_path}\n")
    client = Client(home)
    try:
        audio = base64.b64encode(b"  hello from the microphone \n").decode()
        assert client.ok("voice.transcribe", {"audio": audio, "mime": "audio/webm;codecs=opus"}) == {
            "text": "hello from the microphone"}
        assert list((home / "cache" / "voice").iterdir()) == []
        for words, reply, expected in [
            ("the weather is nice", "One more thing, the weather is nice today.", ""),
            ("yes", "Yes.", "yes"),
            ("stop the container", "The weather is nice today.", "stop the container"),
            ("Thanks for watching.", "", ""),
            ("Bye!", "", "Bye!"),
        ]:
            take = base64.b64encode(words.encode()).decode()
            assert client.ok("voice.transcribe", {"audio": take, "mime": "audio/wav", "echo_of": reply}) == {
                "text": expected}
        assert client.fails("voice.transcribe", {"audio": audio, "mime": "text/plain"}) == "invalid_params"
        assert client.fails("voice.transcribe", {"audio": "@@@", "mime": "audio/wav"}) == "invalid_params"
        assert client.fails("voice.transcribe", {"audio": "", "mime": "audio/wav"}) == "invalid_params"
        (home / "config.yaml").write_text("stt:\n  provider: bad\n  providers:\n    bad:\n"
                                          "      command: echo oops >&2; exit 3\n")
        failed = client.call("voice.transcribe", {"audio": audio, "mime": "audio/wav"})
        assert failed["error"]["data"]["kind"] == "internal" and failed["error"]["message"]
    finally:
        client.close()


def test_voice_reads_aloud_in_order_and_recovers_after_provider_failure(home: Path, client: Client) -> None:
    def configure(command: str) -> None:
        (home / "config.yaml").write_text("tts:\n  provider: echoer\n  providers:\n    echoer:\n"
                                          f"      max_text_length: 6\n      command: {command}\n")

    assert client.fails("voice.speak", {"text": " "}) == "invalid_params"
    assert client.fails("voice.speak", {"text": "<think>private</think>"}) == "invalid_params"
    configure("echo PRIVATE-STDERR >&2; exit 1")
    failed = client.call("voice.speak", {"text": "hello"})
    assert failed["error"]["data"]["kind"] == "internal"
    assert "PRIVATE-STDERR" not in str(failed) and str(home) not in str(failed)
    assert list((home / "cache" / "voice").iterdir()) == []

    # A provider can produce WAV bytes despite the configured MP3 extension.
    configure("printf RIFF0000WAVE > {output_path}; cat {input_path} >> {output_path}")
    reply = client.ok("voice.speak", {"text": "<think>private</think> **hello** world!"})
    clips = [reply, *reply["remaining"]]
    assert [clip["mime"] for clip in clips] == ["audio/wav", "audio/wav"]
    assert [base64.b64decode(clip["audio"]) for clip in clips] == [b"RIFF0000WAVEhello", b"RIFF0000WAVEworld!"]
    assert [clip["text"] for clip in clips] == ["hello", "world!"]
    assert "private" not in str(reply)
    assert "world!" not in str(client.events)
    assert list((home / "cache" / "voice").iterdir()) == []


@pytest.mark.parametrize("when", ["before", "between", "after"])
def test_read_aloud_aborts_at_a_profile_handoff(home: Path, client: Client, when: str) -> None:
    import shlex

    folder = home / "profiles_run_elsewhere"
    folder.mkdir()
    command = ("printf RIFF0000WAVE > {output_path}; cat {input_path} >> {output_path}; "
               f"cd {shlex.quote(str(home))} && echo called >> attempts && touch profiles_run_elsewhere/default.json")
    (home / "config.yaml").write_text("tts:\n  provider: echoer\n  providers:\n    echoer:\n"
                                      f"      max_text_length: 6\n      command: {command}\n")
    if when == "before":
        (folder / "default.json").touch()
    text = "hello" if when == "after" else "hello world!"
    response = client.call("voice.speak", {"text": text})
    attempts = home / "attempts"
    assert (attempts.read_text() if attempts.exists() else "") == ("" if when == "before" else "called\n")
    assert response["error"]["data"]["kind"] == "conflict"
    assert "hello" not in str(response) and "audio" not in str(response)


def test_toolset_report_uses_each_open_chats_selection_even_when_empty(home: Path) -> None:
    config = ("model:\n  provider: custom\n  default: local-model\n  api_key: test\n"
              "  base_url: http://127.0.0.1:9/v1\nplatform_toolsets:\n  cli: [web]\n")
    (home / "config.yaml").write_text(config)
    client = Client(home)
    try:
        def marked(key: str | None) -> list[str]:
            result = client.ok("commands.run", {"request": f"read-{key}", "line": "/toolsets", "session": key})
            rows = result["output"].splitlines()
            assert any("Available Toolsets" in line for line in rows)
            return [line.split()[1] for line in rows if line.startswith("  (*) ") and " tools]" in line]

        assert marked(None) == ["web"]
        client.ok("session.info", {"session": "work", "create": {"toolsets": ["todo"]}})
        client.ok("session.info", {"session": "empty", "create": {"toolsets": []}})
        assert marked("work") == ["todo"]
        assert marked("empty") == []
        assert marked(None) == ["web"]
        assert (home / "config.yaml").read_text() == config
    finally:
        client.close()


def test_slash_commands_run_against_the_session_verbs(home: Path) -> None:
    store = SessionStore(open_state(home))
    store.create(SessionRecord(id="s1", source="desktop", model="m", started_at=1000.0, cwd="/", profile_name="default",
                               user_id=None, system_prompt="p", tool_surface="[]", billing_provider="custom",
                               billing_base_url="http://x"),
                 MessageRecord(role="user", content="hello", timestamp=1000.0))
    store.db.close()
    client = Client(home)
    try:
        listed = {c["name"]: c for c in client.ok("commands.list")["commands"]}
        assert listed["new"]["runs"] == "client" and listed["title"]["runs"] == "server"
        titled = client.ok("commands.run", {"request": "q1", "line": "/title Trip plans", "session": "s1"})
        assert titled["output"] == "Session titled **Trip plans**."
        assert client.ok("sessions.get", {"session": "s1"})["title"] == "Trip plans"
        branched = client.ok("commands.run", {"request": "q2", "line": "/branch Alt", "session": "s1"})
        again = client.ok("commands.run", {"request": "q2", "line": "/branch Alt", "session": "s1"})
        assert branched["session"] and branched == again
        assert client.ok("sessions.get", {"session": branched["session"]})["parent"] == "s1"
        assert "/title" in client.ok("commands.run", {"request": "q3", "line": "/help"})["output"]
        unknown = client.ok("commands.run", {"request": "q4", "line": "/nope"})["output"]
        assert unknown.startswith("Unknown command /nope — nothing was sent.")
        assert client.fails("commands.run", {"request": "q5", "line": "/new"}) == "invalid_params"
    finally:
        client.close()


def test_gateway_status_reads_the_state_file(client: Client, home: Path) -> None:
    assert client.ok("gateway.status") == {"running": False, "pid": None, "platforms": []}
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    (home / "gateway_state.json").write_text(json.dumps({
        "pid": dead.pid, "gateway_state": "running", "platforms": {
            "telegram": {"state": "connected"}, "discord": {"state": "disabled"},
            "work:slack": {"state": "connected"}}}))
    status = client.ok("gateway.status")
    assert status["running"] is False and status["pid"] is None
    assert status["platforms"] == [{"name": "discord", "state": "disabled", "detail": ""},
                                   {"name": "telegram", "state": "disconnected", "detail": ""}]


def test_kanban_create_link_edit_comment_and_archive(client: Client, home: Path) -> None:
    (home / "config.yaml").write_text("kanban:\n  default_assignee: deleted-profile\n")
    options = client.ok("kanban.options")
    assert options["assignee"] == "default"
    assert options["workspace"] == "scratch"
    fields = {"title": "Design", "body": "Initial", "priority": 7, "assignee": "Default",
              "model": {"model": "large", "provider": "local"}, "effort": "high"}
    create = {"board": "default", "request": "create-1", "fields": fields, "workspace": "scratch",
              "skills": ["check", "check"], "goal": True}
    assert client.fails("kanban.create", {**create, "directory": str(home)}) == "invalid_params"
    assert client.fails("kanban.create", {**create, "parents": ["absent"]}) == "not_found"
    card = client.ok("kanban.create", create)
    assert card == client.ok("kanban.create", create)
    assert card["status"] == "ready" and card["assignee"] == "default"
    ref = {"board": "default", "task": card["id"]}
    child = client.ok("kanban.create", {**create, "request": "create-2", "parents": [card["id"]],
                                        "fields": {**fields, "title": "Deliver", "assignee": None}})
    assert child["status"] == "todo"
    detail = client.ok("kanban.detail", ref)
    assert detail["fields"] == {**fields, "assignee": "default"}
    assert detail["children"] == [child["id"]]
    assert detail["skills"] == ["check"] and detail["goal"] is True
    assert client.fails("kanban.delete", ref) == "conflict"
    note = client.ok("kanban.comment", {**ref, "body": "Double-check"})
    changed = {**fields, "title": "Inspect", "priority": 8, "assignee": None, "model": None, "effort": "inherit"}
    edit = {**ref, "before": detail["fields"], "fields": changed}
    assert client.ok("kanban.edit", edit)["title"] == "Inspect"
    assert client.fails("kanban.edit", {**edit, "fields": fields}) == "conflict"
    assert client.fails("kanban.edit", {**edit, "fields": {**fields, "effort": "unknown"}}) == "invalid_params"
    latest = client.ok("kanban.detail", ref)
    assert latest["comments"] == [note]
    assert latest["fields"] == changed
    assert [event["kind"] for event in latest["activity"]] == [
        "created", "commented", "assigned", "edited", "reprioritized", "model_override_set", "reasoning_effort_set",
    ]
    client.ok("kanban.move", {**ref, "status": "archived"})
    assert len(client.ok("kanban.board")["tasks"]) == 1
    assert len(client.ok("kanban.board", {"archived": True})["tasks"]) == 2
    assert client.ok("kanban.delete", ref) == {"deleted": True}
    assert client.fails("kanban.detail", ref) == "not_found"
    assert client.ok("kanban.delete", ref) == {"deleted": False}


def test_kanban_board_defaults_never_leak_into_scratch(client: Client, home: Path) -> None:
    from hermes.kanban.boards import Boards

    boards = Boards.at(home, {})
    boards.write_meta("ops", {"default_workdir": str(home)})
    fields = {"title": "Park", "body": "", "priority": 0, "assignee": None, "model": None, "effort": "inherit"}
    create = {"board": "ops", "request": "new", "fields": fields, "workspace": "dir", "start": "triage"}
    assert client.ok("kanban.options", {"board": "ops"})["workspace"] == "dir"
    task = client.ok("kanban.create", create)
    assert task["status"] == "triage"
    assert client.ok("kanban.detail", {"board": "ops", "task": task["id"]})["workspace"] == str(home)
    other = client.ok("kanban.create", {**create, "request": "scratch", "workspace": "scratch"})
    assert client.ok("kanban.detail", {"board": "ops", "task": other["id"]})["workspace"] == "scratch"
    assert not (home / "kanban.db").exists()


def test_kanban_board_lifecycle_and_stale_writers(client: Client, home: Path) -> None:
    assert client.ok("kanban.boards")["current"] == "default"
    original = client.ok("kanban.boards")["boards"][0]
    assert client.fails("kanban.archive_board", {"before": original}) == "invalid_params"
    folder = home / "work"
    folder.mkdir()
    project = client.ok("projects.open", {"cwd": str(folder)})
    create = {"slug": "ops", "name": "On call", "project": project["id"]}
    board = client.ok("kanban.create_board", create)
    assert board == {**create, "directory": str(folder)}
    assert client.fails("kanban.create_board", create) == "conflict"
    assert client.fails("kanban.create_board", {**create, "slug": "../escape"}) == "invalid_params"
    updated = client.ok("kanban.update_board", {"before": board, "name": "Response", "project": None})
    assert updated["slug"] == "ops" and updated["name"] == "Response" and updated["directory"] is None
    assert client.fails("kanban.archive_board", {"before": board}) == "conflict"
    current = home / "kanban" / "current"
    current.write_text("ops\n")
    assert client.ok("kanban.board")["board"] == "ops"
    payload = {"board": "ops", "request": "stale", "workspace": "scratch",
               "fields": {"title": "Task", "body": "", "assignee": None, "priority": 0,
                          "effort": "inherit", "model": None}}
    task = client.ok("kanban.create", payload)
    archive = Path(client.ok("kanban.archive_board", {"before": updated})["destination"])
    assert (archive / "kanban.db").is_file()
    assert not current.exists()
    assert client.ok("kanban.boards") == {"boards": [original], "current": "default"}
    assert client.fails("kanban.create", payload) == "not_found"
    assert client.fails("kanban.board", {"board": "ops"}) == "not_found"
    assert not (home / "kanban" / "boards" / "ops" / "kanban.db").exists()
    client.ok("kanban.create_board", create)
    assert client.ok("kanban.board", {"board": "ops"})["tasks"] == []
    with sqlite3.connect(archive / "kanban.db") as db:
        assert db.execute("SELECT id FROM tasks").fetchall() == [(task["id"],)]
    db.close()


def test_kanban_project_worktree_is_distinct_per_card(client: Client, home: Path) -> None:
    repo = home / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    project = client.ok("projects.open", {"cwd": str(repo)})
    client.ok("kanban.create_board", {"slug": "dev", "name": "Development", "project": project["id"]})
    assert client.ok("kanban.options", {"board": "dev"})["workspace"] == "worktree"
    fields = {"title": "Plan", "body": "", "priority": 0, "assignee": None, "model": None, "effort": "inherit"}
    for key in ("one", "two", "scratch"):
        kind = "scratch" if key == "scratch" else "worktree"
        draft = {"board": "dev", "request": key, "fields": fields, "workspace": kind}
        task = client.ok("kanban.create", draft)
        assert client.ok("kanban.create", draft) == task
        detail = client.ok("kanban.detail", {"board": "dev", "task": task["id"]})
        expected = "scratch" if kind == "scratch" else str(repo / ".worktrees" / task["id"])
        assert detail["workspace"] == expected
    assert not (repo / ".worktrees").exists()


def _desktop_card(client: Client, title: str) -> str:
    fields = {"title": title, "body": "Draft", "priority": 2, "assignee": "default", "model": None,
              "effort": "inherit"}
    return client.ok("kanban.create", {"board": "default", "request": title, "fields": fields,
                                       "workspace": "scratch"})["id"]


def test_kanban_attachments_and_dependencies_are_scoped_to_a_card(client: Client, home: Path) -> None:
    parent = _desktop_card(client, "Parent")
    child = _desktop_card(client, "Child")
    ref = {"board": "default", "task": parent}
    link = {"board": "default", "parent": parent, "child": child, "linked": True}
    assert client.ok("kanban.dependency", link)["status"] == "todo"
    assert client.fails("kanban.dependency", {**link, "parent": child, "child": parent}) == "invalid_params"
    upload = {**ref, "filename": "../sample.bin", "content": base64.b64encode(b"\x00x\xff").decode("ascii")}
    assert client.fails("kanban.attach", {**upload, "content": ".."}) == "invalid_params"
    item = client.ok("kanban.attach", upload)
    assert item["filename"] == "sample.bin" and item["size"] == 3 and "stored_path" not in item
    key = {**ref, "id": item["id"]}
    assert client.ok("kanban.detail", ref)["attachments"] == [item]
    assert client.ok("kanban.download", key) == {"file": item, "content": upload["content"]}
    for method in ("kanban.download", "kanban.detach"):
        assert client.fails(method, {**key, "task": child}) == "not_found"
    client.ok("kanban.comment", {**ref, "body": "See file"})
    cards = {card["id"]: card for card in client.ok("kanban.board")["tasks"]}
    assert cards[parent]["files"] == cards[parent]["comments"] == cards[parent]["children"] == 1
    assert cards[child]["parents"] == 1
    path = home / "kanban" / "attachments" / parent / "sample.bin"
    assert path.read_bytes() == b"\x00x\xff"
    path.unlink()
    victim = home / "elsewhere"
    victim.write_text("private")
    path.symlink_to(victim)
    for method in ("kanban.download", "kanban.detach"):
        assert client.fails(method, key) == "invalid_params"
    assert victim.read_text() == "private"
    path.unlink()
    path.write_bytes(b"\x00x\xff")
    assert client.ok("kanban.detach", key) == {"deleted": True}
    assert not path.exists() and client.ok("kanban.detail", ref)["attachments"] == []
    assert client.ok("kanban.dependency", {**link, "linked": False})["status"] == "ready"


def test_kanban_worker_changes_require_the_displayed_run(client: Client, home: Path) -> None:
    from contextlib import closing

    from hermes.core.ids import task_id
    from hermes.core.units import epoch_seconds
    from hermes.kanban.workers import host_prefix
    from hermes.store.kanban import open_board
    from hermes.store.kanban_workflow import ClaimLock
    from hermes.store.kanban_writes import BoardWriter

    task = _desktop_card(client, "Run")
    ref = {"board": "default", "task": task}
    assert client.ok("kanban.log", ref) == {"text": "", "size_bytes": 0, "exists": False}
    logs = home / "kanban" / "logs"
    logs.mkdir(exist_ok=True)
    (logs / f"{task}.log").write_text("discard" + (" " * 66000) + "ending")
    tail = client.ok("kanban.log", ref)
    assert tail["text"].endswith("ending") and "discard" not in tail["text"] and tail["size_bytes"] == 66013
    with closing(open_board(home / "kanban.db")) as board:
        writer = BoardWriter(board.db)
        assert writer.claim(task_id(task), ClaimLock(host_prefix() + "1234"), epoch_seconds(1))
        detail = client.ok("kanban.detail", ref)
        run = detail["card"]["run"]
        assert run == detail["runs"][0]["id"]
        assert host_prefix() + "1234" not in str(detail)
        assert detail["diagnostics"]
        assert client.fails("kanban.reassign", {**ref, "run": None, "assignee": "other"}) == "conflict"
        assert client.ok("kanban.reclaim", {**ref, "run": run})["status"] == "ready"
        assert writer.claim(task_id(task), ClaimLock("test:2"), epoch_seconds(20))
        assert client.fails("kanban.reclaim", {**ref, "run": run}) == "conflict"
        current = client.ok("kanban.detail", ref)["card"]
        assert current["status"] == "running" and current["run"] != run
        card = client.ok("kanban.reassign", {**ref, "run": current["run"], "assignee": "Other"})
        assert card["assignee"] == "other" and card["status"] == "ready"
    assert client.fails("kanban.plan", {**ref, "decompose": True}) == "conflict"
    assert client.fails("kanban.estimate", {"board": "default", "title": "", "body": ""}) == "invalid_params"
