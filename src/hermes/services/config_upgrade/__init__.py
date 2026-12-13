"""Every start brings the active profile's older config.yaml up to this build's schema first.

``main`` does it on its first start after an update; a user arriving from ``main`` meets this
build the same way: one line on stderr says what changed and where the copy of the old file is.
A server that loads another profile's config (the gateway serving several profiles) calls
``on_start(..., quiet=True)`` before it reads it: the same pass, its lines in the log. Readers of
the configuration only ever see a file at this build's version (or one this build leaves alone:
newer, below the support floor, unwritable).
The pass itself is ``hermes.core.config.upgrade``; this module gathers what its steps read besides
the file (the toolsets the tool table knows, the MCP screen, the home's plugins, the AGENT_BROWSER_*
settings, pm's store, the left-core features the home used).
"""

import logging
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from hermes.core.config import migrations, schema, upgrade
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.home import Home
from hermes.core.profiles.ownership import marker

log = logging.getLogger("hermes.config")


__all__ = ["context", "on_start"]


def on_start(home: Home, environ: Mapping[str, str], *, quiet: bool = False) -> None:
    """Upgrade the profile's config.yaml when a pass is due; say so in one line (plus any line a
    step requires the user to read). Never stops the command: a failure is reported and the file
    stays as it was. *quiet*: every line goes to the log only (a server, not a terminal)."""

    # The backend maintaining this home will migrate it. A host inventory
    # command must not inspect that backend's .env or change its files.
    if marker(home):
        return

    def say(text: str) -> None:
        if quiet:
            log.warning("%s", text)
        else:
            sys.stderr.write(text + "\n")

    _prepare_ports(home, environ, say)
    try:
        done = upgrade.upgrade(home.path, lambda raw, text: context(home, environ, raw, text), environ=environ)
    except Unreadable:
        return  # the command reports an unreadable file itself
    except Exception as error:  # health: allow BLE001 -- the command still runs on the file as it is
        log.exception("config upgrade failed")
        if not quiet:
            sys.stderr.write(f"Warning: config.yaml was not upgraded ({type(error).__name__}: {error}); "
                             "it is read as it is.\n")
        return
    if done is None:
        return
    shown = _shown(home.path / "config.yaml", environ)
    copy = f"; the previous file is kept as {done.backups[0].name}" if done.backups else ""
    since = "" if done.from_version is None else f" from version {done.from_version}"
    line = f"Upgraded {shown}{since} to version {done.to_version}{copy}."
    say(line)
    for notice in (*done.startup_notices, *done.warnings):
        say(notice.strip())
    log.info("%s Steps: %s", line, ", ".join(done.applied) or "none")
    for notice in done.notices:
        log.info("config upgrade: %s", notice.strip())


def _prepare_ports(home: Home, environ: Mapping[str, str], say: Callable[[str], None]) -> None:
    """An enabled port's Python packages, prepared once when a profile from `main` arrives without them."""
    from hermes.plugins.installation.ops import prepare_enabled_ports

    try:
        lines = prepare_enabled_ports(home, environ)
    except (OSError, Unreadable, ValueError):  # the command still runs; the plugin is listed with its reason
        log.exception("preparing enabled plugins' packages failed")
        return
    for line in lines:
        say(line)


def context(home: Home, environ: Mapping[str, str], raw: Mapping[str, object], text: str) -> migrations.Context:
    """What the ladder's steps read besides the document, for ``home`` as the launch home."""
    dotenv = ConfigStore(home.path).env().raw
    return migrations.Context(
        defaults=schema.defaults(), home_label=_shown(home.path, environ), user_plugins=_user_plugins(home.path),
        toolset_keys=_toolset_keys(),
        browser=migrations.BrowserEnvironment(_browser_env(dotenv, environ), Path.cwd(),
                                              Path(environ.get("HOME") or Path.home()), _pm_roots(environ)),
        core_use=_core_use(raw, dotenv, environ), config_text=text, mcp_check=_mcp_check)


def _shown(path: Path, environ: Mapping[str, str]) -> str:
    account = environ.get("HOME") or str(Path.home())
    try:
        return "~/" + path.relative_to(account).as_posix()
    except ValueError:
        return str(path)


def _user_plugins(home: Path) -> tuple[str, ...]:
    """v21: each plugin directory with a ``plugin.yaml``/``.yml``, by its manifest's ``name``."""
    from hermes.core.config import yaml

    found = []
    try:
        entries = sorted((home / "plugins").iterdir())
    except OSError:
        return ()
    for entry in entries:
        manifest = next((entry / n for n in ("plugin.yaml", "plugin.yml") if (entry / n).is_file()), None)
        if manifest is None:
            continue
        try:
            name = yaml.parse(manifest.read_text(encoding="utf-8-sig")).get("name")
        except (OSError, ValueError):
            name = None
        found.append(str(name) if isinstance(name, str) and name.strip() else entry.name)
    return tuple(found)


def _toolset_keys() -> frozenset[str]:
    from hermes.tools.toolsets import Table

    table = Table.load()
    return table.configurable_keys | table.plugin_keys


def _mcp_check(name: object, entry: Mapping[str, object]) -> list[str]:
    from hermes.tools.mcp import screen

    return screen(str(name), entry)


def _browser_env(dotenv: Mapping[str, str], environ: Mapping[str, str]) -> dict[str, str]:
    """AGENT_BROWSER_* as the home set them: its .env first, then the process environment."""
    names = {n for n in (*dotenv, *environ) if n.startswith("AGENT_BROWSER_")}
    return {n: (dotenv.get(n) or environ.get(n) or "") for n in sorted(names)}


def _pm_roots(environ: Mapping[str, str]) -> tuple[str, ...]:
    """Where pm keeps its tools (its Chromium among them): a path there is pm's, not the user's."""
    try:
        from pm import Layout

        layout = Layout.resolve(dict(environ))
    except Exception:  # health: allow BLE001 -- no pm layout is no pm store: nothing is pm's
        return ()
    return tuple(sorted({os.path.realpath(layout.store), os.path.realpath(layout.root / "tools")}))


def _core_use(raw: Mapping[str, object], dotenv: Mapping[str, str],
              environ: Mapping[str, str]) -> dict[int, tuple[str, ...]]:
    """The features that left core at v52 and v55 this home ran: their plugin is marked in
    ``_left_core_used`` so ``main`` (the way back) installs it once instead of only naming it."""

    def env(name: str) -> str:
        return (dotenv.get(name) or environ.get(name) or "").strip()

    used: dict[int, tuple[str, ...]] = {}
    if _camofox_in_use(raw, env):
        used[52] = ("camofox",)
    labs = tuple(dict.fromkeys(plugin for plugin, platform, creds in _LABS_55
                               if _platform_in_use(raw, platform, creds, env)))
    if labs:
        used[55] = labs
    return used


def _camofox_in_use(raw: Mapping[str, object], env: Callable[[str], str]) -> bool:
    """Core selected Camofox when no CDP endpoint won, no stored selection named another backend,
    and CAMOFOX_URL was set; a leftover ``browser.camofox`` block never selected it."""
    browser = raw.get("browser") if isinstance(raw.get("browser"), dict) else {}
    assert isinstance(browser, dict)
    if str(browser.get("cdp_url") or "").strip() or env("BROWSER_CDP_URL"):
        return False
    if str(browser.get("use_gateway")).strip().lower() in ("true", "1", "yes", "on"):
        return False
    selected = str(browser.get("cloud_provider") or "").strip().lower()
    return selected == "camofox" if selected else bool(env("CAMOFOX_URL"))


# (plugin, platform, credential env pairs: any pair fully set counts)
_LABS_55 = (
    ("dingtalk", "dingtalk", (("DINGTALK_CLIENT_ID", "DINGTALK_CLIENT_SECRET"), ("DINGTALK_WEBHOOK_URL",))),
    ("wecom", "wecom", (("WECOM_BOT_ID", "WECOM_SECRET"),)),
    ("wecom", "wecom_callback", (("WECOM_CALLBACK_CORP_ID", "WECOM_CALLBACK_CORP_SECRET"),)),
)


def _platform_in_use(raw: Mapping[str, object], platform: str, creds: tuple[tuple[str, ...], ...],
                     env: Callable[[str], str]) -> bool:
    """Core ran the platform: not disabled as a plugin, and its block on or a credential set present
    (an explicit ``enabled: false`` vetoes the credentials)."""
    plugins = raw.get("plugins") if isinstance(raw.get("plugins"), dict) else {}
    assert isinstance(plugins, dict)
    disabled = plugins.get("disabled")
    if isinstance(disabled, list) and f"platforms/{platform}" in map(str, disabled):
        return False
    platforms = raw.get("platforms") if isinstance(raw.get("platforms"), dict) else {}
    assert isinstance(platforms, dict)
    block = platforms.get(platform)
    if isinstance(block, dict) and "enabled" in block:
        return str(block["enabled"]).strip().lower() in ("true", "1", "yes", "on")
    return any(all(env(name) for name in pair) for pair in creds)
