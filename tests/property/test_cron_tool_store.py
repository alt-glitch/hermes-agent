"""The jobs file the tool shares with the scheduler, `hermes cron` and hand edits: one malformed
record never hides or blocks the others (CRON-4), and a write keeps every entry and key it did
not change, and refuses a file it cannot read instead of saving over it (TS04)."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.cron.tool.manage import cronjob_manage
from hermes.tools.registry.types import ConversationState, ToolContext

HEALTHY = {"id": "healthy00001", "name": "Healthy", "prompt": "Report", "skills": [], "skill": None,
           "schedule": {"kind": "interval", "minutes": 60, "display": "every 60m"}, "schedule_display": "every 60m",
           "repeat": {"times": None, "completed": 0}, "enabled": True, "state": "scheduled", "paused_at": None,
           "paused_reason": None, "next_run_at": "2030-01-01T10:00:00+00:00", "deliver": "local"}
KNOWN = ["id", "name", "prompt", "skills", "skill", "schedule", "schedule_display", "repeat", "enabled", "state",
         "paused_at", "next_run_at", "deliver", "context_from", "last_error", "model", "origin", "attach_to_session",
         "script", "no_agent", "monitor_url", "timezone"]
json_values = st.recursive(st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=8),
                           lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=5), inner,
                                                                                       max_size=3), max_leaves=8)
junk_records = st.dictionaries(st.sampled_from(KNOWN) | st.text(max_size=6), json_values, max_size=8)
junk = st.lists(junk_records.filter(lambda r: r.get("id") != HEALTHY["id"] and r.get("name") != "Healthy")
                | json_values, max_size=5)


def _ctx(home: Path) -> ToolContext:
    environ = {"HOME": str(home), "HERMES_TIMEZONE": "UTC"}
    return ToolContext(home=Home.at(home), cwd=home, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="s", platform="cli", state=ConversationState())


def _call(ctx: ToolContext, **args: Any) -> dict[str, Any]:
    return json.loads(cronjob_manage(args, ctx))


@settings(max_examples=150, deadline=None)
@given(others=junk, healthy_at=st.integers(0, 5))
@example(others=[{"id": "bad", "skills": 5}], healthy_at=0)
@example(others=[{"id": "bad", "skills": True, "schedule": "every 5m"}, 42, None], healthy_at=1)
@example(others=[{"repeat": {"completed": "2", "times": "x"}, "name": 7}], healthy_at=0)
def test_cron4_one_malformed_record_never_blocks_the_others(others: list[Any], healthy_at: int) -> None:
    """CRON-4. A sibling `{"id": "bad", "skills": 5}` made `main`'s `list_jobs` raise TypeError, so
    the healthy job could be neither listed nor edited. Whatever the other entries hold, `list`
    shows the healthy job and pausing it succeeds; the other entries are written back as read."""
    entries = list(others)
    entries.insert(min(healthy_at, len(entries)), HEALTHY)
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        (home / "cron").mkdir()
        (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": entries}))
        ctx = _ctx(home)
        listed = _call(ctx, action="list")
        assert listed["success"] is True
        assert "healthy00001" in [job["job_id"] for job in listed["jobs"]]
        paused = _call(ctx, action="pause", job_id="healthy00001")
        assert paused["success"] is True and paused["job"]["state"] == "paused"
        after = json.loads((home / "cron" / "jobs.json").read_text())["jobs"]
    assert [e for e in after if not (isinstance(e, dict) and e.get("id") == "healthy00001")] == others


steps = st.lists(st.one_of(
    st.tuples(st.just("create"), st.text(alphabet="abcdef", min_size=1, max_size=6)),
    st.tuples(st.just("pause"), st.integers(0, 20)),
    st.tuples(st.just("rename"), st.integers(0, 20), st.text(alphabet="xyz", min_size=1, max_size=4)),
    st.tuples(st.just("remove"), st.integers(0, 20)),
    st.tuples(st.just("hand_key"), st.integers(0, 20), st.text(alphabet="pqrs", min_size=1, max_size=4)),
    st.tuples(st.just("hand_entry"), json_values),
    st.tuples(st.just("corrupt"), st.binary(max_size=12)),
    st.tuples(st.just("repair")),
), max_size=20)


def _file(home: Path) -> dict[str, Any]:
    return json.loads((home / "cron" / "jobs.json").read_text())


@settings(max_examples=120, deadline=None)
@given(script=steps)
@example(script=[("create", "a"), ("hand_key", 0, "note"), ("pause", 0), ("rename", 0, "x")])
@example(script=[("create", "a"), ("corrupt", b"{not json"), ("create", "b"), ("pause", 0), ("repair",),
                 ("create", "c")])
def test_ts04_writes_keep_foreign_entries_and_refuse_an_unreadable_file(script: list[tuple[Any, ...]]) -> None:
    """TS04. Two conversations write through the tool while an operator adds keys and entries by
    hand and corrupts and repairs the file. Every hand-written key and entry survives every tool
    write; while the file is unreadable every write is refused and its bytes stay as they are."""
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        writers = [_ctx(home), _ctx(home)]
        (home / "cron").mkdir()
        path = home / "cron" / "jobs.json"
        path.write_text(json.dumps({"jobs": [], "operator": {"keep": True}}))
        foreign_keys: dict[str, dict[str, Any]] = {}   # job id -> keys added by hand
        foreign_entries: list[Any] = []
        good: bytes | None = None                      # the file's bytes before it was corrupted
        for n, step in enumerate(script):
            ids = [e["id"] for e in _file(home)["jobs"] if isinstance(e, dict) and "id" in e] if good is None else []
            writer = writers[n % 2]
            match step:
                case ("create", prompt):
                    answer = _call(writer, action="create", schedule="every 1h", prompt=prompt)
                    assert answer["success"] is (good is None), answer
                case ("pause" | "remove" | "rename", k, *rest) if ids or good is not None:
                    job_id = ids[k % len(ids)] if ids else "whatever"
                    args = {"name": rest[0]} if rest else {}
                    verb = {"rename": "update"}.get(step[0], step[0])
                    answer = _call(writer, action=verb, job_id=job_id, **args)
                    assert answer["success"] is (good is None), answer
                    if step[0] == "remove" and good is None:
                        foreign_keys.pop(job_id, None)
                case ("hand_key", k, key) if ids and good is None:
                    data = _file(home)
                    record = next(e for e in data["jobs"] if isinstance(e, dict) and e.get("id") == ids[k % len(ids)])
                    record[f"x_{key}"] = n
                    foreign_keys.setdefault(record["id"], {})[f"x_{key}"] = n
                    path.write_text(json.dumps(data))
                case ("hand_entry", value) if good is None and not (isinstance(value, dict) and "id" in value):
                    data = _file(home)
                    data["jobs"].append(value)
                    foreign_entries.append(value)
                    path.write_text(json.dumps(data))
                case ("corrupt", raw) if good is None:
                    good = path.read_bytes()
                    path.write_bytes(b"\x00" + raw)
                case ("repair",) if good is not None:
                    path.write_bytes(good)
                    good = None
            if good is not None:
                assert path.read_bytes()[:1] == b"\x00"
                continue
            data = _file(home)
            assert data["operator"] == {"keep": True}
            records = {e["id"]: e for e in data["jobs"] if isinstance(e, dict) and "id" in e}
            for job_id, keys in foreign_keys.items():
                assert {k: records[job_id].get(k) for k in keys} == keys
            assert [e for e in data["jobs"] if not (isinstance(e, dict) and "id" in e)] == foreign_entries
