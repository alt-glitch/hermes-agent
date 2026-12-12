"""Supply-chain audit of the installed environment and the profile's declared dependencies.

The service only sends package names, ecosystems and exact versions to OSV. A package's
association with a profile, local plugin or MCP server remains local. Incomplete batch
responses must not be reported as a clean audit.
"""
import json
import re
import tomllib
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from importlib import metadata
from pathlib import Path
from typing import Any

import httpx

from hermes.core import tls
from hermes.core.config.store import ConfigStore

_TIERS = {"UNKNOWN": 0, "LOW": 1, "MODERATE": 2, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
_PIN = re.compile(r"\s*([a-zA-Z0-9][\w.-]*)(?:\[[^\]]+\])?\s*==\s*([\w.+!-]+)\s*(?:;.*)?", re.ASCII)
_NPM = re.compile(r"((?:@[\w.-]+/)?[\w.-]+)@([\w.+-]+)", re.ASCII)


@dataclass(frozen=True, slots=True)
class Component:
    package: str
    version: str
    ecosystem: str
    source: str


@dataclass(frozen=True, slots=True)
class Advisory:
    vuln_id: str
    severity: str = "UNKNOWN"
    summary: str = ""
    fixed_versions: tuple[str, ...] = ()


def _pins(directory: Path) -> Iterator[Component]:
    for file in ("requirements.txt", "pyproject.toml"):
        try:
            text = (directory / file).read_text(encoding="utf-8-sig")
            specs = (text.splitlines() if file == "requirements.txt" else
                     tomllib.loads(text).get("project", {}).get("dependencies", []))
        except (OSError, ValueError):
            continue
        if isinstance(specs, list):
            for spec in specs:
                if isinstance(spec, str) and (pin := _PIN.fullmatch(spec)):
                    yield Component(pin[1], pin[2], "PyPI", f"plugin:{directory.name}")


def discover(root: Path, *, skip_venv: bool = False, skip_plugins: bool = False,
             skip_mcp: bool = False) -> Iterator[Component]:
    if not skip_venv:
        for dist in metadata.distributions():
            if name := dist.metadata.get("Name"):
                yield Component(name, dist.version, "PyPI", "venv")
    plugins = root / "plugins"
    if not skip_plugins and plugins.is_dir():
        for folder in sorted(plugins.iterdir()):
            if folder.is_dir() and not folder.name.startswith("."):
                yield from _pins(folder)
    if skip_mcp:
        return
    servers = ConfigStore(root).document().data.get("mcp_servers")
    if not isinstance(servers, dict):
        return
    for name, row in servers.items():
        if not isinstance(row, dict) or not isinstance(args := row.get("args"), list):
            continue
        command = str(row.get("command", "")).lower().replace("\\", "/").split("/")[-1]
        ref = next((arg for arg in args if isinstance(arg, str) and not arg.startswith("-")), "")
        if command == "npx" and (match := _NPM.fullmatch(ref)):
            yield Component(match[1], match[2], "npm", f"mcp:{name}")
        if command == "uvx" and (match := _PIN.fullmatch(ref)):
            yield Component(match[1], match[2], "PyPI", f"mcp:{name}")


def _details(client: httpx.Client, key: str) -> Advisory:
    try:
        reply = client.get("vulns/" + key).raise_for_status().json()
        packages = reply.get("affected") or []
        descriptions = [reply.get("database_specific"), *(p.get("ecosystem_specific") for p in packages)]
        tiers = (str(row.get("severity", "")).strip().upper() for row in descriptions if isinstance(row, dict))
        severity = next((tier for tier in tiers if tier in _TIERS), "UNKNOWN")
        fixes = (str(e["fixed"]) for p in packages for r in p.get("ranges", [])
                 for e in r.get("events", []) if "fixed" in e)
        return Advisory(key, severity, str(reply.get("summary") or ""), tuple(dict.fromkeys(fixes)))
    except (httpx.HTTPError, TypeError, AttributeError, ValueError):
        return Advisory(key)


@dataclass(frozen=True, slots=True)
class Report:
    count: int
    findings: tuple[tuple[Component, Advisory], ...]

    def fails(self, threshold: str) -> bool:
        return any(_TIERS[v.severity] >= _TIERS[threshold.upper()] for _, v in self.findings)

    def render(self, *, structured: bool = False) -> str:
        if structured:
            return json.dumps({"total_components_scanned": self.count, "finding_count": len(self.findings),
                               "findings": [{**asdict(c), **asdict(v)} for c, v in self.findings]},
                              indent=2 if self.count else None)
        if not self.count:
            return "No components discovered (everything skipped, or empty environment)."
        if not self.findings:
            return f"No known vulnerabilities found across {self.count} component(s)."
        lines = [f"Found {len(self.findings)} known vulnerability finding(s) across {self.count} component(s):", ""]
        last = None
        for c, v in self.findings:
            if c.source != last:
                lines.append(f"[{c.source}]")
                last = c.source
            lines.append(f"  {v.severity:8}  {c.package}=={c.version}  {v.vuln_id}")
            if v.summary:
                lines.append("           " + (v.summary if len(v.summary) <= 100 else v.summary[:97] + "..."))
            if v.fixed_versions:
                lines.append("           fixed in: " + ", ".join(v.fixed_versions[:3]))
        return "\n".join(lines)


def audit(components: list[Component], environ: Mapping[str, str]) -> Report:
    if not components:
        return Report(0, ())
    hits: dict[Component, list[str]] = {}
    with httpx.Client(base_url="https://api.osv.dev/v1/", timeout=20, verify=tls.context(environ)) as client:
        for offset in range(0, len(components), 1000):
            batch = components[offset:offset + 1000]
            queries = [{"package": {"name": c.package, "ecosystem": c.ecosystem}, "version": c.version}
                       for c in batch]
            try:
                reply: Any = client.post("querybatch", json={"queries": queries}).raise_for_status().json()
                for component, row in zip(batch, reply["results"], strict=True):
                    for vuln in row.get("vulns") or []:
                        key = vuln["id"]
                        if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
                            raise ValueError
                        hits.setdefault(component, []).append(key)
            except (httpx.HTTPError, AttributeError, TypeError, KeyError, ValueError):
                raise ValueError("OSV batch query failed. Check the connection and retry.") from None
        keys = dict.fromkeys(key for values in hits.values() for key in values)
        with ThreadPoolExecutor(max_workers=8) as pool:
            details = {entry.vuln_id: entry for entry in pool.map(lambda key: _details(client, key), keys)}
    rows = [(component, details[key]) for component, values in hits.items() for key in values]
    rows.sort(key=lambda pair: (-_TIERS[pair[1].severity], pair[0].source, pair[0].package.lower(), pair[1].vuln_id))
    return Report(len(components), tuple(rows))
