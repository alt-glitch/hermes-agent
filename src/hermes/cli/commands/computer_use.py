"""Check the selected computer-use driver without starting a desktop session."""

import json
import sys
from typing import TYPE_CHECKING

from hermes.cli.commands.config.read import load
from hermes.core.config.layers import get
from hermes.core.json import JsonObject, as_array, as_object
from hermes.core.redact import Redactor
from hermes.core.text import sanitize_display_text
from hermes.services.setup.tool_install import prepare
from hermes.tools import runtime
from hermes.tools.desktop.computer_use.diagnostics import Driver, incompatibility, permission_status
from pm import InstallError

if TYPE_CHECKING:
    from hermes.cli.commands.config.read import Profile
    from hermes.cli.context import Context


def _clean(value: object) -> str:
    return sanitize_display_text(str(Redactor().redact(str(value))))


def _selected(profile: Profile) -> Driver | None:
    backend = str(get(profile.config, "computer_use", "backend") or "cua")
    if backend != "cua":
        raise ValueError(f"Computer Use backend {backend!r} does not use cua-driver.")
    path = runtime.cua_driver(profile.home.path, profile.env)
    return Driver.at(path, profile.env, str(profile.home.path), profile.config) if path else None


def install(ctx: Context) -> int:
    """Install and upgrade both converge on the managed pin, respecting an explicit override."""
    if ctx.ignores_user_config:
        print("Computer Use installation needs access to the profile configuration.", file=sys.stderr)
        return 1
    profile = load(ctx)
    try:
        result = prepare("cua_driver", ctx.home.path, profile.env, profile.config)
    except (ValueError, OSError, InstallError, runtime.Missing) as error:
        print(f"cua-driver preparation failed: {_clean(error)}", file=sys.stderr)
        return 1
    if not result:
        return 1
    print(_clean(result))
    if sys.platform == "darwin":
        print("  Check Accessibility and Screen Recording with: hermes computer-use permissions status")
    return 0


def status(ctx: Context) -> int:
    try:
        profile = load(ctx)
        driver = _selected(profile)
        if not driver:
            print("cua-driver: not installed\n  Run: hermes computer-use install")
            return 1
        external = bool(profile.env.get("HERMES_CUA_DRIVER_CMD"))
        origin = " [custom binary from HERMES_CUA_DRIVER_CMD]" if external else ""
        manifest = driver.manifest()
        version = _clean(manifest.get("binary_version") or "")[:120]
        print(f"cua-driver: installed at {_clean(driver.binary)}{origin}" + (f" ({version})" if version else ""))
        if reason := incompatibility(manifest):
            print(f"  ⚠ Repair required: {_clean(reason)}")
            print("    Update the binary selected by HERMES_CUA_DRIVER_CMD, or unset the override."
                  if external else "    Run: hermes computer-use install")
            return 1
    except (OSError, ValueError, runtime.Missing) as error:
        print(f"cua-driver: {_clean(error)}", file=sys.stderr)
        return 1
    print("  ✓ Runtime contract ready.")
    return 0


def _checks(report: JsonObject) -> None:
    for check in as_array(report.get("checks")) or []:
        if not isinstance(check, dict):
            continue
        name = _clean(check.get("name") or check.get("label") or "check")
        print(f"  {_clean(check.get('status'))}  {name}: {_clean(check.get('message') or '')}")
        if hint := check.get("hint"):
            print(f"    {_clean(hint)}")


def doctor(ctx: Context) -> int:
    try:
        driver = _selected(load(ctx))
        if not driver:
            print("cua-driver: not installed. Run: hermes computer-use install")
            return 2
        report = driver.health(ctx.args.include or [], ctx.args.skip or [])
    except (OSError, RuntimeError, ValueError) as error:
        print(f"cua-driver health_report failed: {_clean(error)}", file=sys.stderr)
        return 2
    if ctx.args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"cua-driver: {_clean(report.get('overall'))} ({_clean(driver.binary)})")
        if report.get("fallback"):
            print("  Driver health_report unavailable. Showing local doctor probes.")
        if (as_object(report.get("hermes_identity")) or {}).get("version_mismatch"):
            print("  ⚠ The driver and the health report have different versions.")
        _checks(report)
    return 0 if report.get("overall") == "ok" else 1


def permissions(ctx: Context) -> int:
    try:
        report = permission_status(_selected(load(ctx)))
    except (OSError, RuntimeError, ValueError) as error:
        report = permission_status(None)
        report.update(error=_clean(error), can_grant=False)
    if ctx.args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    elif report.get("error"):
        print(_clean(report["error"]))
    elif not report["installed"]:
        print("cua-driver: not installed. Run: hermes computer-use install")
    else:
        print(f"cua-driver: {_clean(report['version'] or 'installed')} ({sys.platform})")
        if report["can_grant"]:
            for key in ("accessibility", "screen_recording"):
                print(f"  {key.replace('_', ' ').title()}: {report[key]}")
            if not report["ready"]:
                print("  Grant: hermes computer-use permissions grant")
        else:
            print(f"  Driver health: {'ready' if report['ready'] else 'unavailable'}")
        _checks(report)
    return 0 if report["ready"] else 1


def grant(ctx: Context) -> int:
    if sys.platform != "darwin":
        print("Computer Use permissions are a macOS concept; nothing to grant here.")
        return 64
    try:
        driver = _selected(load(ctx))
        if not driver:
            print("cua-driver: not installed. Run: hermes computer-use install")
            return 2
        print("Requesting Accessibility and Screen Recording for CuaDriver (com.trycua.driver).", flush=True)
        result = driver.run("permissions", "grant", timeout=180)
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError, runtime.Missing) as error:
        print(f"cua-driver permissions grant failed: {_clean(error)}", file=sys.stderr)
        return 2
    for output in (result.output, result.stderr):
        if output:
            print(_clean(output.decode("utf-8", "replace")))
    return result.returncode
