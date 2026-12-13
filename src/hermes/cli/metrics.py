"""The shared-metrics recorder of a process the `hermes` command starts, and the profile's daily census.

`recorder(home, environ)` builds the profile's `hermes.store.metrics.Metrics` with the client resource
(this install's version, OS family, architecture, install method) and the census it records once per
rolling day with `hermes.client.active`: the configuration snapshot (`main`'s
`shared_metrics_snapshot.collect_install_snapshot` and `_install.install_v4_snapshot_fields`) and the
off-default census. Every snapshot field is a bucket, a closed set, a shipped name or a provider id:
server, plugin, skill, job and profile names, paths and URLs are read only to be counted.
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
from pathlib import Path
from typing import Final, Literal
from urllib.parse import urlsplit

from hermes.cli import install
from hermes.core import metrics as m
from hermes.core import units
from hermes.core.config.schema import defaults
from hermes.core.config.store import Unreadable, read_tree
from hermes.core.home import Home, ProfileStore
from hermes.core.layout import config_yaml
from hermes.core.paths import shipped_resources
from hermes.core.platform import is_termux
from hermes.core.profiles import channels
from hermes.core.units import Seconds
from hermes.model.provider_table import providers
from hermes.store.metrics import Metrics

_GIB: Final = 1024 ** 3
_RAM: Final = ((8, "lt_8g"), (16, "8g_to_16g"), (32, "16g_to_32g"), (64, "32g_to_64g"), (128, "64g_to_128g"))
_VERSION_AGE: Final = ((7 * 86_400, "lt_7d"), (30 * 86_400, "7d_to_30d"), (90 * 86_400, "30d_to_90d"))
_TERMINAL_BACKENDS: Final = frozenset({"daytona", "docker", "local", "managed_modal", "modal", "singularity", "ssh",
                                       "vercel_sandbox"})
_LOCAL_PROVIDERS: Final = frozenset({"ollama", "local", "vllm", "llamacpp", "llama.cpp", "llama-cpp", "lmstudio"})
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


def recorder(home: Home, environ: Mapping[str, str]) -> Metrics:
    facts, _stamp = install.read(install.executing_root(), home, environ)
    version, _commit = install.version(facts)
    os_name = "android" if is_termux(environ) else sys.platform
    resource = m.resource(version, os_name, host.machine(), facts.method)
    return Metrics(home.path, resource, install_age=lambda: install_age(home.path),
                   census=lambda: census(home, environ, facts))


def census(home: Home, environ: Mapping[str, str], facts: install.Install) -> tuple[m.InstallSnapshot,
                                                                                  list[m.ConfigOffDefault]]:
    tree = _tree(home.path)
    return snapshot(home, environ, tree, facts), m.off_default(tree, defaults())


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
             facts: install.Install) -> m.InstallSnapshot:
    model = _section(tree, "model")
    provider = _text(model.get("provider"))
    backend = _text(_section(tree, "terminal").get("backend")) or "local"
    memory = _text(_section(tree, "memory").get("provider"))
    hosting: Literal["nous_cloud", "self_hosted"] = (
        "nous_cloud" if _text(environ.get("HERMES_HOSTING")) == "nous_cloud" else "self_hosted")
    prepare = _section(tree, "compression").get("prepare_ahead")
    return m.InstallSnapshot(
        behind_bucket=_behind(home, facts),
        compression_prepare_ahead="on" if prepare is True or _text(prepare) in ("true", "yes", "on", "1") else "off",
        cron_job_count_bucket=m.size_bucket(_cron_jobs(home.path)),
        display_language=_language(_section(tree, "display").get("language")),
        gpu_class=_gpu(),
        hosting=hosting,
        install_age_bucket=m.install_age_bucket(install_age(home.path)),
        local_model_provider_used="yes" if _uses_local_model(tree) else "no",
        main_provider=_provider(provider) if provider else "none",
        mcp_server_count_bucket=m.size_bucket(sum(
            1 for spec in _section(tree, "mcp_servers").values()
            if not (isinstance(spec, Mapping) and spec.get("enabled") is False))),
        memory_provider="builtin" if not memory else memory if memory in _catalog_names() else "plugin",
        messaging_platform_count_bucket=m.size_bucket(_platforms(home, environ, tree)),
        plugin_count_bucket=m.size_bucket(len(enabled) if isinstance(
            enabled := _section(tree, "plugins").get("enabled"), list) else 0),
        profile_count_bucket=m.size_bucket(1 + len(ProfileStore(home.root).profiles())),
        ram_bucket=_ram(),
        release_channel=_channel(home, facts),
        skill_count_bucket=m.size_bucket(_skills(home.path)),
        terminal_backend=backend if backend in _TERMINAL_BACKENDS else "other",
        version_age_bucket=_version_age(facts),
        groups=_groups(home.path))


def _provider(name: str) -> str:
    key = m.identifier(name, m.PROVIDER_MAX)
    if key == "unknown":
        return key
    if key.startswith("custom") or key in _LOCAL_PROVIDERS:
        return "custom"
    shipped = {p.id for p in providers() if p.id} | {"openrouter", "custom"}
    return key if key in shipped else "custom"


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


def _language(raw: object) -> str:
    name = _text(raw) or "en"
    stems = {p.stem.lower() for p in (shipped_resources() / "locales").glob("*.yaml")}
    return name if name in stems else "other"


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
    slots = [_section(tree, "model")]
    for slot in _section(tree, "auxiliary").values():
        if isinstance(slot, Mapping) and (_text(slot.get("provider")) not in _INHERITS_MAIN or all(
                isinstance(slot.get(k), str) and str(slot.get(k)).strip() for k in ("base_url", "api_key"))):
            slots.append(slot)
    return any(_local_slot(slot) for slot in slots)


def _local_slot(slot: Mapping[str, object]) -> bool:
    if _text(slot.get("provider")) in _LOCAL_PROVIDERS:
        return True
    url = slot.get("base_url")
    if not isinstance(url, str) or not url.strip():
        return False
    host_name = (urlsplit(url.strip()).hostname or "").lower()
    if host_name in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host_name.endswith(".local"):
        return True
    parts = host_name.split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        a, b = int(parts[0]), int(parts[1])
        return a in (10, 127) or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168)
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


def _channel(home: Home, facts: install.Install) -> str:
    """`stable`, `main` (canary builds of main too) or `dev`, from the install's channel or its branch."""
    try:
        _found, stamp = install.read(facts.root, home, {})
        name = install.channel(facts, install.settings(stamp, str(home.root / "config.yaml"), facts.id))
    except (ValueError, OSError):
        return "unknown"
    if name != "main" or install.package_channel(facts.packaged):
        return {"stable": "stable", "main": "main", "canary": "main"}.get(name, "unknown")
    branch = facts.checkout.branch if facts.checkout else None
    if not branch:
        return "unknown"
    return "main" if branch in ("main", "master") else "dev"


def _version_age(facts: install.Install) -> str:
    committed = facts.packaged.get("commitDate") if isinstance(facts.packaged, Mapping) else None
    if not isinstance(committed, (int, float)) or committed <= 0:
        return "unknown"
    return m.bucket(max(0.0, time.time() - float(committed)), _VERSION_AGE, "gte_90d")


def _behind(home: Home, facts: install.Install) -> str:
    """Commits behind, only from the update check's cached result for this exact revision, under 7 days old."""
    try:
        cached = json.loads((home.path / "source-checks" / f"{facts.id}.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return "unknown"
    status = cached.get("status") if isinstance(cached, dict) else None
    identity = cached.get("identity") if isinstance(cached, dict) else None
    behind = status.get("behind") if isinstance(status, dict) else None
    ts = cached.get("ts") if isinstance(cached, dict) else None
    head = identity.get("head") if isinstance(identity, dict) else None
    current = facts.checkout.head if facts.checkout else None
    if (isinstance(behind, bool) or not isinstance(behind, int) or behind < 0 or not isinstance(ts, (int, float))
            or not 0 <= time.time() - ts < _WEEK or (head and current and head != current)):
        return "unknown"
    return m.count_bucket(behind)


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
