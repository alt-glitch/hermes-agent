"""`hermes sessions repair-profiles` names and settles state crossed between profiles, as `main` does.

`main` (`hermes_cli/sessions_repair_profiles.py`, `persistence/sqlite/admin/profile_repair.py`) scans the root's and
every live named profile's `state.db` plus the root's `gateway_voice_mode.json` and `sessions/sessions.json`. `main`
writes a root with two profiles (`acme`, `beta`) through its own code and crosses them the way its tests do: a
mislabelled row, strays in the wrong store (a parent with its child, one whose title the target already holds, one
with admission history and the child linked to it), a legacy `agent:main:` row and a local one with a receipt and
routing rows in two scopes, a row an older rekey renamed while its receipt stayed on `agent:main:`, a ghost
namespace (row, routing row, mirror entry), a parent crossing namespaces, a beta routing row in beta's store, a
profile-less topic binding and voice-mode entry. Both trees on their own copies: the report, `--json`, `--apply`
with nobody to answer or declined, `--apply --yes` (then the report again), `--legacy-main rekey` and `move`, and the
root's gateway set to multiplex: the same lines, exit code, rows of every store and JSON files. Skipped without
`HERMES_MAIN`.
"""

import json
import re
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main
from test_cli_repl_vs_main import stop_daemons
from tests.differential.baseline import requires_baseline, run_baseline

pytestmark = [requires_main, requires_baseline]

NEW = Path(sys.executable).with_name("hermes")
WRITE = r"""
import json, os, sys
from pathlib import Path
root = Path(json.load(sys.stdin))
os.environ["HOME"] = str(root.parent)
Path.home = staticmethod(lambda: root.parent)
from hermes_cli.profiles import create_profile
for name in ("acme", "beta"):
    create_profile(name, no_alias=True, no_skills=True)
from persistence_assembly import open_persistence, profile_scope
from tests.fixtures.storage_holder import api_binding_key, policy_key
from tests.fixtures.storage_seed import seed_messages, seed_session

homes = {"default": root, "acme": root / "profiles" / "acme", "beta": root / "profiles" / "beta"}
stores = {name: open_persistence(profile_scope(home=home)) for name, home in homes.items()}
root_s, acme, beta = stores["default"], stores["acme"], stores["beta"]
scope = str((root / "sessions").resolve())

def session(store, sid, key, *, profile, parent=None, messages=2, source="telegram", origin=None, title=None):
    seed_session(store, sid, source, session_key=key, chat_id=key.rsplit(":", 1)[-1], chat_type="dm",
                 profile_name=profile, parent_session_id=parent, system_prompt="sys", origin_json=origin, title=title)
    for i in range(messages):
        seed_messages(store, sid, {"role": "user" if i % 2 == 0 else "assistant", "content": f"{sid} m{i}"})

def local(chat, profile="default"):
    return json.dumps({"platform": "local", "chat_id": chat, "user_id": chat, "profile": profile})

def receipt(sid, route, chat):
    return json.dumps({"session_id": sid, "route": route, "entry": {"session_id": sid, "session_key": route,
                       "origin": json.loads(local(chat))}, "policy": {"source": "local"}})

ROOT_KEY, ACME_KEY = "agent:main:telegram:dm:100", "agent:acme:telegram:dm:200"
BETA_KEY, GHOST_KEY = "agent:beta:telegram:dm:300", "agent:ghost:telegram:dm:400"
session(root_s, "ok-root", ROOT_KEY, profile="default")
session(acme, "ok-acme", ACME_KEY, profile="acme", title="Weekly plan")
root_s.routing.upsert_routing_entry(ACME_KEY, json.dumps({"session_key": ACME_KEY, "session_id": "ok-acme"}),
                                    routing_scope=scope)
session(acme, "mislabelled", "agent:acme:telegram:dm:201", profile="default")
session(root_s, "stray-parent", "agent:acme:telegram:dm:202", profile="acme", messages=3)
session(root_s, "stray-child", "agent:acme:telegram:dm:202", profile="acme", parent="stray-parent")
session(root_s, "stray-titled", "agent:acme:telegram:dm:205", profile="acme", title="Weekly plan")
session(root_s, "led", "agent:acme:telegram:dm:230", profile="acme")
session(root_s, "led-kid", "agent:acme:telegram:dm:230", profile="acme", parent="led")
session(acme, "legacy-main", "agent:main:telegram:dm:203", profile="default")
legacy = "agent:main:local:dm:legacy-local"
session(acme, "legacy-local", legacy, profile="default", source="local", origin=local("legacy-local"))
acme.state_meta.set(policy_key("legacy-local"), receipt("legacy-local", legacy, "legacy-local"))
for each in ("", "standalone-scope"):
    acme.routing.upsert_routing_entry(legacy, json.dumps(json.loads(receipt("legacy-local", legacy, "legacy-local"))
                                                         ["entry"]), routing_scope=each)
session(acme, "old-repaired", "agent:acme:local:dm:old-repaired", profile="acme", source="local",
        origin=local("old-repaired"))
acme.state_meta.set(policy_key("old-repaired"), receipt("old-repaired", "agent:main:local:dm:old-repaired",
                                                        "old-repaired"))
session(root_s, "ghost", GHOST_KEY, profile="ghost")
session(beta, "beta-parent", BETA_KEY, profile="beta")
session(beta, "acme-in-beta", "agent:acme:telegram:dm:204", profile="acme")
session(beta, "beta-child", "agent:beta:telegram:dm:301", profile="beta", parent="acme-in-beta")
beta.routing.upsert_routing_entry(BETA_KEY, json.dumps({"session_key": BETA_KEY, "session_id": "beta-parent"}),
                                  routing_scope=scope)
root_s.routing.upsert_routing_entry(GHOST_KEY, json.dumps({"session_key": GHOST_KEY, "session_id": "ghost"}),
                                    routing_scope=scope)
acme.routing.bind_topic(chat_id="200", thread_id="7", user_id="200", session_key=ACME_KEY, session_id="ok-acme",
                        profile_name="default")
for store in stores.values():
    store.close()
import sqlite3
conn = sqlite3.connect(root / "state.db")
conn.execute("INSERT INTO session_admissions(admission_id,request_id,principal_id,target_session_id,lineage_json,"
             "payload_json,payload_digest,intent,status,outcome,owner_epoch,generation) "
             "VALUES('adm-led','req-led','p','led','[]','{}','d','queue','terminal','completed',1,1)")
conn.commit()
conn.close()
(root / "gateway_voice_mode.json").write_text(json.dumps({"telegram:200": "all", "telegram:100": "voice_only"}))
(root / "sessions" / "sessions.json").write_text(json.dumps({
    "_README": "x", GHOST_KEY: {"session_key": GHOST_KEY, "session_id": "ghost"},
    ROOT_KEY: {"session_key": ROOT_KEY, "session_id": "ok-root"}}))
print("{}")
"""
CASES = {
    "report": [(["sessions", "repair-profiles"], None)],
    "json": [(["sessions", "repair-profiles", "--json"], None)],
    "apply unanswered": [(["sessions", "repair-profiles", "--apply"], None)],
    "apply declined": [(["sessions", "repair-profiles", "--apply"], "n\n")],
    "apply": [(["sessions", "repair-profiles", "--apply", "--yes"], None),
              (["sessions", "repair-profiles", "--json"], None)],
    "rekey": [(["sessions", "repair-profiles", "--apply", "--legacy-main", "rekey", "--json"], None),
              (["sessions", "repair-profiles"], None)],
    "move": [(["sessions", "repair-profiles", "--apply", "--yes", "--legacy-main", "move"], None),
             (["sessions", "repair-profiles", "--json"], None)],
    # The operator turned multiplexing on: beta's routing row in beta's store is a stray of the root's index.
    "multiplexed": [(["sessions", "repair-profiles", "--json"], None),
                    (["sessions", "repair-profiles", "--apply", "--yes"], None)],
}
KINDS = {"mislabelled", "wrong_store", "legacy_main", "stale_receipt", "unclaimed_namespace", "crossed_parent",
         "routing_stray", "routing_unclaimed", "topic_profile_less", "voice_profile_less", "sessions_json_unclaimed"}
_SNAPSHOT = re.compile(r"\d{8}-\d{6}-repair-profiles(-\d+)?")


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("main-profiles") / "root"
    base.mkdir()
    run_baseline(WRITE, str(base), home=str(base))
    return base


def _run(side: str, home: Path, argv: list[str], answer: str | None) -> tuple[int, str, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "NO_COLOR": "1", "TERM": "dumb",
           "HERMES_NO_UPDATE_CHECK": "1"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(home))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home))
    done = subprocess.run(command, capture_output=True, text=True, env=env, cwd=home, timeout=300, input=answer,
                          stdin=None if answer is not None else subprocess.DEVNULL)
    if side == "main":
        stop_daemons(home)
    clean = lambda text: _SNAPSHOT.sub("<snapshot>", text.replace(str(home.resolve()), "<root>"))  # noqa: E731
    # This tree brings a store `main` wrote up to its own schema when it opens it for writing, and says so once.
    said = [line for line in done.stderr.splitlines() if not line.startswith("Upgraded state.db")]
    return done.returncode, clean(done.stdout), clean(said[-1] if said else "")


def _tables(path: Path) -> dict[str, list[str]]:
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name IN"
                                            " ('sessions', 'messages', 'gateway_routing', 'state_meta',"
                                            " 'telegram_dm_topic_bindings', 'session_model_usage')")]
        columns = {"sessions": "id, session_key, profile_name, parent_session_id, title, origin_json, message_count",
                   "messages": "session_id, role, content", "gateway_routing": "scope, session_key, entry_json",
                   "state_meta": "key, value", "telegram_dm_topic_bindings": "chat_id, thread_id, profile_name",
                   "session_model_usage": "session_id, model"}
        # Of state_meta, the receipts: the rest is each tree's own bookkeeping (upgrade steps, list revisions).
        where = {"state_meta": " WHERE key LIKE 'gateway.%'"}
        return {t: sorted(map(repr, conn.execute(f"SELECT {columns[t]} FROM {t}{where.get(t, '')}"))) for t in names}


def _state(root: Path) -> dict[str, object]:
    stores = {"default": root, **{p.name: p for p in sorted((root / "profiles").iterdir()) if p.is_dir()}}
    files = {name: json.loads((root / name).read_text(encoding="utf-8-sig"))
             for name in ("gateway_voice_mode.json", "sessions/sessions.json")}
    return {"stores": {n: _tables(h / "state.db") for n, h in stores.items() if (h / "state.db").exists()},
            "files": files, "snapshots": sorted(n for n, h in stores.items() if (h / "state-snapshots").is_dir())}


@pytest.mark.parametrize("case", CASES)
def test_repair_profiles_as_main(written: Path, tmp_path: Path, case: str) -> None:
    roots = {side: tmp_path / side / "root" for side in ("main", "new")}
    for root in roots.values():
        root.parent.mkdir(parents=True)
        shutil.copytree(written, root, ignore=shutil.ignore_patterns("*.sock", "state-snapshots"))
        if case == "multiplexed":
            with (root / "config.yaml").open("a", encoding="utf-8") as config:
                config.write("\ngateway:\n  multiplex_profiles: true\n")
    for argv, answer in CASES[case]:
        said = {side: _run(side, root, argv, answer) for side, root in roots.items()}
        assert said["new"] == said["main"], (argv, said)
        if "--json" in argv and case in ("json", "multiplexed"):  # the fixture crosses every kind
            found = json.loads(said["new"][1])["findings"]
            assert {f["kind"] for f in found} == KINDS
            # beta's own row in beta's store is a stray only once the root's gateway serves every profile
            beta = [f for f in found if f["kind"] == "routing_stray" and f["subject"].startswith("agent:beta:")]
            assert bool(beta) == (case == "multiplexed")
    assert _state(roots["new"]) == _state(roots["main"])
