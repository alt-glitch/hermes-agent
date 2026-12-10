"""Layer 0: the parsed types every layer shares. Stdlib only; importing a module does no I/O,
reads no environment and starts no thread.

- `home`: `ProfileId`, `Home`, `ProfileStore`, `resolve()`, `bind()`/`current()`.
- `paths`: `~`/`$VAR` expansion over a given environment, `..` as the OS applies it, containment,
  Windows/WSL/MSYS translation, `~` and `terminal.cwd` meaning.
- `fs`: decoding user-written files, atomic publish, kernel file locks, locked read-modify-write.
- `proc`: process incarnations and kernel-held leases.
- `clock`: instants and real IANA zones.
- `scalars`: the one truth table for booleans, integers and durations from config and env.
- `log`: logging setup with per-home handlers.
- `platform`: host facts and executable lookup.

Import the module you need (`from hermes_core import home`); this package imports nothing.
"""
