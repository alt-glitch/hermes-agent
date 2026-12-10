"""Availability facts several tool families share, each a pure read of `SurfaceContext` (plus a
`find_spec` or a small file read). No subprocess, no network.

`ctx.environ` is the profile's effective environment: the process environment with the profile's
`.env` secrets merged in.
"""
from __future__ import annotations

import importlib.util
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from hermes.core import platform
from hermes.core.paths import user_home
from hermes.core.scalars import parse_bool
from hermes.tools.types import SurfaceContext

if TYPE_CHECKING:
    from hermes.core.config.store import Config


class Settings(Protocol):
    """What a setting read needs: a surface build and a tool call both carry these."""

    @property
    def config(self) -> Config: ...
    @property
    def environ(self) -> Mapping[str, str]: ...


def section(ctx: Settings, name: str) -> dict[str, Any]:
    """A config section as a dict; a null or malformed one reads as empty."""
    value = ctx.config.get(name)
    return value if isinstance(value, dict) else {}


def env(ctx: Settings, name: str) -> str:
    return (ctx.environ.get(name) or "").strip()


def flag(ctx: SurfaceContext, name: str) -> bool:
    return parse_bool(ctx.environ.get(name), False)


def terminal_setting(ctx: Settings, key: str, env_name: str, default: str) -> str:
    """A `terminal.*` setting: a key written in config.yaml beats the `TERMINAL_*` variable, which
    beats the default."""
    user = ctx.config.user.get("terminal") if isinstance(ctx.config.user, dict) else None
    if isinstance(user, dict) and user.get(key) not in (None, ""):
        return str(user[key]).strip()
    return env(ctx, env_name) or str(section(ctx, "terminal").get(key) or default).strip()


def terminal_backend(ctx: Settings) -> str:
    return terminal_setting(ctx, "backend", "TERMINAL_ENV", "local")


_SANDBOXES = frozenset({"modal", "daytona", "vercel_sandbox", "singularity"})


def terminal_isolated(ctx: Settings) -> bool:
    """Commands cannot touch the host: a cloud sandbox, or docker with no host path mounted."""
    backend = terminal_backend(ctx)
    if backend in _SANDBOXES:
        return True
    if backend != "docker":
        return False
    mounts = section(ctx, "terminal").get("docker_volumes") or env(ctx, "TERMINAL_DOCKER_VOLUMES")
    mount_cwd = parse_bool(terminal_setting(ctx, "docker_mount_cwd_to_workspace",
                                            "TERMINAL_DOCKER_MOUNT_CWD_TO_WORKSPACE", "false"), False)
    return not mounts and not mount_cwd


def which(ctx: SurfaceContext, name: str) -> str | None:
    return platform.which(name, platform.Search.for_child(ctx.environ, parent=ctx.environ))


def module_findable(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def extra_available(ctx: SurfaceContext, extra: str) -> bool:
    return ctx.packages.available(extra)


def extra_supported(ctx: SurfaceContext, extra: str) -> bool:
    return ctx.packages.supported(extra)


def lazy_installs_allowed(ctx: SurfaceContext) -> bool:
    if env(ctx, "HERMES_DISABLE_LAZY_INSTALLS").lower() in ("1", "true", "yes"):
        return False
    return parse_bool(section(ctx, "security").get("allow_lazy_installs", True), True)


def runtime_binary(ctx: SurfaceContext, package: str, binary: str) -> Path | None:
    """The binary of a pm-installed runtime package, read from the store's facts the way
    `pm.installed_package` reads them (store = HERMES_RUNTIME_DIR). Only that store is consulted."""
    store = env(ctx, "HERMES_RUNTIME_DIR")
    if not store:
        return None
    try:
        facts = json.loads((Path(store) / "facts.json").read_text(encoding="utf-8"))
        entry = facts["packages"][package]["entry"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    path = Path(store).resolve() / entry / binary
    return path if path.is_file() else None


def cdp_override(ctx: SurfaceContext) -> str:
    """The configured CDP endpoint, no network: `BROWSER_CDP_URL`, then `browser.cdp_url`. A live
    `/browser connect` endpoint belongs to an interactive session and is not modelled here."""
    return env(ctx, "BROWSER_CDP_URL") or str(section(ctx, "browser").get("cdp_url") or "").strip()


def browser_harness_available() -> bool:
    return module_findable("browser_harness")


def native_tool_images(ctx: SurfaceContext) -> bool:
    """Whether images ride back inside tool results to the main model. The answer needs the model
    catalog in every branch (even `agent.image_input_mode: native` requires the model to be attested
    vision-capable), and `SurfaceContext` does not carry that yet, so it reads as False: the text-first
    browser header, and vision_analyze only through an auxiliary client."""
    return False


def home_path(ctx: SurfaceContext) -> str:
    """The profile home the environment names (HERMES_HOME, else `~/.hermes`)."""
    return env(ctx, "HERMES_HOME") or os.path.join(user_home(ctx.environ) or "~", ".hermes")


def display_home(ctx: SurfaceContext) -> str:
    """The profile home as tool descriptions spell it: `~/...` under the user's home."""
    base, home = user_home(ctx.environ), home_path(ctx)
    if base and (home == base or home.startswith(base.rstrip(os.sep) + os.sep)):
        return "~/" + Path(os.path.relpath(home, base)).as_posix()
    return home
