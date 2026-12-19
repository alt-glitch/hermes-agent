"""Layer 0: the parsed types every layer shares. Stdlib only (but `tls`, on truststore, and `config.env`, on
python-dotenv's parser); importing a module does no I/O, reads no environment and starts no thread.

- `home`: `ProfileId`, `Home`, `ProfileStore`, `resolve()`, `bind()`/`current()`, the one `Binding`
  of scope, home, secrets and terminal policy (`push()`/`pop()`).
- `scope`: `Scope`, `TurnScope`, `Fence` and the actor/owner values a binding carries.
- `paths`: `~`/`$VAR` expansion over a given environment, `..` as the OS applies it, containment,
  Windows/WSL/MSYS translation, `~` and `terminal.cwd` meaning.
- `fs`: decoding user-written files, atomic publish, kernel file locks, locked read-modify-write.
- `worktrees`: local Git workspaces shared by interactive sessions and Kanban.
- `proc`: process incarnations and kernel-held leases.
- `clock`: instants and real IANA zones.
- `edits`: the immutable file edit record shared by tools, stored conversations and RPC.
- `scalars`: the one truth table for booleans, integers and durations from config and env.
- `log`: logging setup with per-home handlers.
- `media_delivery`: the shared path checks before sending a local attachment.
- `platform`: host facts and executable lookup.
- `config`: the config schema as data, `config.yaml` edits by node span, `EnvFile`, the effective
  layers, `ConfigStore` (locked read-modify-write, secret routing) and the migration ladder.
- `endpoint`: `Endpoint` (one URL identity) and `ProviderId` (one provider alias table).
- `silence`: a reply that is only a silence marker (`[SILENT]`, `NO_REPLY`, ...), or closes with one: what a
  delivery door hands on (`delivered`).
- `text`: `strip_ansi` and the display sanitizers, `split_message` (fence-aware, never over limit).
- `redact`: `Redactor`, `Redacted` and `cap` (truncation takes only redacted text).
- `i18n`: the user-facing strings in the user's language (`Strings`, `locales/<lang>.yaml`).
- `ids`: the branded ids (`SessionId`, `MessageId`, `ToolCallId`, `ProviderId`, `ModelId`, `JobId`, `TaskId`, ...),
  each made by one checking function.
- `units`: numbers with a unit (`Seconds`, `Millis`, `EpochSeconds`, `EpochMillis`, `ByteCount`).
- `secret`: `Secret`, a credential that cannot be printed, logged or pickled by accident.
- `json`: `JsonValue`/`JsonObject` and the functions that parse and narrow them.
- `layout`: `HomePath` and every named path of a home.
- `environ`: typed environment variables (`EnvVar[T]`, `read`).
- `profiles`: a profile made from another (`clone`) without its messaging channels (`channels`).
- `background`: a background process as a value (`Process`, its states, `Output`), declared for every surface;
  the tools' registry produces it.
- `tls`: TLS trust from the machine's certificate store (truststore, as `main`); `context()` per endpoint.
- `owner`: `Background`, the one owner of threads and asyncio tasks (start in the caller's context, hear each end,
  stop and join at close).
- `metrics`: the shared metrics `main` counts for Nous as typed rows, the consent that allows them, and buckets.
- `liveness`: whether a home's gateway runs, from the lock its live process holds.
- `image_bytes`: what a picture's bytes say it is (`sniff`), for the vision tools and the gateway's downloads.
- `skins`: the terminal's looks as data (`Skin`, `load`, the built-ins in `main`'s order), a profile's own
  `skins/<name>.yaml` first.
- `program`: a code-mode execute_code program as a value (`Program`, its `ProgramCall`s and their states),
  declared for every surface; the tools' execute_code produces it.
- `offered`: the skill commands a server last offered, per scope, and what `/reload skills` found against them.
- `delegation`: a delegate_task call as a value (`Delegation`, its typed `Child`ren and their states), declared for
  every surface; the agent's delegation produces it.
- `proxy`: the generic proxy variables, their normalisation, and whether `NO_PROXY` exempts a host.

Import the module you need (`from hermes.core import home`); this package imports nothing.
The table of each module's public API is `src/hermes/core/README.md`.
"""

__all__ = [
    "background",
    "clock",
    "config",
    "delegation",
    "program",
    "edits",
    "endpoint",
    "environ",
    "estop",
    "fs",
    "home",
    "i18n",
    "image_bytes",
    "ids",
    "json",
    "layout",
    "liveness",
    "log",
    "log_tail",
    "media_delivery",
    "metrics",
    "offered",
    "owner",
    "paths",
    "platform",
    "proc",
    "profiles",
    "proxy",
    "redact",
    "scalars",
    "scope",
    "secret",
    "silence",
    "skins",
    "text",
    "tls",
    "units",
    "worktrees",
]
