"""The `browser.*` settings one call reads, parsed once from the profile's config and environment.

The cloud provider is chosen the way `hermes tools` writes it: a written `browser.cloud_provider` is the
user's pick (`local`/`camofox` mean no cloud, `nous` is Browser Use through the Nous gateway); with no
key written, Browser Use then Browserbase are picked up from their credentials. Firecrawl is reached
only by name, since its key is shared with the web tools.
"""

import enum
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core import units
from hermes.core.paths import expand_user
from hermes.core.scalars import parse_bool, parse_float, parse_int
from hermes.tools.registry.types import ToolContext

BROWSER_USE, BROWSERBASE, FIRECRAWL = "browser-use", "browserbase", "firecrawl"
PROVIDERS = (BROWSER_USE, BROWSERBASE, FIRECRAWL)
_NOUS = "nous"


class DialogPolicy(enum.Enum):
    MUST_RESPOND = "must_respond"
    AUTO_DISMISS = "auto_dismiss"
    AUTO_ACCEPT = "auto_accept"


@dataclass(frozen=True, slots=True)
class Cloud:
    """The cloud provider in effect. `selected` is what the user wrote (None: auto-detected)."""

    name: str
    selected: str | None
    managed: bool              # Browser Use through the Nous gateway


@dataclass(frozen=True, slots=True)
class Settings:
    cdp_override: str          # live `/browser connect` > BROWSER_CDP_URL > browser.cdp_url
    cloud: Cloud | None
    engine: str                # "auto" (Chromium) | "lightpanda"
    headed: bool
    auto_local: bool           # private URLs go to a local sidecar under a cloud provider
    user_data_dir: str         # a persistent profile shared by every session ("" = throwaway)
    executable: str
    chromium_args: tuple[str, ...]
    launch_timeout: float
    inactivity_timeout: units.Seconds
    dialog_policy: DialogPolicy
    dialog_timeout: units.Seconds
    real_profile: bool         # `browser.use_real_profile` consent
    real_profile_pin: str      # the source profile folder to snapshot ("" = the browser's last used)
    real_profile_autoclose: bool  # a locked-profile error offers `hermes browser close-profile`
    terminal_local: bool

    @property
    def local_backend(self) -> bool:
        """The browser runs here and so does the terminal: the browser reaches nothing the terminal can't."""
        return not self.cdp_override and self.cloud is None and self.terminal_local


def _section(ctx: ToolContext, name: str) -> Mapping[str, Any]:
    value = ctx.config.get(name)
    return value if isinstance(value, Mapping) else {}


def _user_browser(ctx: ToolContext) -> Mapping[str, Any]:
    user = ctx.config.user if isinstance(ctx.config.user, Mapping) else {}
    value = user.get("browser")
    return value if isinstance(value, Mapping) else {}


def _env(ctx: ToolContext, name: str) -> str:
    return (ctx.environ.get(name) or "").strip()


def cdp_override(ctx: ToolContext, live: str = "") -> str:
    return live or _env(ctx, "BROWSER_CDP_URL") or str(_section(ctx, "browser").get("cdp_url") or "").strip()


def _cloud(ctx: ToolContext) -> Cloud | None:
    raw = _user_browser(ctx)
    gateway = parse_bool(raw.get("use_gateway"), False)
    if "cloud_provider" in raw or gateway:
        name = _NOUS if gateway else (str(raw.get("cloud_provider") or "").strip().lower() or "local")
        if name in ("local", "camofox"):
            return None
        if name == _NOUS:
            return Cloud(BROWSER_USE, _NOUS, True)
        return Cloud(name, name, False) if name in PROVIDERS else None
    if _env(ctx, "BROWSER_USE_API_KEY"):
        return Cloud(BROWSER_USE, None, False)
    if _env(ctx, "BROWSERBASE_API_KEY") and _env(ctx, "BROWSERBASE_PROJECT_ID"):
        return Cloud(BROWSERBASE, None, False)
    return None


def _args(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        value = value.replace("\n", ",").split(",")
    items = value if isinstance(value, list | tuple) else []
    return tuple(s for s in (str(v).strip() for v in items) if s)


def _user_data_dir(ctx: ToolContext, raw: object) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    text = expand_user(text, ctx.environ)
    return text if os.path.isabs(text) else str(Path(ctx.home.path) / text)


def _terminal_local(ctx: ToolContext) -> bool:
    user = ctx.config.user.get("terminal") if isinstance(ctx.config.user, Mapping) else None
    backend = user.get("backend") if isinstance(user, Mapping) and user.get("backend") else None
    backend = backend or _env(ctx, "TERMINAL_ENV") or _section(ctx, "terminal").get("backend") or "local"
    return str(backend).strip().lower() in ("local", "")


def read(ctx: ToolContext, live_cdp: str = "") -> Settings:
    b = _section(ctx, "browser")
    engine = str(b.get("engine") or "auto").strip().lower()
    policy = str(b.get("dialog_policy") or "").strip()
    dialog_timeout = parse_float(b.get("dialog_timeout_s"), 300.0)
    return Settings(
        cdp_override=cdp_override(ctx, live_cdp),
        cloud=_cloud(ctx),
        engine="lightpanda" if engine == "lightpanda" else "auto",
        headed=parse_bool(b.get("headed"), False),
        auto_local=parse_bool(b.get("auto_local_for_private_urls", True), True),
        user_data_dir=_user_data_dir(ctx, b.get("user_data_dir")),
        executable=expand_user(str(b.get("executable_path") or "").strip(), ctx.environ),
        chromium_args=_args(b.get("chromium_args")),
        launch_timeout=float(max(parse_int(b.get("command_timeout"), 30, lo=5), 120)),
        inactivity_timeout=units.seconds(max(parse_int(_user_browser(ctx).get("inactivity_timeout")
                                                       or _env(ctx, "BROWSER_INACTIVITY_TIMEOUT"), 120), 30)),
        dialog_policy=next((p for p in DialogPolicy if p.value == policy), DialogPolicy.MUST_RESPOND),
        dialog_timeout=units.seconds(dialog_timeout if dialog_timeout > 0 else 300.0),
        real_profile=parse_bool(b.get("use_real_profile"), False),
        real_profile_pin=str(b.get("real_profile_pin") or "").strip(),
        real_profile_autoclose=parse_bool(b.get("real_profile_autoclose"), False),
        terminal_local=_terminal_local(ctx),
    )
