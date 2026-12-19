"""Creating profiles and deciding which host may run them.

- `archive`: portable, scrubbed exports and checked, atomic imports.
- `distribution`: profile distributions (`hermes profile install|update|info`): manifest, staging, the
  owned paths, install and update.
- `names`: name validation and command aliases shared by local clients.
- `ownership`: check whether a plugin runs the profile elsewhere before reading its keys
  or starting local services.
- `channels`: which `.env` keys, config.yaml sections and home entries make a home a messaging
  channel (bot tokens, allowlists, platform sections, a bot's runtime state), so a new profile can
  take keys and config without them.
- `clone`: `CloneRequest` in, a filled staging directory out (`prepare`, then `build` inside
  `ProfileStore.create`); refusals are `CloneRefused` with a `Refusal` the caller words.

Import the module you need (`from hermes.core.profiles import clone`).
"""

__all__ = ["archive", "channels", "clone", "distribution", "names", "ownership"]
