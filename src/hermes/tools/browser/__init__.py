"""The browser tools: browser_exec, browser_cdp, browser_dialog, browser_vault.

- `exec_tool`: browser_exec (routing, the harness run, the result).
- `cdp_tool`: browser_cdp and browser_dialog.
- `vault_tool`: browser_vault; `_vault_store` (the encrypted store on disk, `main`'s format),
  `_vault_page` (finding, filling and reading back fields in the page over the supervisor).
- `_settings`: the `browser.*` settings of one call. `_urls`: the URL floors (TS18 classifier).
- `_state`: one conversation's sessions, daemons, supervisor and live endpoint; `connect`/`disconnect`
  below are what `/browser connect|disconnect` call.
- `_local`: Chromium and Lightpanda processes. `_cloud`: Browserbase, Firecrawl, Browser Use.
- `_harness`: browser-harness's environment, directories, runs and daemons; `_shot` runs inside it.
- `_cdp`: CDP over a WebSocket. `_supervisor`: dialogs and frames over one live connection.
"""
from __future__ import annotations

from hermes.tools.browser._state import connect, disconnect, live_endpoint
from hermes.tools.browser.cdp_tool import browser_cdp, browser_dialog
from hermes.tools.browser.exec_tool import browser_exec
from hermes.tools.browser.vault_tool import browser_vault

__all__ = ["browser_cdp", "browser_dialog", "browser_exec", "browser_vault", "connect", "disconnect", "live_endpoint"]
