"""The browser tools: browser_exec, browser_cdp, browser_dialog, browser_vault.

- `handlers.exec`: browser_exec (routing, the harness run, the result).
- `handlers.cdp`: browser_cdp and browser_dialog.
- `handlers.vault`: browser_vault; `vault.store` (the encrypted store on disk, `main`'s format),
  `vault.page` (finding, filling and reading back fields in the page over the supervisor).
- `settings`: the `browser.*` settings of one call. `urls`: the URL floors (TS18 classifier).
- `session`: one conversation's sessions, daemons, supervisor and live endpoint; `connect`/`disconnect`
  below are what `/browser connect|disconnect` call.
- `real_profile`: `browser.use_real_profile` (the snapshot, the user's own browser, `hermes browser`).
- `local`: Chromium and Lightpanda processes. `cloud`: Browserbase, Firecrawl, Browser Use.
- `harness`: browser-harness's environment, directories, runs and daemons; `screenshot` runs inside it.
- `cdp`: CDP over a WebSocket. `supervisor`: dialogs and frames over one live connection.
"""

from hermes.tools.browser.handlers.cdp import browser_cdp, browser_dialog
from hermes.tools.browser.handlers.exec import browser_exec, masker
from hermes.tools.browser.handlers.vault import browser_vault
from hermes.tools.browser.local import LIGHTPANDA_INSTALL, LaunchError, launch_check
from hermes.tools.browser.session import connect, disconnect, live_endpoint
from hermes.tools.browser.settings import read as read_settings

__all__ = ["LIGHTPANDA_INSTALL", "LaunchError", "browser_cdp", "browser_dialog", "browser_exec", "browser_vault",
           "connect", "disconnect", "launch_check", "live_endpoint", "masker", "read_settings"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["handlers", "harness", "real_profile", "urls", "vault"]
