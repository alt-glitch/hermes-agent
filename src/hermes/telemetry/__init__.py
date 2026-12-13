"""Shared metrics: what Hermes counts about its own use, with the user's consent, as `main` counts it.

- `consent`: the one answer (`telemetry.shared_metrics.enabled` / `.send` in `config.yaml`), its reading,
  its only writer, and the send policy.
- `contract`, `desktop`: every counter this build records, with closed dimensions (`main`'s names and values).
- `names`: the rule that keeps user-named providers, models and commands on the machine.
- `store`: the profile's `telemetry/shared_metrics/` store (`main`'s schema), packaging and the outbox.
- `sender`: the ingest protocol and the consent windows.
- `record`: `Telemetry`, the per-profile gate every fact passes, and the daily ship.
- `turns`: the conversation observer that counts turns, model calls and tokens.
"""

__all__: list[str] = []

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["consent", "contract", "desktop", "names", "record", "resource", "sender", "store", "turns"]
