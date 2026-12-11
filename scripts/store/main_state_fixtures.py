#!/usr/bin/env python3
"""Build a `state.db` at each schema version `main` ever shipped, written by that version's own code.

    scripts/store/main_state_fixtures.py OUT_DIR [LABEL ...]

For each version (the table below: the commit that introduced the bump, research in
`_refs/tmp/core3/schema-history.md`), the commit's Python files are extracted with `git archive` from the
frozen `main` checkout (`HERMES_MAIN`, default `_refs/hermes-baseline`) into a scratch tree, and `main`'s
interpreter (`MAIN_PYTHON`) runs that tree's own store code to create `OUT_DIR/<label>/state.db` and fill
it. The fill goes through the version's API for sessions and messages, then sets, with plain SQL and
only where the column exists at that version, what that API cannot express in a few lines: compression
chains, delegate children, subagent and handoff rows, inline prompts, usage totals, gateway keys. A
`sessions/sessions.json` beside it feeds the v18 backfill. Nothing is written outside OUT_DIR.

Labels: `v1`..`v35` (no `v3`: it never existed), `v31rt` (v0.22.1, with the runtime tables), `v31rel`
(v0.22.2), `v33p` (the first v33 of the persistence package). Default: all.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REFS = Path("/home/dev/workspaces/_refs")
MAIN = Path(os.environ.get("HERMES_MAIN", REFS / "hermes-baseline"))
MAIN_PYTHON = os.environ.get("MAIN_PYTHON", str(
    REFS / "baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/python"))

# label -> (commit, era): "legacy" is hermes_state.SessionDB, "persistence" the persistence package.
VERSIONS: dict[str, tuple[str, str]] = {
    "v1": ("440c244cac", "legacy"), "v2": ("b33ed9176f", "legacy"), "v4": ("60b6abefd9", "legacy"),
    "v5": ("d417ba2a48", "legacy"), "v6": ("42fec19151", "legacy"), "v7": ("a7d78d3bfd", "legacy"),
    "v8": ("5fb143169b", "legacy"), "v9": ("81e01f6ee9", "legacy"), "v10": ("1fa76607c0", "legacy"),
    "v11": ("8d76d69d48", "legacy"), "v12": ("31a0100104", "legacy"), "v13": ("4a91e36495", "legacy"),
    "v14": ("a30480bd2b", "legacy"), "v15": ("ed81cfe3de", "legacy"), "v16": ("d62979a6f3", "legacy"),
    "v17": ("86e64900b9", "legacy"), "v18": ("747386ecfa", "legacy"), "v19": ("94205a1139", "legacy"),
    "v20": ("cb7f6bbb2e", "legacy"), "v21": ("d0e9a42cec", "legacy"), "v22": ("eb6aa03609", "legacy"),
    "v23": ("9acc4b47f5", "legacy"), "v24": ("53a5983af0", "legacy"), "v25": ("7d066c3c56", "legacy"),
    "v26": ("e89532d97e", "legacy"), "v27": ("238b6c1ab9", "legacy"), "v28": ("8e4366d358", "legacy"),
    "v29": ("ea65fcd980", "legacy"), "v30": ("2b55ded1ac", "legacy"), "v31": ("751d8526e3", "legacy"),
    "v31rt": ("297552a9d6", "legacy"), "v31rel": ("d923a5eb48", "legacy"), "v32": ("1eda335ae0", "legacy"),
    "v33": ("f483ce2667", "legacy"), "v33p": ("37b3e405a1", "persistence"), "v34": ("4f0214f1d4", "persistence"),
    "v35": ("2af1ff268e", "persistence"),
}

# Run by `main`'s interpreter inside the extracted tree: argv = tree, db path, era.
INNER = r'''
import inspect, io, json, sqlite3, sys, types
from pathlib import Path

tree, db_path, era = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, tree)


def _no_installed_main():
    """The interpreter's venv has `main` HEAD installed editable: its finder would serve any module this
    commit lacks from HEAD. Drop it, so every import comes from the extracted tree or a third-party package."""
    roots = set()
    for finder in list(sys.meta_path):
        mod = getattr(finder, "__module__", "") or ""
        if mod.startswith("__editable__"):
            roots |= {str(Path(p).parent) for p in getattr(sys.modules.get(mod), "MAPPING", {}).values()}
            sys.meta_path.remove(finder)
    sys.path_hooks[:] = [h for h in sys.path_hooks if "__editable__" not in repr(h)]
    sys.path[:] = [p for p in sys.path if "__editable__" not in p]
    sys.path_importer_cache.clear()
    return roots


EDITABLE_ROOTS = _no_installed_main()


def _yaml_stand_in():
    """v27..v30 import hermes_cli.config, which imports PyYAML; main's environment has ruamel only."""
    try:
        import yaml  # noqa: F401
        return
    except ImportError:
        pass
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError
    mod = types.ModuleType("yaml")
    def safe_load(stream):
        return YAML(typ="safe", pure=True).load(stream)
    def safe_dump(data, stream=None, **kw):
        y = YAML(typ="safe", pure=True)
        y.default_flow_style = kw.get("default_flow_style", False)
        if stream is None:
            buf = io.StringIO(); y.dump(data, buf); return buf.getvalue()
        y.dump(data, stream)
    for name in ("SafeLoader", "Loader", "FullLoader", "SafeDumper", "Dumper"):
        setattr(mod, name, type(name, (), {}))
    mod.safe_load, mod.load, mod.full_load = safe_load, (lambda s, Loader=None: safe_load(s)), safe_load
    mod.safe_dump, mod.dump, mod.YAMLError = safe_dump, (lambda d, s=None, Dumper=None, **kw: safe_dump(d, s, **kw)), YAMLError
    sys.modules["yaml"] = mod


_yaml_stand_in()

SESSIONS = [  # id, source
    ("chat-a", "cli"), ("chat-a2", "cli"), ("chat-a3", "cli"), ("branch-b", "cli"), ("chat-c", "cli"),
    ("sub-d", "cli"), ("orphan-o", "cli"), ("sub-s", "subagent"), ("hand-h", "cli"), ("seg-w1", "subagent"),
    ("seg-w2", "subagent"), ("tg-1", "telegram"), ("cron-1", "cron"), ("prompt-p", "cli"), ("dup-1", "cli"),
    ("dup-2", "cli"), ("reset-r", "telegram"),
]
MESSAGES = {  # id -> [(role, content, tool_name, tool_calls, tool_call_id)]
    "chat-a": [("user", "how do I list files", None, None, None),
               ("assistant", "", None, [{"id": "c1", "type": "function", "function": {"name": "terminal",
                "arguments": "{\"command\": \"ls\"}"}}], None),
               ("tool", "a.txt\nb.txt été 日本", "terminal", None, "c1"),
               ("assistant", "There are two files: a.txt and b.txt.", None, None, None)],
    "chat-a2": [("user", "[CONTEXT SUMMARY]: we listed files", None, None, None),
                ("assistant", "continuing after compression", None, None, None)],
    "chat-a3": [("user", "third segment question zebra", None, None, None),
                ("assistant", "third segment answer", None, None, None)],
    "branch-b": [("user", "a branched question", None, None, None)],
    "chat-c": [("user", "please delegate this", None, None, None), ("assistant", "delegated", None, None, None)],
    "sub-d": [("user", "child task", None, None, None), ("assistant", "child done", None, None, None)],
    "orphan-o": [("user", "orphan run", None, None, None), ("tool", "tool output", "terminal", None, "x1")],
    "sub-s": [("user", "subagent goal", None, None, None)],
    "hand-h": [("user", "handed off chat", None, None, None)],
    "seg-w1": [("user", "worker first segment", None, None, None)],
    "seg-w2": [("user", "worker second segment", None, None, None)],
    "tg-1": [("user", "hello from telegram", None, None, None), ("assistant", "hi telegram", None, None, None)],
    "cron-1": [("user", "cron tick report", None, None, None), ("assistant", "report body quokka", None, None, None)],
    "prompt-p": [("user", "with an inline prompt", None, None, None)],
    "dup-1": [("user", "first dup", None, None, None)],
    "dup-2": [("user", "second dup", None, None, None)],
    "reset-r": [("user", "after /new", None, None, None)],
}
# Columns set with SQL after the API wrote the rows, where the column exists at this version.
PATCH = {
    "chat-a": {"end_reason": "compression", "ended_at": 1000.5, "input_tokens": 120, "output_tokens": 40,
               "title": "Listing files", "model_config": "{\"temperature\": 0.2}"},
    "chat-a2": {"parent_session_id": "chat-a", "end_reason": "compression", "ended_at": 1002.5,
                "model_config": "{\"temperature\": 0.2}"},
    "chat-a3": {"parent_session_id": "chat-a2"},
    "branch-b": {"parent_session_id": "chat-a", "model_config": "{\"_branched_from\": \"chat-a\"}"},
    "chat-c": {"end_reason": "user_exit", "ended_at": 1003.0},
    "sub-d": {"parent_session_id": "chat-c"},
    "sub-s": {"parent_session_id": "chat-c", "created_source": "subagent"},
    "hand-h": {"created_source": "subagent", "handoff_state": "completed"},
    "seg-w1": {"parent_session_id": "chat-c", "created_source": "subagent",
               "model_config": "{\"_delegate_from\": \"chat-a\", \"_subagent_id\": \"w-1\"}"},
    "seg-w2": {"parent_session_id": "seg-w1", "created_source": "subagent",
               "model_config": "{\"_delegate_from\": \"chat-a\", \"_subagent_id\": \"w-2\"}"},
    "tg-1": {"session_key": "agent:main:telegram:dm:42", "chat_id": "42", "chat_type": "dm", "user_id": "42"},
    "cron-1": {"title": "nightly report"},
    "dup-1": {"title": "Same title"},
    "dup-2": {"title": "Same title"},
    "reset-r": {"parent_session_id": "tg-1", "session_key": "agent:main:telegram:dm:42",
                "model_config": "{\"_reset_from\": \"tg-1\", \"_delegate_from\": \"tg-1\"}"},
}
PROMPT = "You are Hermes. This prompt was stored inline before v25."

if era == "legacy":
    import hermes_state
    db = hermes_state.SessionDB(db_path=db_path)
    create = inspect.signature(db.create_session).parameters
    append = inspect.signature(db.append_message).parameters
    for sid, source in SESSIONS:
        kwargs = {"model": "fixture-model"}
        if sid == "prompt-p" and "system_prompt" in create:
            kwargs["system_prompt"] = PROMPT
        db.create_session(session_id=sid, source=source, **kwargs)
        for role, content, tool_name, tool_calls, call_id in MESSAGES[sid]:
            extra = {k: v for k, v in (("tool_name", tool_name), ("tool_calls", tool_calls),
                                       ("tool_call_id", call_id)) if v is not None and k in append}
            db.append_message(sid, role=role, content=content, **extra)
    db.close()
else:
    from persistence import ProfileScope
    from persistence.conversation.messages import NewMessage
    from persistence.conversation.sessions import NewSession
    from persistence.sqlite import SQLiteBackend, _registry
    profile = db_path.parent
    scope = ProfileScope(profile_dir=profile, name=profile.name)
    backend = SQLiteBackend({scope.hermes_home_key: db_path})
    try:
        store = backend.open(scope)
        for sid, source in SESSIONS:
            store.sessions.create(NewSession(session_id=sid, source=source, model="fixture-model",
                                             system_prompt=PROMPT if sid == "prompt-p" else None))
            for role, content, tool_name, tool_calls, call_id in MESSAGES[sid]:
                store.messages.append(sid, NewMessage(role, content, tool_calls=tuple(tool_calls or ()),
                                                      tool_name=tool_name, tool_call_id=call_id))
    finally:
        backend.close()
        _registry.close_all()

conn = sqlite3.connect(db_path, isolation_level=None)
columns = {r[1] for r in conn.execute("PRAGMA table_info(sessions)")}
has_title_index = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'idx_sessions_title_unique'").fetchone()
for i, (sid, _source) in enumerate(SESSIONS):
    patch = dict(PATCH.get(sid, {}))
    if has_title_index and sid == "dup-2":
        patch.pop("title", None)  # the unique index refuses a duplicate from v4 on
    patch["started_at"] = 1000.0 + i
    sets = {k: v for k, v in patch.items() if k in columns}
    if sets:
        conn.execute(f"UPDATE sessions SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
                     (*sets.values(), sid))
conn.execute("UPDATE messages SET timestamp = 1000.0 + id * 0.25")
leaked = [m.__file__ for m in list(sys.modules.values())
          if getattr(m, "__file__", None) and any(m.__file__.startswith(r) for r in EDITABLE_ROOTS)]
if leaked:
    raise SystemExit(f"modules loaded from main's installed HEAD, not this commit: {leaked[:5]}")
version = conn.execute("SELECT version FROM schema_version").fetchone()
counts = [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("sessions", "messages")]
conn.close()
print(json.dumps({"version": version[0] if version else None, "sessions": counts[0], "messages": counts[1]}))
'''

SESSIONS_JSON = {
    "agent:main:telegram:dm:42": {
        "session_key": "agent:main:telegram:dm:42", "session_id": "tg-1", "chat_type": "dm",
        "display_name": "Ada (Telegram)", "memory_flushed": True,
        "origin": {"platform": "telegram", "chat_id": "42", "chat_type": "dm", "user_id": "42"},
    },
    "_meta": {"version": 1},
}


def build(label: str, out: Path) -> dict:
    commit, era = VERSIONS[label]
    target = out / label
    shutil.rmtree(target, ignore_errors=True)
    (target / "sessions").mkdir(parents=True)
    (target / "sessions" / "sessions.json").write_text(json.dumps(SESSIONS_JSON, indent=2))
    with tempfile.TemporaryDirectory(prefix=f"mainstate-{label}-") as scratch:
        tree, home = Path(scratch) / "tree", Path(scratch) / "home"
        tree.mkdir()
        home.mkdir()
        archive = subprocess.run(["git", "-C", str(MAIN), "archive", commit, "--", "*.py"],
                                 check=True, capture_output=True).stdout
        subprocess.run(["tar", "-x", "-C", str(tree)], input=archive, check=True)
        inner = Path(scratch) / "fill.py"
        inner.write_text(INNER)
        env = {"HERMES_HOME": str(home), "HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        done = subprocess.run([MAIN_PYTHON, "-I", str(inner), str(tree), str(target / "state.db"), era],
                              cwd=home, env=env, capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise RuntimeError(f"{label} ({commit}): {done.stderr[-2000:]}")
    for leftover in target.glob("state.db.*.lock"):
        leftover.unlink()
    result = json.loads(done.stdout.strip().splitlines()[-1])
    (target / "fixture.json").write_text(json.dumps({"label": label, "commit": commit, "era": era, **result}))
    return result


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    out = Path(argv[0]).resolve()
    labels = argv[1:] or list(VERSIONS)
    out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for label in labels:
        try:
            print(label, build(label, out), flush=True)
        except Exception as error:  # report every version, then fail
            failed += 1
            print(label, "FAILED", error, flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
