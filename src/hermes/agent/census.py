"""A profile's shared-metrics recorder, as every surface builds it, and the profile's daily census.

`recorder(home, environ)` builds the profile's `hermes.store.metrics.Metrics` with the client resource
(this install's version, OS family, architecture, install method: one answer for every surface of an
install, so one day is one package) and the census it records once per rolling day with
`hermes.client.active`: the configuration snapshot (`main`'s `shared_metrics_snapshot.collect_install_snapshot`
and `_install.install_v4_snapshot_fields`) and the off-default census. Every snapshot field is a bucket, a
closed set, a shipped name or a provider id: server, plugin, skill, job and profile names, paths and URLs
are read only to be counted.

The install facts `main` reads from its update machinery (release channel, version age, commits behind)
come from the install stamp a packaged build carries; a source checkout reports them `unknown`.
"""

import contextlib
import json
import os
import platform as host
import sqlite3
import sys
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Final, Literal

import psutil

from hermes.core import i18n, units
from hermes.core import metrics as m
from hermes.core.config.schema import defaults
from hermes.core.config.store import Unreadable, read_tree
from hermes.core.endpoint import ALIASES, Endpoint
from hermes.core.home import Home, ProfileStore
from hermes.core.layout import config_yaml
from hermes.core.paths import shipped_resources
from hermes.core.platform import container_in, is_termux, managed_system
from hermes.core.profiles import channels
from hermes.core.scalars import parse_bool
from hermes.core.units import EpochSeconds, Seconds
from hermes.model import providers
from hermes.model.custom_endpoints import find as find_named
from hermes.model.routing import is_local
from hermes.store.metrics import Metrics

_GIB: Final = 1024 ** 3
_RAM: Final = ((8, "lt_8g"), (16, "8g_to_16g"), (32, "16g_to_32g"), (64, "32g_to_64g"), (128, "64g_to_128g"))
_VERSION_AGE: Final = ((7 * 86_400, "lt_7d"), (30 * 86_400, "7d_to_30d"), (90 * 86_400, "30d_to_90d"))
_TERMINAL_BACKENDS: Final = frozenset({"daytona", "docker", "local", "managed_modal", "modal", "singularity", "ssh",
                                       "vercel_sandbox"})
# Shipped ids `main` routes through its generic `custom` provider (`custom_provider_aliases`): the server and
# its model ids are the user's own, so the provider reads `custom`.
_CUSTOM_ALIASES: Final = frozenset({"ollama", "local", "vllm", "llamacpp", "llama.cpp", "llama-cpp"})
# A provider that is a server on the user's machine (`main`'s `_LOCAL_PROVIDER_ALIASES` and its loopback
# providers, `user_named_model_providers`): LM Studio keeps its own id but is still a local model.
_LOCAL_PROVIDERS: Final = _CUSTOM_ALIASES | {"lmstudio", "lm-studio", "lm_studio"}
_INHERITS_MAIN: Final = frozenset({"", "auto", "main"})
_WEEK: Final = 7 * 86_400
_GPU_VENDORS: Final = {"10de": "nvidia", "1002": "amd", "8086": "intel"}
_SKILL_CAP: Final = 251
_ROOMS: Final = (
    "SELECT r.room_id, r.disbanded_at IS NOT NULL,"
    " EXISTS (SELECT 1 FROM hosted_room_events e WHERE e.room_id = r.room_id"
    " AND e.kind = 'message.user' AND e.created_at >= :since),"
    " r.created_at >= :since,"
    " EXISTS (SELECT 1 FROM hosted_room_links l WHERE l.room_id = r.room_id)"
    " FROM hosted_rooms r WHERE r.authority_gateway_id NOT LIKE '%:gateway-store'")


def provider_metric(raw: str) -> str:
    """A shipped provider id (`main`'s `provider_metric_name`); a user-named provider (a custom endpoint,
    `custom:<name>`, a local server's alias, an id this build does not ship) reads `custom`."""
    name = m.identifier(raw, m.PROVIDER_MAX)
    if name == "unknown":
        return name
    if name.startswith("custom") or name in _CUSTOM_ALIASES:
        return "custom"
    return name if name in _shipped() else "custom"


def _shipped() -> frozenset[str]:
    """Every provider id this build ships and every spelling of one (`glm`, `lm-studio`: `main`'s
    `provider_names` counts its alias tables as shipped names), and `openai`, the direct alias."""
    ids = frozenset(p.id for p in providers() if p.id) | {"openrouter", "custom", "openai"}
    return ids | {spelling for spelling, canonical in ALIASES.entries.items() if canonical in ids}


def recorder(home: Home, environ: Mapping[str, str]) -> Metrics:
    stamp = _stamp()
    return Metrics(home.path, client_resource(home, environ), install_age=lambda: install_age(home.path),
                   census=lambda: census(home, environ, stamp), started=process_started())


def client_resource(home: Home, environ: Mapping[str, str]) -> m.Resource:
    """The install's version (its distribution's), the OS family (Termux reads `android`), the
    architecture and how it was installed (`main`'s `detect_client_install_method` order: the code's own
    stamp, the managed marker, a Nix store path, a git checkout, else pip)."""
    try:
        version = metadata.version("hermes-agent")
    except metadata.PackageNotFoundError:
        version = "unknown"
    os_name = "android" if is_termux(environ) else sys.platform
    return m.resource(version, os_name, host.machine(), _install_method(home, environ))


def _install_method(home: Home, environ: Mapping[str, str]) -> str:
    """`main`'s `detect_install_method`: the code tree's `.install_method` stamp, the home's (a `docker`
    one only inside a container), the managed marker, a Nix store path, a git checkout, else `unknown`."""
    root = shipped_resources()
    if method := _method_stamp(root / ".install_method"):
        return method
    method = _method_stamp(home.path / ".install_method")
    if method and (method != "docker" or container_in(environ)):
        return method
    if (managed := managed_system(home, environ)) is not None:
        return managed.lower().replace(" ", "-")
    if str(root.resolve()).startswith("/nix/store/"):
        return "nix"
    return "git" if (root / ".git").exists() else "unknown"


def _method_stamp(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig").strip().lower()
    except OSError:
        return ""


def _stamp() -> Mapping[str, object]:
    """The install stamp a packaged build carries (`install-stamp.json` at the code's root), or {}."""
    try:
        data = json.loads((shipped_resources() / "install-stamp.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def process_started() -> EpochSeconds | None:
    """When this process started (epoch seconds), as the OS records it."""
    try:
        return units.epoch_seconds(psutil.Process(os.getpid()).create_time())
    except (psutil.Error, OSError, units.UnitError):
        return None


def census(home: Home, environ: Mapping[str, str], stamp: Mapping[str, object]) -> tuple[
        m.InstallSnapshot, list[m.ConfigOffDefault]]:
    tree = _tree(home.path)
    return snapshot(home, environ, tree, stamp), m.off_default(tree, defaults())


def _tree(path: Path) -> Mapping[str, object]:
    try:
        return read_tree(config_yaml(path))
    except (FileNotFoundError, Unreadable):
        return {}


def _section(tree: object, *keys: str) -> Mapping[str, object]:
    for key in keys:
        tree = tree.get(key) if isinstance(tree, Mapping) else None
    return tree if isinstance(tree, Mapping) else {}


def _text(value: object) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def snapshot(home: Home, environ: Mapping[str, str], tree: Mapping[str, object],
             stamp: Mapping[str, object]) -> m.InstallSnapshot:
    model = _section(tree, "model")
    provider = _text(model.get("provider"))
    backend = _text(_section(tree, "terminal").get("backend")) or "local"
    memory = _text(_section(tree, "memory").get("provider"))
    hosting: Literal["nous_cloud", "self_hosted"] = (
        "nous_cloud" if _text(environ.get("HERMES_HOSTING")) == "nous_cloud" else "self_hosted")
    return m.InstallSnapshot(
        behind_bucket="unknown",
        compression_prepare_ahead="on" if parse_bool(_section(tree, "compression").get("prepare_ahead")) else "off",
        cron_job_count_bucket=m.size_bucket(_cron_jobs(home.path)),
        display_language=_language(home.path, environ, _section(tree, "display").get("language")),
        gpu_class=_gpu(),
        hosting=hosting,
        install_age_bucket=m.install_age_bucket(install_age(home.path)),
        local_model_provider_used="yes" if _uses_local_model(tree) else "no",
        main_provider=provider_metric(provider) if provider else "none",
        mcp_server_count_bucket=m.size_bucket(sum(
            1 for spec in _section(tree, "mcp_servers").values()
            if not (isinstance(spec, Mapping) and spec.get("enabled") is False))),
        memory_provider="builtin" if not memory else memory if memory in _catalog_names() else "plugin",
        messaging_platform_count_bucket=m.size_bucket(_platforms(home, environ, tree)),
        plugin_count_bucket=m.size_bucket(len(enabled) if isinstance(
            enabled := _section(tree, "plugins").get("enabled"), list) else 0),
        profile_count_bucket=m.size_bucket(1 + len(ProfileStore(home.root).profiles())),
        ram_bucket=_ram(),
        release_channel=_channel(stamp),
        skill_count_bucket=m.size_bucket(_skills(home.path)),
        terminal_backend=backend if backend in _TERMINAL_BACKENDS else "other",
        version_age_bucket=_version_age(stamp),
        groups=_groups(home.path))


def install_age(home: Path) -> Seconds | None:
    """Seconds since the profile's first session started (0 for a profile with none yet); None when
    its `state.db` cannot be read."""
    database = home / "state.db"
    if not database.exists():
        return units.seconds(0.0)
    try:
        with contextlib.closing(sqlite3.connect(f"{database.absolute().as_uri()}?mode=ro", uri=True,
                                                timeout=1)) as db:
            row = db.execute("SELECT MIN(started_at) FROM sessions").fetchone()
    except sqlite3.Error:
        return None
    first = row[0] if row is not None and isinstance(row[0], (int, float)) else None
    return units.seconds(0.0 if first is None else max(0.0, time.time() - float(first)))


def _cron_jobs(home: Path) -> int:
    try:
        jobs = json.loads((home / "cron" / "jobs.json").read_text(encoding="utf-8-sig")).get("jobs", [])
    except (OSError, ValueError, AttributeError):
        return 0
    return sum(1 for job in jobs if isinstance(job, dict) and job.get("enabled", True))


def _skills(home: Path) -> int:
    root = home / "skills"
    count = 0
    for _ in root.rglob("SKILL.md") if root.is_dir() else ():
        count += 1
        if count >= _SKILL_CAP:
            break
    return count


def _language(home: Path, environ: Mapping[str, str], configured: object) -> str:
    """The language the profile's text is in, as every surface resolves it (`HERMES_LANGUAGE`, else
    `display.language`, an alias or a regional tag naming its catalog, else English); one the user
    supplied in the profile's own `locales/` reads `other` (`main`'s `display_language_metric_name`)."""
    name = i18n.profile_language(home, configured, environ)
    return name if (i18n.LOCALES / f"{name}.yaml").is_file() else "other"


def _catalog_names() -> frozenset[str]:
    return frozenset(p.stem.lower() for p in (shipped_resources() / "plugin-catalog").glob("*.yaml"))


def _platforms(home: Home, environ: Mapping[str, str], tree: Mapping[str, object]) -> int:
    try:
        raw = (home.path / ".env").read_bytes()
    except OSError:
        raw = b""
    env = channels.values(raw, home.path, home.path, environ) if raw else {}
    return len(channels.running(dict(tree), env))


def _uses_local_model(tree: Mapping[str, object]) -> bool:
    """The main model or an auxiliary task that routes itself (a named provider, or a bare `base_url` with
    an `api_key`, which runs as `custom` under `provider: auto`) is served by a local server: a local
    provider, a local endpoint (`routing.is_local`), or a named endpoint (`providers:`, `custom_providers:`)
    at a local address (`main`'s `local_model_provider_used`, f6f0d47d2b)."""
    slots = [_section(tree, "model")]
    for slot in _section(tree, "auxiliary").values():
        if isinstance(slot, Mapping) and (_text(slot.get("provider")) not in _INHERITS_MAIN or all(
                isinstance(slot.get(k), str) and str(slot.get(k)).strip() for k in ("base_url", "api_key"))):
            slots.append(slot)
    return any(_local_slot(tree, slot) for slot in slots)


def _local_slot(tree: Mapping[str, object], slot: Mapping[str, object]) -> bool:
    provider = _text(slot.get("provider"))
    if provider in _LOCAL_PROVIDERS or _local_url(slot.get("base_url")):
        return True
    named = None if provider in _INHERITS_MAIN else find_named(tree, provider, _shipped())
    return named is not None and _local_url(named.base_url)


def _local_url(url: object) -> bool:
    try:
        return isinstance(url, str) and bool(url.strip()) and is_local(Endpoint.parse(url))
    except ValueError:
        return False


def _ram() -> str:
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return "unknown"
    return m.bucket(total * 1.1 / _GIB, _RAM, "gte_128g") if total > 0 else "unknown"


def _gpu() -> str:
    """The highest-priority GPU vendor (`main`'s `hermes_platform.host.facts.gpu_class`): native arm64
    macOS; on Linux the NVIDIA driver, the WSL GPU bridge, then the DRM cards' PCI vendor ids."""
    if sys.platform == "darwin":
        return "apple_silicon" if host.machine().lower() == "arm64" else "unknown"
    if sys.platform != "linux":
        return "unknown"
    if Path("/proc/driver/nvidia/version").exists() or Path("/usr/lib/wsl/lib/libcuda.so.1").exists():
        return "nvidia"
    try:
        cards = sorted(e for e in os.listdir("/sys/class/drm") if e.startswith("card") and "-" not in e)[:16]
    except OSError:
        return "unknown"
    vendors = []
    for card in cards:
        try:
            vendors.append(Path(f"/sys/class/drm/{card}/device/vendor").read_text()[:16].strip().lower())
        except OSError:
            vendors.append("")
    if vendors and not any(vendors):
        return "unknown"
    found = {_GPU_VENDORS.get(v.removeprefix("0x")) for v in vendors}
    return next((name for name in ("nvidia", "amd", "intel") if name in found), "none")


def _channel(stamp: Mapping[str, object]) -> str:
    """A packaged build's baked channel (canary builds of main read `main`); `unknown` otherwise."""
    channel = stamp.get("channel")
    return {"stable": "stable", "main": "main", "canary": "main", "dev": "dev"}.get(
        channel.strip().lower() if isinstance(channel, str) else "", "unknown")


def _version_age(stamp: Mapping[str, object]) -> str:
    committed = stamp.get("commitDate")
    if not isinstance(committed, (int, float)) or isinstance(committed, bool) or committed <= 0:
        return "unknown"
    return m.bucket(max(0.0, time.time() - float(committed)), _VERSION_AGE, "gte_90d")


def _groups(home: Path) -> m.GroupChats | None:
    database = home / "state.db"
    if not database.is_file():
        return m.GroupChats("0", "0", "0", "0")
    in_use = any(Path(f"{database}{suffix}").exists() for suffix in ("-wal", "-shm"))
    uri = f"{database.absolute().as_uri()}?mode=ro{'' if in_use else '&immutable=1'}"
    try:
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if "hosted_rooms" not in tables:
                return m.GroupChats("0", "0", "0", "0")
            since = datetime.now(UTC).timestamp() - _WEEK
            live = [flags for _room, disbanded, *flags in db.execute(_ROOMS, {"since": since}) if not disbanded]
    except sqlite3.Error:
        return None
    return m.GroupChats(m.size_bucket(len(live)), *(m.size_bucket(sum(f[i] for f in live)) for i in range(3)))
