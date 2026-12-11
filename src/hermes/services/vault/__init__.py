"""`hermes vault`: the local encrypted autofill vault (`<home>/vault/`) the browser tool fills logins from.

- `commands`: the verbs (`list`, the bare group, `add`, `rm`, `sources`, `key`, `key migrate`) with `main`'s screens,
  drawn with rich as `main` draws them, on `hermes.tools.browser.vault.store.VaultStore` (the file `main` writes).
- `managers`: the password managers `main` reads logins from beside the local vault (1Password's `op`, Bitwarden's
  `bw`): found on PATH or at `vault.<name>.binary_path`, turned off by `vault.<name>.enabled: false`.
"""

from hermes.services.vault.commands import add_command, key_command, list_command, rm_command, sources_command

__all__ = ["add_command", "key_command", "list_command", "rm_command", "sources_command"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["commands", "managers"]
