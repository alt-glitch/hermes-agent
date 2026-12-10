# profile_lifecycle: a deleted profile is never brought back or written by a stale writer

Bug class: PP-03 (`profiles-paths.md`), with PP-06 (paths bound before a profile change).

## Invariant

- `NoResurrection`: after `hermes profile delete p` removes `profiles/p`, nothing but a create
  (or import, install, restore) that publishes `p` makes `profiles/p` exist again.
- `NoStaleWrite`: `profiles/p` only ever holds data written for its current life; a writer bound
  to `p` before a delete never writes into a later `p` of the same name.

## Harm

- `NoResurrection`: a process that was serving the deleted profile re-creates its home while the
  user re-creates the name; the create fails with "already exists", and every retry fails with
  "exists but carries no profile identity file ... Move or remove that directory first", so the
  user cannot get the profile back without deleting a directory by hand.
- `NoStaleWrite`: the deleted profile's data (here its memory) appears in the new profile of the
  same name and is fed into that profile's system prompt: one profile's private notes leak into
  another's conversations.

## Old code ↔ actions

| Action | Old code | What it does |
|---|---|---|
| `CreateClearsTombstone` | `hermes_cli/profiles.py:create_profile` 1373-1397 | replaces an empty finished-delete shell, refuses an existing home, `clear_named_profile_deleted` |
| `CreatePublishes` | `hermes_cli/profiles_initialization.py:publish_staging` 29-36 | `staging.rename(profile_dir)`: replaces an empty dir, loses to a non-empty one ("already exists") |
| `WriterBindsHome` | `hermes_scope.push_state(home=...)` read by `hermes_constants.py:get_hermes_home` 237 | a long-lived process (a turn in the Desktop serve process) binds the home path |
| `DeleteTombstones` | `hermes_cli/profiles.py:delete_profile` 1734 | `mark_named_profile_deleted(incomplete=True)` |
| `DeleteRemovesTree` | `delete_profile` 1786 | `_rmtree_with_retry(profile_dir)` |
| `DeleteRecordsFinished` | `hermes_cli/profiles_remove.py:record_delete_finished` 42 | rewrites an existing tombstone as `deleted` |
| `RawWriterMkdirs` | `agent/curator.py:_reports_root` 476-480 (also `tui_gateway/server.py:_pet_gen_root` 1723, `tui_gateway/prompt_attachments.py` 324) | `Path(get_hermes_home()/sub).mkdir(parents=True)`; a missing home is made by `os.mkdir`, which the audit hook `hermes_constants.py:_refuse_retired_profile_home` 534 refuses only when a tombstone exists |
| `GuardedWriterWrites` | `hermes_constants.py:mkdir_under_hermes_home` 602 via `tools/memory_tool_store.py:MemoryStore.load_from_disk` 244 | refuses a missing or tombstoned home, never makes the home itself, then writes |

## Bounds

One profile name, one writer, `MaxGen = 2` lives of the name. `CHECK_DEADLOCK FALSE`: once both
lives are used the model legitimately stops. `formal/run.sh profile_lifecycle`:
`ProfileLifecycleOld=fail:NoResurrection (27 states); ProfileLifecycleOld_StaleWrite=fail:NoStaleWrite (28 states); ProfileLifecycleNew=pass (33 states)`.

## Left out

Rename (`rename_profile` tombstones the old name and moves the tree: the same shape as delete);
imports, installs and backup restore (`restoring_profile_homes` turns the guard off on purpose);
the documented gaps of the audit hook (a `dir_fd`-relative mkdir, a symlinked `profiles/`, a
process that never imports `hermes_constants`, case-insensitive filesystems where
`"profiles" not in path` misses `Profiles`); the hook's own check-then-mkdir window, which only a
writer that calls `os.mkdir` on the home itself can hit (no production writer found:
`rg '\b(home|profile_dir)\.mkdir\(' agent cron gateway hermes_cli tools tui_gateway` shows only the
staging dir); several writers and several names.

## Old design counterexample

TLC: `Invariant NoResurrection is violated` (8 steps), `Invariant NoStaleWrite is violated`
(9 steps). Shortest paths from `chart-old/report.md` and `chart-old-stalewrite/report.md`:

NoResurrection:
1. `create_profile('p')` clears the tombstone.
2. It publishes the staged home; `p` is live.
3. A process binds the live home (a turn under `hermes_scope.push_state(home=profiles/p)`).
4. `delete_profile('p')` writes the tombstone (`incomplete`).
5. It removes the tree.
6. It records the delete as finished (`deleted`).
7. `create_profile('p')` clears the tombstone and starts staging the new tree.
8. The stale writer's `_reports_root()` runs `Path(profiles/p/logs/curator).mkdir(parents=True)`;
   the home is missing and no tombstone exists, so the audit hook allows `os.mkdir(profiles/p)`:
   the deleted home exists again, made by the old writer, before the create has published.

NoStaleWrite: steps 1-7 as above, then
8. `create_profile('p')` publishes life 2.
9. The life-1 writer's `MemoryStore.add` goes through `mkdir_under_hermes_home`, which sees a live,
   untombstoned home and lets the write into life 2.

## Replay on the real old code

```
BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/profile_lifecycle/home-$RANDOM \
  /home/dev/workspaces/_refs/b.sh $V/python formal/profile_lifecycle/replay_old.py
```

Real `create_profile`, `delete_profile`, audit hook, `mkdir_under_hermes_home`,
`hermes_scope.push_state`, `agent.curator._reports_root` and `MemoryStore`. The one patch wraps
`publish_staging` to run the writer's step just before the real publish, which is where the
trace interleaves the writer with the create (the window spans staging, skill seeding and
layout). Output (`$HERMES_HOME` substituted):

```
NoResurrection (profile 'pp-resurrect'):
  1. create_profile('pp-resurrect') clears the tombstone and publishes $HERMES_HOME/profiles/pp-resurrect (live=True)
  2. a writer binds the live home: hermes_scope.push_state(home=profiles/pp-resurrect)
  3. delete_profile('pp-resurrect') tombstones, rmtrees, records the delete: home exists=False, tombstone=deleted
  4. create_profile('pp-resurrect') cleared the tombstone (now none) and is staging the new tree
  5. the writer's agent.curator._reports_root() mkdirs profiles/pp-resurrect/logs/curator and writes run.json: home exists=True before create published, holding ['logs/curator/run.json']
  6. create_profile's publish: FileExistsError: A profile named 'pp-resurrect' already exists. ...
     after: home exists=True, files=['logs/curator/run.json'], tombstone=none, live=False
     a retried `hermes profile create pp-resurrect`: FileExistsError: Cannot create profile 'pp-resurrect': $HERMES_HOME/profiles/pp-resurrect exists but carries no profile identity file, so it is not listed as a profile. Move or remove that directory first.
NoStaleWrite (profile 'pp-stalewrite'):
  1. create_profile('pp-stalewrite') publishes life 1 at $HERMES_HOME/profiles/pp-stalewrite
  2. a writer binds the live home: hermes_scope.push_state(home=profiles/pp-stalewrite)
  3. delete_profile('pp-stalewrite'): home exists=False, tombstone=deleted
     (the writer's memory write while deleted is refused: FileNotFoundError: Named profile home does not exist: ...)
  4. create_profile('pp-stalewrite') publishes life 2: memories/MEMORY.md exists=False
  5. the life-1 writer's MemoryStore.add('memory', ...) through mkdir_under_hermes_home: success=True
     life 2's MEMORY.md now holds: 'a note from the deleted life 1'
REPRODUCED: NoResurrection
REPRODUCED: NoStaleWrite
```

Verdict: both reproduced on the real code. Reach: the writer must outlive the delete.
`delete_profile` stops the profile's gateway and backends, but deliberately not the Desktop's
main serve process, which serves every profile (`hermes_cli/profiles.py` 1744, 1751-1752), so a turn
or curator run there for `p` is such a writer.

## Design rule

Writers never hold a path. They hold a `ProfileHandle(name, generation)` from `ProfileStore`, and
every write is `handle.open(rel)`, which under the profile's `FileLock` checks that the handle's
generation is the name's current live one and creates directories only below the home (never
the home). Only `ProfileStore.create/import/restore` create a home, and create and delete hold
the same lock from check to finish. `ProfileLifecycleNew.tla` encodes this as `lock` plus
`WriterOpensHandle` (refused for good when `wgen # gen` or the life ended) and no raw writer.
ARCHITECTURE.md's `hermes.core.home` (`ProfileId`, `Home`, `ProfileStore`, `bind()`) must add the
generation to `Home` (or a `ProfileHandle`) and route every profile-tree write through it; a
`bind()` of a path alone cannot tell two lives of one name apart.

## New design chart

```mermaid
---
title: "One named profile home and a long-lived writer"
---
stateDiagram-v2
  direction LR
  state "At the same time" as all {
    state "Profile" as r0 {
      s0: never created
      s1: being created
      s2: live
      s3: being deleted
      s4: deleted
      [*] --> s0
      s0 --> s1: create takes the profile lock
      s1 --> s2: create publishes the staged home
      s2 --> s3: delete writes the tombstone [unless writing]
      s3 --> s4: delete records it finished
      s4 --> s1: create takes the profile lock
    }
    --
    state "Writer" as r1 {
      s5: no home bound
      s6: bound to the current life
      s7: bound to an ended life
      s8: writing
      s9: refused as stale
      [*] --> s5
      s5 --> s6: a process binds the live home [when live]
      s6 --> s7: delete writes the tombstone
      s6 --> s8: writer opens a file through its handle
      s8 --> s6: the write lands, lock released
      s7 --> s9: the handle is refused as stale [when deleted or live]
    }
  }
```

The view hides no steps (`delete removes the tree` stays inside "being deleted").

## Property test

PP-03, Hypothesis `RuleBasedStateMachine` over a temp root against `ProfileStore`: rules
`create(n)`, `delete(n)`, `rename(n, m)`, `bind(n)` (keep a handle), `write(handle, rel)` and a
raw `Path(home/rel).mkdir(parents=True)` attempt through any public API that accepts a home.
After every step: `exists(profiles/n)` implies `n`'s latest event is a create, and every file
under `profiles/n` was written through a handle of `n`'s current generation (stamp each write
with its handle's generation and read the stamps back).

## Coverage

Baseline 770108ef16: `hermes_cli/profiles.py:create_profile`, `delete_profile`;
`hermes_cli/profiles_initialization.py:publish_staging`; `hermes_cli/profiles_remove.py:record_delete_finished`;
`hermes_constants.py:_refuse_retired_profile_home`, `mkdir_under_hermes_home`,
`assert_named_profile_home_live`, `mark_named_profile_deleted`, `clear_named_profile_deleted`,
`get_hermes_home`; `agent/curator.py:_reports_root`; `tools/memory_tool_store.py:MemoryStore`.

Regenerate (from this directory, `JAVA` and `TLA2TOOLS` as in `formal/run.sh`):

```
../run.sh profile_lifecycle
rm -rf chart chart-old chart-old-stalewrite
statechart ProfileLifecycleNew.tla --config ProfileLifecycleNew.cfg --view view.mjs --out chart
statechart ProfileLifecycleOld.tla --config ProfileLifecycleOld.cfg --view view.mjs --out chart-old
statechart ProfileLifecycleOld.tla --config ProfileLifecycleOld_StaleWrite.cfg --view view.mjs --out chart-old-stalewrite
```
