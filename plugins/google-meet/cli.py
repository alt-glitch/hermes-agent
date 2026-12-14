"""`hermes meet <subcommand>` (`main`'s cli.py).

  setup / install — preflight and install prerequisites
  auth            — open a browser to sign into Google, save storage state
  join <url>      — join a Meet URL (locally or on a remote node)
  status / transcript / say / stop — drive the active bot
  node            — remote node host management (see node/cli.py)
"""

import argparse
import contextlib
import importlib.util
import json
import platform
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hermes_plugin import CliContext, PluginError

from .jsonfile import atomic_json_write
from .meet_bot import _is_safe_meet_url
from .meetings import Meetings, auth_state_path
from .node.cli import node_command
from .node.cli import register_cli as _register_node_cli
from .tools import resolve_node


def _describe_saved_auth(auth_path: Path) -> str:
    """Whether a Google sign-in is saved, without claiming it still works or showing any of it."""
    if not auth_path.is_file():
        return "not saved — run: hermes meet auth"
    try:
        data = json.loads(auth_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return f"saved file unreadable or invalid JSON ({auth_path}) — re-run: hermes meet auth"
    cookies = data.get("cookies") if isinstance(data, dict) else None
    if not isinstance(cookies, list) or not cookies:
        return f"saved file missing cookies ({auth_path}) — re-run: hermes meet auth"
    return (f"saved ({auth_path}; file present, live session validity not verified — "
            "re-run `hermes meet auth` if Meet asks to verify your account)")


# `hermes meet <sub>` in help order.
_SUBCOMMAND_HELP = (
    ("setup", "Preflight: playwright, chromium, auth"),
    ("install", "Install prerequisites (Python dependencies, Chromium, platform audio tools)"),
    ("auth", "Sign in to Google and save session state"),
    ("join", "Join a Meet URL"),
    ("status", "Print current Meet bot state"),
    ("transcript", "Print the scraped transcript"),
    ("say", "Speak text in an active realtime meeting"),
    ("stop", "Leave the current meeting"),
    ("node", "Manage remote meet node hosts (run/list/approve/remove/status/ping)"))


def arguments(parser: argparse.ArgumentParser) -> None:
    subs = parser.add_subparsers(dest="meet_command")
    p = {name: subs.add_parser(name, help=help_) for name, help_ in _SUBCOMMAND_HELP}
    p["install"].add_argument("--realtime", action="store_true",
                              help="Also install realtime audio tools (pulseaudio-utils on Linux, BlackHole+ffmpeg on "
                                   "macOS). Installs system packages (apt-get as root, or brew) after a prompt.")
    p["install"].add_argument("--yes", "-y", action="store_true",
                              help="Answer yes to all prompts (use with care: system packages get installed without "
                                   "asking).")
    p["join"].add_argument("url", help="https://meet.google.com/...")
    p["join"].add_argument("--guest-name", default="Hermes Agent")
    p["join"].add_argument("--duration", default=None, help="e.g. 30m, 2h, 90s")
    p["join"].add_argument("--headed", action="store_true", help="show browser")
    p["join"].add_argument("--mode", choices=("transcribe", "realtime"), default="transcribe",
                           help="transcribe (default, listen-only) or realtime (speak via OpenAI Realtime)")
    p["join"].add_argument("--node", default=None, help="remote node name, or 'auto' to use the sole registered node")
    p["transcript"].add_argument("--last", type=int, default=None)
    p["say"].add_argument("text", help="what to say")
    p["say"].add_argument("--node", default=None)
    _register_node_cli(p["node"])


def run(args: argparse.Namespace, ctx: CliContext) -> int:
    meetings = Meetings(ctx.plugin)
    commands: dict[str, Callable[[], int]] = {
        "setup": lambda: _setup(ctx),
        "install": lambda: _install(ctx, realtime=bool(args.realtime), assume_yes=bool(args.yes)),
        "auth": lambda: _auth(ctx),
        "join": lambda: _join(ctx, url=args.url, guest_name=args.guest_name, duration=args.duration,
                              headed=args.headed, mode=args.mode, node=args.node),
        "status": lambda: _print_result(meetings.status()),
        "transcript": lambda: _transcript(meetings, last=args.last),
        "say": lambda: _say(ctx, text=args.text, node=args.node),
        "stop": lambda: _print_result(meetings.stop(reason="hermes meet stop")),
        "node": lambda: node_command(args, meetings)}
    sub = args.meet_command
    if not sub:
        print("usage: hermes meet {setup,auth,join,status,transcript,say,stop,node}")
        return 2
    return commands[sub]()


def _chromium(ctx: CliContext) -> str | None:
    with contextlib.suppress(PluginError):
        found = ctx.plugin.program("chromium")
        return str(found) if found else None
    return None


def _setup(ctx: CliContext) -> int:
    print("google_meet preflight\n---------------------")
    system = platform.system()
    system_ok = system in {"Linux", "Darwin"}
    print(f"  platform       : {system}  [{'ok' if system_ok else 'unsupported'}]")
    pw_ok = importlib.util.find_spec("playwright") is not None
    print("  playwright     : " + ("installed" if pw_ok else "NOT installed — run: hermes meet install"))
    chromium_ok, chromium_msg = False, "unknown"
    if pw_ok:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as pw:
                exe = ctx.plugin.program("chromium") or pw.chromium.executable_path
            chromium_ok = bool(exe and Path(exe).exists())
            chromium_msg = f"ok ({exe})" if chromium_ok else "not installed — run: hermes meet install"
        except Exception as failed:
            chromium_msg = f"probe failed: {failed}"
    print(f"  chromium       : {chromium_msg}")
    print("  google auth    : " + _describe_saved_auth(auth_state_path(ctx.plugin)))
    print()
    all_ok = system_ok and pw_ok and chromium_ok
    print("ready. Join a meeting:  hermes meet join https://meet.google.com/abc-defg-hij" if all_ok
          else "not ready yet — fix the items above.")
    return 0 if all_ok else 1


def _install(ctx: CliContext, *, realtime: bool, assume_yes: bool) -> int:
    """Hermes' Chromium; `--realtime` adds the platform's audio tools, after a prompt unless `--yes`."""
    system = platform.system()
    if system not in {"Linux", "Darwin"}:
        print(f"google_meet install: {system} is not supported (linux/macos only)")
        return 1

    def install_packages(prompt: str, cmd: list[str], fail_msg: str) -> None:
        try:
            ok = assume_yes or input(f"{prompt} [y/N] ").strip().lower() in {"y", "yes"}
        except EOFError:
            ok = False
        if not ok:
            print("  skipped (you can run it manually later)")
            return
        print(f"  $ {' '.join(cmd)}")
        # sudo/brew may ask on the terminal; the person agreed just above.
        if subprocess.run(cmd, check=False, stdin=None).returncode != 0:
            print(fail_msg)

    print("google_meet install\n-------------------")
    print("\n[1/3] Python dependencies (installed with the plugin)")
    missing = [name for name in ("playwright", "websockets") if importlib.util.find_spec(name) is None]
    if missing:
        print(f"  missing: {', '.join(missing)} — run: hermes plugins enable google-meet, then restart Hermes")
        return 1
    print("  ok")
    print("\n[2/3] PM-managed Chromium")
    if ctx.install_program is None:
        print("  Chromium install failed: this Hermes cannot install programs from a plugin command")
        return 1
    try:
        ctx.install_program("chromium")
    except PluginError as failed:
        print(f"  Chromium install failed: {failed}")
        return 1
    if not realtime:
        print("\n[3/3] skipped (pass --realtime to install audio tooling too)")
    else:
        print("\n[3/3] realtime audio deps")
        if system == "Linux":
            if shutil.which("paplay") and shutil.which("pactl"):
                print("  pulseaudio-utils already installed.")
            else:
                install_packages("  install pulseaudio-utils with apt-get, as root?",
                                 ["sudo", "apt-get", "install", "-y", "pulseaudio-utils"],
                                 "  apt install failed — install pulseaudio-utils manually")
        else:
            try:
                have_blackhole = "BlackHole" in subprocess.check_output(
                    ["system_profiler", "SPAudioDataType"], text=True, encoding="utf-8", errors="replace",
                    stdin=subprocess.DEVNULL)
            except Exception:
                have_blackhole = False
            needs = [pkg for pkg, have in (("blackhole-2ch", have_blackhole), ("ffmpeg", shutil.which("ffmpeg")))
                     if not have]
            if not needs:
                print("  BlackHole and ffmpeg already installed.")
            elif not shutil.which("brew"):
                print("  missing: " + ", ".join(needs) + "\n"
                      "  install Homebrew first (https://brew.sh) or install the packages manually.")
            else:
                install_packages(f"  install via brew: {' '.join(needs)}?", ["brew", "install", *needs],
                                 "  brew install failed — install them manually")
            print("\n  NOTE: macOS does not auto-route audio. Open\n    System Settings → Sound → "
                  "Input\n  and select 'BlackHole 2ch' before starting a realtime meeting.\n  "
                  "hermes will not switch your default input for you.")
    print("\ndone. verify with: hermes meet setup")
    return 0


def _auth(ctx: CliContext) -> int:
    """A headed Chromium at Google's sign-in; the storage state saved owner-only when the person presses Enter."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("playwright is not installed. Run: hermes meet install")
        return 1
    path = auth_state_path(ctx.plugin)
    path.parent.mkdir(parents=True, exist_ok=True)
    print("opening Chromium — sign in to Google, then return here and press Enter.\n"
          f"saving storage state to: {path}")
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chromium", executable_path=_chromium(ctx), headless=False)
            context = browser.new_context()
            context.new_page().goto("https://accounts.google.com/", wait_until="domcontentloaded")
            with contextlib.suppress(EOFError):
                input("press Enter after you've signed in ... ")
            # Session cookies are a whole Google sign-in: never written at the umask (`main`'s 1c36c6fa27).
            atomic_json_write(path, context.storage_state(), mode=0o600)
            browser.close()
    except Exception as failed:
        print(f"auth failed: {failed}")
        return 1
    print("saved. you can now run: hermes meet join <url>")
    return 0


def _print_result(result: dict[str, Any]) -> int:
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


def _remote(ctx: CliContext, node: str, op: str, call: Callable[[Any], dict[str, Any]]) -> int:
    try:
        client, name = resolve_node(ctx.plugin, node)
    except ImportError as failed:
        print(f"node module unavailable: {failed}")
        return 1
    if client is None:
        print(f"no registered node matches {node!r}")
        return 1
    try:
        result = call(client)
    except Exception as failed:
        print(f"remote {op} failed: {failed}")
        return 1
    return _print_result({"node": name, **result})


def _join(ctx: CliContext, url: str, *, guest_name: str, duration: str | None, headed: bool,
          mode: str = "transcribe", node: str | None = None) -> int:
    if not _is_safe_meet_url(url):
        print(f"refusing: not a meet.google.com URL: {url}")
        return 2
    if node:
        return _remote(ctx, node, "start_bot", lambda c: c.start_bot(
            url=url, guest_name=guest_name, duration=duration, headed=headed, mode=mode))
    auth = auth_state_path(ctx.plugin)
    return _print_result(Meetings(ctx.plugin).start(url=url, headed=headed, guest_name=guest_name, duration=duration,
                                                    auth_state=str(auth) if auth.is_file() else None, mode=mode))


def _say(ctx: CliContext, text: str, node: str | None = None) -> int:
    if not (text or "").strip():
        print("refusing: empty text")
        return 2
    if node:
        return _remote(ctx, node, "say", lambda c: c.say(text))
    return _print_result(Meetings(ctx.plugin).enqueue_say(text))


def _transcript(meetings: Meetings, last: int | None) -> int:
    result = meetings.transcript(last=last)
    if not result.get("ok"):
        return _print_result(result)
    for line in result.get("lines", []):
        print(line)
    return 0
