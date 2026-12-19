"""Driver readiness and health checks shared by computer-use commands and provider setup."""

import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from hermes.core.json import JsonObject, NotJson, as_array, as_object, as_str, as_strings, parse_object
from hermes.core.units import seconds
from hermes.tools.desktop.computer_use.cua import child_environment
from hermes.tools.desktop.computer_use.driver_client import McpClient
from hermes.tools.exec.spawn import Finished, run

_REQUIRED = {
    "mcp": {"--socket", "--grant"},
    "serve": {"--socket", "--permission-mode", "--capability-manifest", "--approve-capability-manifest", "--embedded"},
    "stop": {"--socket"},
}
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?")
PERMISSIONS = ("accessibility", "screen_recording", "screen_recording_capturable")


def incompatibility(manifest: JsonObject) -> str:
    """Validate the interface Hermes consumes. An executable on PATH alone does not establish readiness."""
    match = _VERSION.fullmatch(str(manifest.get("binary_version") or "").strip())
    if not match:
        return "driver manifest does not report a semantic version"
    if tuple(map(int, match.groups())) < (0, 20, 0):
        return "Hermes computer use requires cua-driver 0.20.0 or newer"
    invocation = as_object(manifest.get("mcp_invocation")) or {}
    if not as_strings(invocation.get("args")):
        return "driver manifest does not provide an MCP launch command"
    supported: dict[str, set[str]] = {}
    for command in as_array(manifest.get("subcommands")) or []:
        if isinstance(command, dict) and (name := as_str(command.get("name"))):
            args = as_array(command.get("args")) or []
            supported[name] = {str(arg["name"]) for arg in args if isinstance(arg, dict) and "name" in arg}
    missing = [f"{name} {arg}" for name, options in _REQUIRED.items()
               for arg in sorted(options - supported.get(name, set()))]
    return "driver manifest is missing: " + ", ".join(missing) if missing else ""


def _report(result: JsonObject) -> JsonObject | None:
    if result.get("isError") is True:
        return None
    candidates = [as_object(result.get("structuredContent"))]
    for item in as_array(result.get("content")) or []:
        if isinstance(item, dict) and item.get("type") == "text" and (text := as_str(item.get("text"))):
            try:
                candidates.append(parse_object(text))
            except NotJson:
                continue
    return next((r for r in candidates if r is not None and "schema_version" in r
                 and isinstance(r.get("overall"), str) and isinstance(r.get("checks"), list)), None)


def _token(version: str) -> str:
    found = re.search(r"\d+\.\d+(?:\.\d+)?(?:[-+][\w.]+)?", version)
    return found[0] if found else version.strip().lower()


def _check_display(report: JsonObject) -> None:
    for check in as_array(report.get("checks")) or []:
        if not isinstance(check, dict) or check.get("name") != "screen_capture_capability":
            continue
        if (as_object(check.get("data")) or {}).get("display_count") == 0 and check.get("status") == "pass":
            check.update(status="fail", message="No displays are available for screen capture.",
                         hint="Wake or connect a display, then repeat the check.")
            if report.get("overall") == "ok":
                report["overall"] = "degraded"


@dataclass(frozen=True, slots=True)
class Driver:
    binary: str
    environ: Mapping[str, str]
    cwd: str

    @classmethod
    def at(cls, path: str, environ: Mapping[str, str], cwd: str, config: Mapping[str, object]) -> Driver:
        section = as_object(config.get("computer_use")) or {}
        return cls(path, child_environment(environ, section), cwd)

    def run(self, *args: str, timeout: float = 12) -> Finished:
        return run([self.binary, *args], cwd=self.cwd, env=self.environ, timeout=timeout, merge=False)

    def manifest(self) -> JsonObject:
        result = self.run("manifest", timeout=15 if sys.platform == "win32" else 5)
        if result.timed_out:
            raise TimeoutError("driver manifest check timed out")
        if result.returncode != 0:
            raise ValueError("driver manifest command failed")
        try:
            return parse_object(result.output)
        except NotJson as error:
            raise ValueError("driver manifest is missing or invalid") from error

    def version(self) -> str:
        result = self.run("--version", timeout=5)
        text = (result.output or result.stderr).decode("utf-8", "replace").strip()
        return text.splitlines()[0][:160] if text else ""

    def checks(self) -> JsonObject:
        result = self.run("doctor", "--json")
        if result.timed_out:
            raise TimeoutError("cua-driver doctor timed out")
        reply = parse_object(result.output)
        probes = as_array(reply.get("probes"))
        if probes is None or not isinstance(reply.get("ok"), bool):
            raise ValueError("Invalid cua-driver doctor response")
        return {"ready": reply["ok"], "checks": [{k: str(p.get(k, "")) for k in ("label", "status", "message")}
                                                 for p in probes if isinstance(p, dict)]}

    def permissions(self) -> JsonObject:
        result = self.run("permissions", "status", "--json", timeout=10)
        if result.timed_out:
            raise TimeoutError("cua-driver permissions status timed out")
        reply = parse_object(result.output)
        allowed = reply.get("accessibility") is True and reply.get("screen_recording") is True
        return {**{k: reply[k] for k in PERMISSIONS if isinstance(reply.get(k), bool)},
                "source": as_object(reply.get("source")), "ready": allowed}

    def health(self, include: Sequence[str], skip: Sequence[str]) -> JsonObject:
        """Prefer the typed MCP health report, falling back to the driver's local probes on older releases."""
        arguments = {k: list(v) for k, v in (("include", include), ("skip", skip)) if v}
        client = McpClient([self.binary, "mcp"], self.environ, self.cwd)
        try:
            client.start(timeout=12)
            listed = "health_report" in client.tools
            result = client.call("health_report", arguments, timeout=seconds(12)) if listed else {}
            report = _report(result)
        finally:
            client.close()
        version = self.version()
        if report is None:
            probes = self.checks()
            fallback: JsonObject = {"schema_version": "1", "platform": sys.platform, "fallback": True,
                      "fallback_reason": "health_report unavailable", "driver_version": version,
                      "overall": "ok" if probes.get("ready") else "degraded", "checks": probes["checks"]}
            report = fallback
        _check_display(report)
        reported = as_str(report.get("driver_version")) or ""
        mismatch = bool(version and reported and _token(version) != _token(reported))
        report["hermes_identity"] = {"resolved_binary": self.binary, "cli_version": version or None,
                                    "health_report_driver_version": reported or None, "version_mismatch": mismatch}
        return report


def permission_status(driver: Driver | None) -> JsonObject:
    supported = sys.platform in {"linux", "darwin", "win32"}
    out: JsonObject = {"platform": sys.platform, "platform_supported": supported, "installed": driver is not None,
                       "version": None, "ready": None, "can_grant": sys.platform == "darwin", "checks": [],
                       "source": None, "error": None, **dict.fromkeys(PERMISSIONS)}
    if driver is not None:
        try:
            out["version"] = driver.version() or None
            out.update(driver.checks())
        except (ValueError, OSError):
            out["error"] = "cua-driver doctor did not return a usable report."
        if sys.platform == "darwin":
            out["ready"] = None
            try:
                out.update(driver.permissions())
            except (ValueError, OSError):
                out["error"] = "cua-driver permissions status failed."
    return out
