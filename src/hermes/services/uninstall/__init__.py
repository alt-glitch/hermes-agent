"""`hermes uninstall`: what each mode removes, and the checks that keep it from removing anything else.

- ``guard``: whether a directory is a Hermes home the uninstaller may empty (every mode, before its
  first step).
- ``data``: `--data`, one home's user data, the installed code and runtimes kept.
- ``desktop``: the desktop app's footprint (`--gui`, `--gui-summary`, and part of a code uninstall).
- ``code``: the default (keep data) and `--full`: a git checkout and what the installers put around it.
"""

from hermes.services.uninstall import code, data, desktop, guard

__all__ = ["code", "data", "desktop", "guard"]
