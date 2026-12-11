"""What one web call reads, parsed once: the `web.*` keys, the stored `hermes tools` selection, the
vendor credentials, and where each vendor lives.

`Endpoints` maps a vendor's fixed origin to where requests for it go. The default sends every
request to the vendor; a caller (a test's stand-in) may move any origin elsewhere, paths kept.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.scalars import parse_bool, parse_float
from hermes.tools.net import DIRECT, Endpoints

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext

logger = logging.getLogger(__name__)

NOUS = "nous"          # the managed Nous Tool Gateway selection
DEFAULT_CHAR_LIMIT = 15_000
_BACKEND_KEYS = ("backend", "search_backend", "extract_backend")


@dataclass(frozen=True, slots=True)
class WebSettings:
    web: Mapping[str, Any]                  # effective `web:` section
    raw_web: Mapping[str, Any] | None       # the user's own `web:` section; None when absent
    environ: Mapping[str, str]
    home: Path
    endpoints: Endpoints = DIRECT

    @classmethod
    def read(cls, ctx: ToolContext, endpoints: Endpoints = DIRECT) -> WebSettings:
        web = ctx.config.get("web")
        raw = ctx.config.user.get("web") if isinstance(ctx.config.user, Mapping) else None
        return cls(web if isinstance(web, Mapping) else {}, raw if isinstance(raw, Mapping) else None,
                   ctx.environ, ctx.home.path, endpoints)

    def env(self, name: str) -> str:
        return (self.environ.get(name) or "").strip()

    def key(self, name: str) -> str:
        return (str(self.web.get(name) or "")).strip().lower()

    # --- the stored `hermes tools` selection -------------------------------------------------------

    def selection(self) -> str | None:
        """The shared selection: `nous` (managed), a vendor name, or None (never configured)."""
        raw = self.raw_web
        if raw is None:
            return None
        if parse_bool(raw.get("use_gateway"), False):
            return NOUS
        name = str(raw.get("backend") or "").strip().lower()
        return name or None

    def capability_selection(self, capability: str) -> str | None:
        pin = str((self.raw_web or {}).get(f"{capability}_backend") or "").strip().lower()
        return pin or self.selection()

    def selection_exists(self) -> bool:
        return self.selection() is not None or any(
            str((self.raw_web or {}).get(k) or "").strip() for k in ("search_backend", "extract_backend"))

    def selects(self, name: str) -> bool:
        return any(self.key(k) == name for k in _BACKEND_KEYS)

    # --- tiers and the free ring -------------------------------------------------------------------

    def tier(self, name: str) -> str:
        tiers = self.web.get("provider_tier")
        value = str((tiers.get(name) if isinstance(tiers, Mapping) else "") or "").strip().lower()
        return value if value in ("free", "paid") else "auto"

    @property
    def keyless_enabled(self) -> bool:
        return parse_bool(self.web.get("keyless_fallback", True), True)

    @property
    def rescue_enabled(self) -> bool:
        return parse_bool(self.web.get("keyless_rescue", True), True) and self.keyless_enabled

    def use_keyless(self, name: str, api_key: str) -> bool:
        """`free` -> keyless even with a key; `paid` -> keyed even without one; else keyless only when
        there is no key and the free tier is on."""
        tier = self.tier(name)
        if tier != "auto":
            return tier == "free"
        return not api_key and self.keyless_enabled

    # --- cache and budgets -------------------------------------------------------------------------

    @property
    def cache_enabled(self) -> bool:
        value = self.web.get("cache_enabled")
        return True if value is None else bool(value)

    @property
    def cache_ttl(self) -> float:
        minutes = parse_float(self.web.get("cache_ttl_minutes"), 20.0)
        return max(1.0, min(minutes, 1440.0)) * 60.0

    @property
    def cache_exempt_hosts(self) -> tuple[str, ...]:
        value = self.web.get("cache_exempt_hosts")
        return tuple(str(v) for v in value) if isinstance(value, list | tuple) else ()

    @property
    def extract_timeout(self) -> float:
        return parse_float(self.web.get("extract_timeout"), 120.0)

    def char_limit(self, requested: Any) -> int:
        """The caller's budget, else `web.extract_char_limit`, clamped to [2000, 500000]."""
        value = requested if requested is not None else self.web.get("extract_char_limit")
        try:
            return DEFAULT_CHAR_LIMIT if value is None else max(2000, min(int(value), 500_000))
        except (TypeError, ValueError):
            return DEFAULT_CHAR_LIMIT

    # --- the managed Nous Tool Gateway -------------------------------------------------------------

    def gateway_token(self) -> str:
        """`TOOL_GATEWAY_USER_TOKEN`, else the Nous login's access token in `auth.json` (read as
        stored: refreshing an expired login belongs to the model layer's credential store)."""
        if token := self.env("TOOL_GATEWAY_USER_TOKEN"):
            return token
        try:
            store = json.loads((self.home / "auth.json").read_text(encoding="utf-8-sig"))
            state = store["providers"]["nous"]
        except (OSError, ValueError, KeyError, TypeError):
            return ""
        token = state.get("access_token") if isinstance(state, Mapping) else None
        return str(token or "").strip()

    def entitled_gateway_token(self) -> str:
        """The token for the paid gateway routes (Firecrawl, FAL), which need a Nous login: the
        `TOOL_GATEWAY_USER_TOKEN` override alone is not an account. Whether that account is entitled
        is the portal's answer, asked over the network; this build takes a login as entitled."""
        if not self._login():
            return ""
        return self.gateway_token()

    def _login(self) -> bool:
        try:
            store = json.loads((self.home / "auth.json").read_text(encoding="utf-8-sig"))
            state = store["providers"]["nous"]
        except (OSError, ValueError, KeyError, TypeError):
            return False
        return isinstance(state, Mapping) and bool(str(state.get("access_token") or "").strip())

    def gateway_url(self, vendor: str) -> str:
        if explicit := self.env(f"{vendor.upper().replace('-', '_')}_GATEWAY_URL").rstrip("/"):
            return explicit
        domain = self.env("TOOL_GATEWAY_DOMAIN").strip("/") or "nousresearch.com"
        scheme = self.env("TOOL_GATEWAY_SCHEME").lower() or "https"
        return f"{scheme if scheme in ('http', 'https') else 'https'}://{vendor}-gateway.{domain}"


def selection_error(selection: str, failure: str, section: str = "web") -> str:
    return (f"{section} is configured to use {selection} (set via hermes tools), but {failure}. "
            "Run 'hermes tools' to change it.")
