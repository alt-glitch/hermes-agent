# Architecture

This is the target shape of the rewritten codebase. It is the contract every subsystem
rewrite works to. `DECISIONS.md` records why; this file records what.

## The one rule behind the design

The fix history has about 39,900 `fix` commits. Mined into classes, almost every class has
the same root: **one concept, many parsers**. A home's identity had 15 readers, a profile
name 5, "is this path inside that root" 6, an endpoint URL 11, a boolean 20, "is this
process alive" 4, "which result answers which tool call" 9. Each fix repaired one reader.

So the rewrite has one structural rule:

> Every concept is parsed once, at the boundary where it enters, into a frozen type.
> Code inside the boundary takes the type, never the raw string, path or dict.

Everything below follows from it.

## Where the code lives

Hermes is written from an empty tree. Nothing is carried over from the original code,
which stays on `main` as the description of what the product does for its user.

One Python package, `hermes`, under `src/`. A package imports only from those above it.

| Package | Job |
|---|---|
| `hermes.core` | the kernel (layer 0 below). Standard library only. |
| `hermes.store` | SQLite stores and typed records |
| `hermes.model` | providers, routes, wire transports, credentials |
| `hermes.tools` | tool specs, the pinned tool surface, tool families, execution backends, approval |
| `hermes.agent` | the transcript, the prompt snapshot, the turn loop |
| `hermes.rpc` | the wire to the graphical clients, and ACP |
| `hermes.gateway`, `hermes.cron`, `hermes.services` | messaging, scheduling, update and service management |
| `hermes.cli` | the `hermes` command |

`src/pm/` is the runtime manager and imports nothing from `hermes`. TypeScript apps are
under `apps/`, shared TypeScript under `packages/` (`packages/wire` is generated from
the RPC method table). `contracts/` holds what `main` does, captured by running it;
`formal/` holds the models.

Where the sections below say `hermes_core`, `persistence` or `agent`, read
`hermes.core`, `hermes.store` and `hermes.agent`.

## Layers

A module may import from its own layer and the layers below it, never above.

| Layer | Packages | Owns |
|---|---|---|
| 0 kernel | `hermes.core` | the parsed types every layer shares; stdlib only, plus the YAML reader |
| 1 stores | `persistence`, `pm` | SQLite state; runtime provisioning |
| 2 capability | `providers`, `tools`, `terminal_backends`, `approval`, `skills` data | what an agent can call and how |
| 3 agent | `agent` | the turn loop, the prompt, compression, delegation |
| 4 surfaces | `hermes_cli`, `tui_gateway`, `gateway`, `cron`, `acp_adapter` | how a person or a platform reaches an agent |
| 5 apps | `ui-tui`, `apps/desktop`, `apps/shared` | TypeScript clients of layer 4 |

`plugins/` sit beside layer 2 to 4 and import only the public surface of the layer they
extend. Core never imports a plugin by name.

`scripts/lint/layers.py` enforces the table: it fails on an upward import.

## Layer 0: `hermes.core`

One module per concept. No module-level paths, no reads of `os.environ` after entry, no
I/O at import.

| Module | Types | Replaces |
|---|---|---|
| `home` | `ProfileId`, `Home`, `ProfileStore`, `bind()`, `current()` | `hermes_constants` home functions, `hermes_scope`, `hermes_cli/profiles` identity code |
| `paths` | `is_within()`, `WinPath`, `TaskHome` | the per-site containment checks and Windows/WSL/MSYS translators |
| `fs` | `atomic_write()`, `write_secret()`, `FileLock`, `read_text_tolerant()` | every hand-rolled read-modify-write and temp-and-rename |
| `proc` | `ProcessId`, `Lease` | pid-only liveness in pm, cron, gateway, kanban, MCP |
| `clock` | `Instant`, `zone()`, `parse_instant()` | `hermes_time`, naive-timestamp rules in cron and kanban |
| `scalars` | `parse_bool()`, `parse_int()`, `parse_duration()` | about 20 private coercers |
| `config` | `Config`, `ConfigStore`, `EnvFile`, the schema table | `hermes_cli/config*.py` readers and writers, `hermes_yaml` |
| `endpoint` | `Endpoint`, `ProviderId` | 11 URL normalizers, 5 provider alias tables |
| `text` | `strip_ansi()`, `split_message()` | per-adapter splitters and sanitizers |
| `redact` | `Redactor` | `agent/redact*.py`; applied at four choke points only |
| `log` | `setup()`, per-profile handlers | `hermes_logging` |
| `platform` | host facts, executable lookup | `hermes_platform` |

### `Home`

```python
@dataclass(frozen=True, slots=True)
class ProfileId:            # parse() is the only constructor; "default" is a value, not a special case
    name: str

@dataclass(frozen=True, slots=True)
class Home:
    root: Path              # real path of the directory that holds profiles/
    profile: ProfileId
    path: Path              # root for the default profile, root/profiles/<name> otherwise
    key: str                # identity for locks and caches: derived from (st_dev, st_ino) when the
                            # directory exists, from the normalized real path otherwise

def resolve(environ: Mapping[str, str], argv_profile: str | None = None) -> Home: ...
def bind(home: Home) -> ContextManager[Home]: ...      # sets the context-local home
def current() -> Home: ...                             # the bound home, else the process home
```

`resolve()` is the single parser of `HERMES_HOME`, `-p`, the sticky `active_profile` file
and the platform default. It realpaths once. Nothing else looks at `.parent.name`.

One process can serve many profiles (the gateway does). Work that runs outside a turn
binds its profile with `bind()`; there is no other way to name a profile, so there is no
"launch profile" to leak.

### `ConfigStore`

```python
class Config:               # immutable snapshot of one profile's merged config
    def get(self, key: str) -> Any: ...               # typed by the schema table; no caller-side coercion
class ConfigStore:
    def load(self) -> Config: ...
    def update(self, change: Callable[[Document], None]) -> Config: ...   # read-modify-write under FileLock
```

The schema table (`src/hermes/core/config/schema.py`) is the one source for keys, types,
defaults, which keys are secrets (routed to `.env`, never written to `config.yaml`) and
the migration ladder. A value keeps the type the schema gives it: a string field holds
`"0012345"`, not `12345`. `update()` holds a cross-process lock across the whole
read-modify-write and writes only the keys it changed, so comments and unknown keys
survive and two writers cannot drop each other's edit.

## Layer 1: `persistence`

One SQLite file per profile (`state.db`), schema unchanged on disk. One connection model:
a single writer connection per process per file, `BEGIN IMMEDIATE`, bounded retry; reader
connections for long reads. Lineage is stored in columns and maintained on write, so
listing sessions is an index read instead of a recursive scan. The FTS tables are kept in
step by triggers on every table their content depends on. Storage never reads config at
open: the caller passes a parsed `DatabaseOptions`.

## Layer 2: tools

A tool is data: `ToolSpec(name, toolset, schema, available, handler="module:function")`.
The registry imports a handler on first call. Building the `tools[]` array imports no
tool module. A conversation's tool list is a `ToolSurface` that is pinned when the
conversation starts and never changes until compression or a new session; tools that
appear later are reachable through `tool_search` and join the list next session.

## Layer 3: `agent`

- `Transcript` is the only owner of the rule that every tool call gets exactly one result.
- `PromptSnapshot` is the system prompt as structured data, persisted, restored byte for
  byte. Nothing re-parses prompt text.
- The turn is an explicit state machine: `Phase` enum, `Outcome = Continue | Restart | End`.
- One provider table and one `resolve()` serve the main model, auxiliary models, fallback
  and subagents.
- One table maps a classified error to an action (`Retry`, `Rotate`, `Compress`,
  `Repair`, `Fallback`, `Abort`).

## Layer 4: surfaces

- `hermes_cli` starts from a static command table. `hermes --help` and `hermes --version`
  import no command module. A command's parser and handler load when it is chosen.
- `gateway` owns sessions: one authority, one wire catalog. `tui_gateway` is the RPC
  transport to it, not a second owner.
- Session identity is carried end to end as ids and sequence numbers. Nothing reconstructs
  identity from message text, position or wall-clock windows.
- `cron` keys a run by `(job id, scheduled instant)` with a uniqueness constraint.

## Verification

| Kind | Where | Runs with |
|---|---|---|
| Contract snapshots from the original code | `contracts/` | `scripts/contracts/capture.py check` |
| Formal models (TLA+) | `formal/<model>/` | `formal/run.sh` |
| Property tests (Hypothesis) | `tests/property/` | `scripts/test` |
| Property tests (fast-check) | `*.prop.test.ts` beside the code | `bun test` |
| Integration and end-to-end | `tests/integration/`, `tests/e2e/` | `scripts/test` |

There are no unit tests of internals. A test drives a public surface (a command, an RPC
method, a tool call, a store API, a pure function with a documented contract) and asserts
what a user of that surface can observe.
