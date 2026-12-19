"""`hermes verify`: a project's run recipe (detected from its manifests or saved by the person in
`.hermes/environment.json`) and the smoke test that runs it (`recipes`, `runner`)."""

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ = ["recipes", "runner"]
