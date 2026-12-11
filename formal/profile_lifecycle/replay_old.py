"""Replay ProfileLifecycleOld's two counterexamples on the real baseline code (770108ef16).

Run through the baseline runner so HERMES_HOME is a fresh scratch dir:
  BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/profile_lifecycle/home-$RANDOM \
    /home/dev/workspaces/_refs/b.sh <baseline venv>/bin/python formal/profile_lifecycle/replay_old.py

Real code only: hermes_cli.profiles.create_profile / delete_profile, the hermes_constants
audit hook and mkdir_under_hermes_home, hermes_scope.push_state (how a multiplexed process
binds a profile home), agent.curator._reports_root (a raw writer) and the memory tool's
MemoryStore (a guarded writer). The one patch is a wrapper around
hermes_cli.profiles_initialization.publish_staging that runs the writer's step just before
the real publish: that is the point where the TLC trace interleaves the writer with create.
"""
import contextvars
import os
import sys
from pathlib import Path

home_root = Path(os.environ["HERMES_HOME"])
home_root.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(home_root / "_userhome")  # wrapper scripts and ~ lookups stay in scratch
Path(os.environ["HOME"]).mkdir(exist_ok=True)

import hermes_scope  # noqa: E402
from hermes_cli import profiles, profiles_initialization  # noqa: E402
from hermes_constants import named_profile_is_live, profile_tombstone_path  # noqa: E402

step_no = 0


def step(text: str) -> None:
    """Numbered like the TLC trace; written to the real stdout because create/delete run quieted."""
    global step_no
    step_no += 1
    print(f"  {step_no}. {text}", file=sys.__stdout__, flush=True)


def tomb_state(home: Path) -> str:
    t = profile_tombstone_path(home)
    return t.read_bytes().decode().strip() if t.exists() else "none"


def tree(home: Path) -> list[str]:
    if not home.exists():
        return []
    return sorted(str(p.relative_to(home)) for p in home.rglob("*") if p.is_file())


def bind_writer(home: Path) -> contextvars.Context:
    """A long-lived writer (a turn in the Desktop serve process, say) binds the live home."""
    ctx = contextvars.copy_context()
    ctx.run(hermes_scope.push_state, home=str(home))
    return ctx


def quiet(fn, *args, **kwargs):
    """delete/create print progress lines; keep them out of the replay transcript."""
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


def replay_resurrection() -> bool:
    name = "pp-resurrect"
    print(f"NoResurrection (profile '{name}'):")
    home = quiet(profiles.create_profile, name, no_alias=True)
    step(f"create_profile('{name}') clears the tombstone and publishes {home} (live={named_profile_is_live(home)})")
    writer = bind_writer(home)
    step("a writer binds the live home: hermes_scope.push_state(home=profiles/" + name + ")")
    quiet(profiles.delete_profile, name, yes=True)
    step(f"delete_profile('{name}') tombstones, rmtrees, records the delete: home exists={home.exists()}, tombstone={tomb_state(home)}")

    real_publish = profiles_initialization.publish_staging
    seen = {}

    def publish_after_writer(staging, profile_dir, exists_error):
        seen["tomb_before_writer"] = tomb_state(home)
        step(f"create_profile('{name}') cleared the tombstone (now {seen['tomb_before_writer']}) and is staging the new tree")
        from agent.curator import _reports_root
        reports = writer.run(_reports_root)
        (reports / "run.json").write_text('{"from": "the deleted life"}')
        seen["exists_before_publish"] = home.exists()
        seen["tree"] = tree(home)
        step(f"the writer's agent.curator._reports_root() mkdirs {reports.relative_to(home_root)} and writes run.json: "
             f"home exists={home.exists()} before create published, holding {seen['tree']}")
        return real_publish(staging, profile_dir, exists_error)

    profiles_initialization.publish_staging = publish_after_writer
    try:
        quiet(profiles.create_profile, name, no_alias=True)
        publish_result = "published"
    except Exception as exc:  # the loser of a non-empty destination
        publish_result = f"{type(exc).__name__}: {exc}"
    finally:
        profiles_initialization.publish_staging = real_publish
    step(f"create_profile's publish: {publish_result}")
    print(f"     after: home exists={home.exists()}, files={tree(home)}, tombstone={tomb_state(home)}, "
          f"live={named_profile_is_live(home)}")
    try:
        quiet(profiles.create_profile, name, no_alias=True)
        retry = "created"
    except Exception as exc:
        retry = f"{type(exc).__name__}: {exc}"
    print(f"     a retried `hermes profile create {name}`: {retry}")
    return bool(seen.get("exists_before_publish"))


def replay_stale_write() -> bool:
    global step_no
    step_no = 0
    name = "pp-stalewrite"
    print(f"NoStaleWrite (profile '{name}'):")
    from tools.memory_tool import load_on_disk_store

    def remember(text):
        store = load_on_disk_store()
        return store.add("memory", text)

    home = quiet(profiles.create_profile, name, no_alias=True)
    step(f"create_profile('{name}') publishes life 1 at {home}")
    writer = bind_writer(home)
    step("a writer binds the live home: hermes_scope.push_state(home=profiles/" + name + ")")
    quiet(profiles.delete_profile, name, yes=True)
    step(f"delete_profile('{name}'): home exists={home.exists()}, tombstone={tomb_state(home)}")
    try:
        refused = writer.run(remember, "written while deleted")
    except Exception as exc:
        refused = f"{type(exc).__name__}: {exc}"
    print(f"     (the writer's memory write while deleted is refused: {str(refused)[:120]})")
    quiet(profiles.create_profile, name, no_alias=True)
    step(f"create_profile('{name}') publishes life 2: memories/MEMORY.md exists={(home / 'memories' / 'MEMORY.md').exists()}")
    result = writer.run(remember, "a note from the deleted life 1")
    step(f"the life-1 writer's MemoryStore.add('memory', ...) through mkdir_under_hermes_home: success={result.get('success')}")
    memory = home / "memories" / "MEMORY.md"
    content = memory.read_text() if memory.exists() else ""
    print(f"     life 2's MEMORY.md now holds: {content.strip()!r}")
    return "deleted life 1" in content


if __name__ == "__main__":
    results = {"NoResurrection": replay_resurrection(), "NoStaleWrite": replay_stale_write()}
    for inv, hit in results.items():
        print(f"{'REPRODUCED' if hit else 'NOT REPRODUCED'}: {inv}")
    ok = all(results.values())
    print(("REPRODUCED: " if ok else "NOT REPRODUCED: ") + ", ".join(results) + " on the baseline code")
    sys.exit(0 if ok else 1)
