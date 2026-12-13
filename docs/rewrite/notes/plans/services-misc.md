# Plan: services-misc (helper of `services`): `project`, `memory`, `webhook`, `pause`/`resume`

Worktree `/home/dev/workspaces/_refs/wt2/services-misc`, branch `rw/services-misc` (from rw/services 59798bfea8),
wrapper `/home/dev/workspaces/_refs/wt2/services-misc.sh`. Scratch `/home/dev/workspaces/_refs/tmp/services-misc/`
(`main.sh` runs `main`'s hermes with `BENCH_HOME`; `homes/orig/` = `cp -a` of the three real homes, never in git).
Owns: `src/hermes/services/{projects,memory,webhooks,estop}/`, the `handler=` of rows in
`src/hermes/cli/table/{project,memory,webhook,pause,resume}.py`, `tests/**/test_services_{project,memory,webhook,estop}_*.py`,
REASONS rows it adds. The lead merges this branch; a fresh agent resumes from this file plus `git log rw/services-misc`.

## Interface table

| Name | One line |
|---|---|
| `hermes.services.estop.Estop.of(home)` | the emergency stop as seen from one home: `paused() -> bool` (fail safe), `state() -> Paused \| None`, `engage(reason) -> Path`, `lift() -> bool` |
| `hermes.services.estop.Paused` | `reason: str \| None`, `engaged_at: str \| None` (a corrupt or empty sentinel is `Paused(None, None)`) |
| `hermes.services.estop.paused_reply(home) -> str \| None` | the line a held gateway turn answers (`main`'s text) |
| `hermes.services.estop.Gate(home, component, log)` | `held() -> bool`: True while paused, logs once per engagement per component (`main`'s `check_paused`) |
| `hermes.services.projects:command` | `hermes project ...` (12 verbs) |
| `hermes.services.memory:{status,setup,off,reset}` | `hermes memory ...` |
| `hermes.services.webhooks:{group,subscribe,list_routes,remove,test}` | `hermes webhook ...` |
| `hermes.services.estop:{pause_command,resume_command}` | `hermes pause`, `hermes resume` |

## Interfaces I added for others

- `hermes.core.estop` (kernel lead's package; row added to `src/hermes/core/README.md`): the ESTOP reader for cron,
  gateway, kanban (see section E).
- `hermes.cli.commands.group_help:main` (cli package): a group typed without a subcommand prints its help, exit 0.

- `hermes.store.projects` (stores lead's file; SQL to review, note in `plans/core.md`): `ProjectId`, `ProjectSlug`,
  `FolderPath` (NewTypes); `NewProject`; `DuplicatePrimary`; `ProjectStore.create`, `.rename`, `.set_board`,
  `.add_folder`, `.remove_folder`, `.set_primary`, `.set_archived`, `.set_active`; `project()` looks a slug up
  lowercased (as `main`).

## Order (counted on the real homes, 2026-12-11)

`projects.db` in 12 profiles (2 projects, 2 folders, 1 active pointer, 118 cached discovered repos, 4 discovery
policy keys); memory: 1 profile names an external provider (`memory.provider: honcho`), 27 built-in memory files;
webhook: 1 route in 1 profile; `ESTOP`: none. So: project, memory, webhook, pause/resume (as the brief).

## Progress log (newest last)

- 2026-12-11 start at 59798bfea8. Homes copied. Plan written before code.
- 5db249be00 project (12 verbs; store writes; REASONS row for a blank --slug). Judge on real homes: first run 373 of
  382 steps equal, 0 of 13 DBs (the judge's own path mask and same-second ties; fixed in the judge, rerun).
- ae975e078d pause/resume; reader in `hermes.core.estop` (cron and gateway are below services).

---

## P. `hermes project` (12 verbs)

**Restatement.** A project is a named workspace of one or more folders, one of them primary, kept per profile in
`<home>/projects.db` (main's schema; desktop and agent tools read and write the same file). The CLI creates,
lists, shows, renames, archives/restores projects, adds/removes folders, sets the primary folder, sets or clears
the active project (`project_meta.active_id`) and binds a kanban board slug. Inputs: argv, cwd (relative
folders), `HOME` (`~`). Outputs: lines on stdout, `project: ...` on stderr, exit 0/1 (not found, folder not in
project)/2 (invalid input). Must never: create a second project whose primary path one already has (f378a8fb3b,
duplicated repo seeding), lose rows another writer added (one immediate transaction per change), store a
relative or `~` path, accept a slug with separators (path traversal into branch names). Hard: an id, a slug and a
path are all strings and `main` looks a project up by "id, else slug"; the slug made unique inside the write
transaction; primary-folder bookkeeping (two places: `projects.primary_path` and `project_folders.is_primary`)
kept consistent on every change.

**References.** sqlite-utils `sqlite_utils/db.py` (`Table.get` raises `NotFoundError`, `Table.update(pk, {..})`
patches named columns; taken: a not-found is a typed outcome, each write op names the columns it changes; rejected:
dict rows). Datasette `datasette/database.py` `execute_write_fn` (all writes of a file through one writer in one
transaction; the store's `Database.write` already is that). llm `llm/cli.py` `aliases remove` (a missing name is a
`KeyError` turned into one message by the CLI layer; taken: the store answers bool/None, the command prints).

**Design.** Store ops are SQL only, typed (`ProjectId`, `ProjectSlug`, `FolderPath`); `create` computes the unique
slug and the duplicate-primary check inside its transaction. `hermes.services.projects` parses argv once into a
frozen request (`parse_slug`, `folder_path(raw, cwd, environ)`), runs one op, prints. Board binding stores the
slug; `main` also points the bound board's `board.json` `default_workdir` at the primary folder: a kanban write,
left to the services lead (named in `services.md`).

**Judge.** Each verb on equal copies of each real home's `projects.db` files, `main` vs rewrite: stdout, stderr,
exit, logical DB content (ids and timestamps masked). Script `_refs/tmp/services-misc/judge_project.py`;
differential test `tests/differential/test_services_project_vs_main.py` on generated homes.

**Budget** 450 lines (main 760).

## M. `hermes memory` (status, setup, off, reset)

**Restatement.** Built-in memory is two files per profile (`memories/MEMORY.md`, agent notes; `USER.md`, the
user profile), switched by `memory.memory_enabled` / `memory.user_profile_enabled`; at most one external provider
plugin is chosen by `memory.provider` (its settings under `memory.<provider>`, keys in `.env`). The command shows
that state (`status`, also the bare group), picks a provider (`setup [name]`: picker over provider plugins plus
"Built-in only", then the plugin's own setup), turns the external provider off (`off`: `memory.provider: ''`),
and erases the built-in files (`reset [--target all|memory|user] [-y]`, confirmation unless `-y`). Must never:
lose another writer's config change (45764b83db: save onto a fresh read; HON-1's sibling: no lock in `main`),
erase without the typed `yes`, touch files of another profile. Hard: this build loads no memory provider plugin
(the plugin host has no `memory` backend binding yet, `plans/plugins.md`), so a provider can be named, found and
reported, but not set up; the one real profile naming one (`honcho`) keeps working on built-in memory only.

**References.** llm `llm/cli.py` `keys set` (prompts with hidden input, then one JSON write; rejected: its
read-modify-write without a lock and the chmod after the write) and `logs off` (the off switch is one value).
Datasette `datasette/cli.py` `plugins` (lists what is installed, imports nothing to list). Taken: settings parsed once
into a frozen `MemorySettings`; provider plugins found by reading, never importing; every config change one
`ConfigStore.update` (locked read-modify-write splice, comments kept).

**Design.** `hermes.services.memory`: `settings` (`MemorySettings.parse(tree)`), `providers` (provider plugin
folders in the profile, `ProviderPlugin`), `verbs` (`status`, `setup`, `off`, `reset` with `main`'s screens).
`hermes.cli.commands.memory` stays the argv/context side (effective config, display home, toolsets) and calls them.
Not built (plugin host): loading a provider, its dependency install, `post_setup`, schema prompts.

**Judge.** Real homes: each profile's config.yaml and memories (copies): `status`, `off`, `reset` (cancelled,
`--target user -y`, `-y`), `setup` (no TTY), `setup <name>`; main vs rewrite: screens, exit codes, `memory.*` of
config.yaml (main also migrates and re-renders the whole file on save: config lead's concern, compared apart), the
memories files left.

**Budget** 300 lines (main 1.1k incl. provider migration).

## W. `hermes webhook` (subscribe/add, list/ls, remove/rm, test)

**Restatement.** Dynamic webhook routes for the gateway's webhook platform live in `<home>/webhook_subscriptions.json`
(`{name: route}`, mode 0600: each route holds its HMAC secret). `subscribe NAME` creates or replaces a route
(events, prompt, skills, delivery target and chat id, signature pin, route profile, deliver-only, mirroring, a
script, a cron job to fire) and prints its URL and masked secret; `list` shows them; `remove` deletes one; `test`
POSTs a signed sample to the local gateway. Every verb first requires the platform on (else the setup hint, exit 1).
The gateway re-reads the file when it changes. Must never: show the full secret (d09a29d956); leave the file
readable by others; lose a route another writer added meanwhile (3082d00c82: lock, re-read, write); let a stale
replace resurrect a removed route or re-enable a disabled one (ed7909bad9: compare-and-set, `enabled: false` kept);
accept a target the gateway cannot dispatch (bb4e1497e1) or a refused subscribe with exit 0 (f517b927fa); drop a
route's signature pin on update (5f1168512a); keep the secret when the route moves to another profile (369440accf).
Hard: other routes and unknown keys must survive byte-for-meaning; secrets on screen; the profile and cron-job
references resolve in the route's profile, not the caller's (3833dd854c).

**References.** llm `llm/cli.py` `keys set` (a JSON file of secrets: rejected its chmod-after-write and unlocked
read-modify-write; taken: one small file, one verb per change). sqlite-utils `upsert` (insert-or-replace keyed by
name, the shape of `subscribe`). Home Assistant's webhook component is not in the sparse clone (only demo, mqtt,
hue); nothing taken from it.

**Design.** `hermes.services.webhooks`: `routes` (`RouteName` parse, `Subscriptions` read lock-free, `change(path,
fn)` under `.webhook_subscriptions.lock` with re-read and `fs.write_secret`, compare-and-set replace keeping
`enabled: false`; other routes kept as opaque JSON), `verbs` (`subscribe`, `list_routes`, `remove`, `test` with
`main`'s screens). `hermes.cli.commands.webhook` stays the context side (effective config decides "on" as the
gateway does, base URL, profile existence, cron reference in the route's profile).

**Judge.** Real homes (1 route in 1 profile; webhook off in the others): the verb sequence of `judge_misc.py
webhook` on copies; screens, exit codes, the file by logical content and mode (generated secrets and times masked).

**Budget** 350 lines (main 450).

## E. `hermes pause`, `hermes resume`

**Restatement.** An operator's brake: `hermes pause [--reason]` writes `<home>/ESTOP` (optional JSON body
`{"engaged_at","reason"}`); while it exists, no NEW work starts: cron ticks claim nothing, the kanban dispatcher
spawns nothing, the gateway answers a new turn with "Hermes is paused (reason)..." (slash commands and replies to
work already running pass). In-flight work is never killed. `hermes resume` removes it; work resumes on the next
tick, no restart. A profile process honours its own home's sentinel and the root's (ad08a5813c); resume from either
lifts both it sees. Must never: treat an unreadable/empty sentinel as "not paused" (fail safe); need a restart.
Hard: the readers live in packages below services (cron, gateway), so the reader cannot live in services.

**References.** llm `llm/cli.py` `logs off`/`logs on` (presence of a `logs-off` file is the state; `touch` to set,
`unlink` to clear; taken: the file's presence is the whole state, the body only explains). `main`'s own design came
from gastown's estop.go (named in `agent/estop.py`; not in `_refs/repos`).

**Design.** `hermes.core.estop` (stdlib, below every reader): `Estop(home, root)` value, `state()` total
(`Paused(None, None)` for any unreadable body), `engage` atomic write (a failed write still touches),
`lift`, `paused_reply`, `Gate` (per-dispatcher log-once, no module state). `hermes.services.estop` holds the two
commands only.

**Who must call it (written into their plans):**
- cron (`hermes.cron.host.serve` / the scheduler loop): `Gate(Estop.of(home), "cron", log).held()` before each
  `tick`; when held, claim nothing (no booking either: `main` returns before dispatch, so missed slots are judged by
  the catch-up policy after resume). Not done in the rewrite at 59798bfea8 (no ESTOP read in `hermes.cron`).
- gateway: before admitting a new turn, `paused_reply(Estop.of(home))`; when not None and the message is not a
  known slash command and no turn/approval/update prompt is pending for that chat, answer it and start nothing
  (muted chats: drop silently). `/pause [reason|off]` (slash table has the row, no handler): `engage`/`lift` with
  the `gateway.pause.*` strings in `locales/`. A fired cron webhook answers 503 `hermes is paused (ESTOP)`.
  Not done at 59798bfea8.
- kanban dispatcher (services lead): `Gate(Estop.of(home), "kanban", log).held()` before each spawn tick.
- `hermes status` (cli): has its own reader (`_status_facts.paused`), equal in effect; may call `Estop.state()`.

**Judge.** Screens, exit codes and the files left, main vs rewrite, on a fresh root with a profile (pause, re-pause
with reason, profile pause, profile resume lifting both, resume with nothing): equal
(`_refs/tmp/services-misc/estop_cmp.txt`). Real homes hold no `ESTOP`; the judge runs pause/resume on copies.

**Budget** 150 lines (main 154 + 70).
