"""Layer 0: the parsed types every layer shares. Stdlib only; importing a module does no I/O,
reads no environment and starts no thread.

- `home`: `ProfileId`, `Home`, `ProfileStore`, `resolve()`, `bind()`/`current()`, the one `Binding`
  of scope, home, secrets and terminal policy (`push()`/`pop()`).
- `scope`: `Scope`, `TurnScope`, `Fence` and the actor/owner values a binding carries.
- `paths`: `~`/`$VAR` expansion over a given environment, `..` as the OS applies it, containment,
  Windows/WSL/MSYS translation, `~` and `terminal.cwd` meaning.
- `fs`: decoding user-written files, atomic publish, kernel file locks, locked read-modify-write.
- `proc`: process incarnations and kernel-held leases.
- `clock`: instants and real IANA zones.
- `scalars`: the one truth table for booleans, integers and durations from config and env.
- `log`: logging setup with per-home handlers.
- `platform`: host facts and executable lookup.
- `config`: the config schema as data, `config.yaml` edits by node span, `EnvFile`, the effective
  layers, `ConfigStore` (locked read-modify-write, secret routing) and the migration ladder.
- `endpoint`: `Endpoint` (one URL identity) and `ProviderId` (one provider alias table).
- `text`: `strip_ansi` and the display sanitizers, `split_message` (fence-aware, never over limit).
- `redact`: `Redactor`, `Redacted` and `cap` (truncation takes only redacted text).
- `i18n`: the user-facing strings in the user's language (`Strings`, `locales/<lang>.yaml`).

Import the module you need (`from hermes.core import home`); this package imports nothing.
The table of each module's public API is `src/hermes/core/README.md`.
"""
