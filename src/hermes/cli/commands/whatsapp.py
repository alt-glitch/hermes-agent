"""Pair the selected profile using the same bridge, session and version as the gateway."""

import json
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.commands.config import effective
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.fs import FileLock, LockTimeout
from hermes.gateway.adapter import Fatal
from hermes.gateway.config import platform_settings
from hermes.gateway.platforms.whatsapp.bridge import Layout, prepare, running
from hermes.gateway.platforms.whatsapp.settings import setup

if TYPE_CHECKING:
    from collections.abc import Callable

    from hermes.cli.context import Context
    from hermes.cli.table.whatsapp import WhatsApp
    from hermes.core.config.env import EnvFile


def _paired(directory: Path) -> bool:
    try:
        creds = json.loads((directory / "creds.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    me = creds.get("me") if isinstance(creds, dict) else None
    return isinstance(me, dict) and isinstance(me.get("id"), str) and bool(me["id"].strip())


def _yes(prompt: str) -> bool:
    return input(prompt + " [y/N] ").strip().lower() in ("y", "yes")


def _pair(layout: Layout, browser: str | None, save: Callable[[], None]) -> None:
    directory = layout.session
    if directory.is_symlink():
        raise Fatal("Use the real WhatsApp session directory before pairing.")
    if (directory / "creds.json").exists():
        if not _yes("Existing WhatsApp session found. Pair a new device and keep the previous session aside?"):
            if not _paired(directory):
                raise Fatal("Pairing is incomplete. Run hermes whatsapp again and choose to re-pair.")
            save()
            return
    elif directory.exists() and any(directory.iterdir()):
        raise Fatal("The session folder contains other files. Choose a dedicated WhatsApp session_path.")
    if running(layout):
        raise Fatal("Stop the gateway before replacing its WhatsApp session.")
    prepare(layout, pairing=True)
    if layout.node is None:
        raise Fatal("Install Node.js to pair WhatsApp.")
    print("On the phone, open WhatsApp → Linked Devices → Link a Device, then scan the QR code.")
    with tempfile.TemporaryDirectory(prefix=".whatsapp-pair-", dir=directory.parent) as temp:
        candidate = Path(temp) / "session"
        candidate.mkdir(mode=0o700)
        command = [layout.node, str(layout.script), "--pair-only", "--session", str(candidate)]
        if browser:
            command.extend(["--passkey-browser", browser])
        result = subprocess.run(command, cwd=layout.script.parent, env=dict(layout.env), check=False,
                                umask=0o077 if os.name == "posix" else -1)
        if result.returncode or not _paired(candidate):
            raise Fatal("WhatsApp did not finish pairing. Run hermes whatsapp to try again.")
        if running(layout):
            raise Fatal("The gateway started during pairing. Stop it before trying again.")
        # Pair into a private sibling first. A failed scan must leave the previously linked phone intact.
        previous = directory.with_name(directory.name + ".previous-" + secrets.token_hex(5))
        if directory.exists():
            directory.replace(previous)
        try:
            candidate.replace(directory)
            save()
        except BaseException:
            if not candidate.exists() and directory.exists():
                directory.replace(candidate)
            if previous.exists():
                previous.replace(directory)
            raise
        if previous.exists():
            print(f"The previous WhatsApp session is in {previous}.")


def _setup(ctx: Context[WhatsApp]) -> None:
    seen = effective.secrets(ctx)
    config = effective.config(ctx, "hermes whatsapp", seen)
    fields = {"WHATSAPP_ENABLED": "true"}
    mode = seen.get("WHATSAPP_MODE")
    if mode not in ("self-chat", "bot"):
        print("1. Separate bot number\n2. Personal number for self-chat")
        mode = "bot" if input("Choose [1/2] ").strip() == "1" else "self-chat"
        fields["WHATSAPP_MODE"] = mode
    if not seen.get("WHATSAPP_ALLOWED_USERS") or _yes("Update allowed users?"):
        question = "Phone numbers separated by commas, or * for anyone" if mode == "bot" else "Your phone number"
        if allowed := input(question + " > ").strip():
            fields["WHATSAPP_ALLOWED_USERS"] = allowed.replace(" ", "")
    # The normal gateway parser skips an explicitly disabled platform. Resolve the pairing
    # layout even then, respecting the user's config switch when the gateway next starts.
    own = config.user.get("whatsapp")
    user = {**config.user, "whatsapp": {**(own if isinstance(own, dict) else {}), "enabled": True}}
    platform = platform_settings(config.data, user, seen | fields, "whatsapp", ("WHATSAPP_ENABLED",), "WHATSAPP")
    if platform is None:
        raise Fatal("Cannot load WhatsApp settings.")
    binding = setup(platform, ctx.home)
    if mode == "bot" and ("*" in binding.gate.allow or binding.gate.open_dms) and not platform.home_channel:
        print("Anyone can message this bot. Review access and configure a home channel before making it public.")
    store = ConfigStore(ctx.home.path)

    def update(env: EnvFile) -> None:
        current = {**ctx.environ, **env.resolve(ctx.environ)}
        if any(current.get(key) != seen.get(key) for key in fields):
            raise Fatal("WhatsApp settings changed during pairing. Open setup again.")
        for name, value in fields.items():
            env.set(name, value)

    layout = binding.layout
    layout.session.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with FileLock.beside(layout.session, timeout=1.0):
        _pair(layout, ctx.args.passkey_browser, lambda: store.update_env(update))
    print(f"WhatsApp paired in {mode} mode.")
    active = platform_settings(config.data, config.user, seen | fields, "whatsapp", ("WHATSAPP_ENABLED",), "WHATSAPP")
    if active is None:
        print("Enable WhatsApp in config.yaml before starting the gateway.")
    print("Start or restart hermes gateway to connect.")


def main(ctx: Context[WhatsApp]) -> int:
    if not sys.stdin.isatty():
        print("hermes whatsapp requires an interactive terminal.", file=sys.stderr)
        return 1
    try:
        _setup(ctx)
        return 0
    except (EOFError, KeyboardInterrupt):
        print("\nSetup cancelled.")
    except Fatal as error:
        print(str(error), file=sys.stderr)
    except (Unreadable, LockTimeout, ValueError, OSError):
        print("Could not prepare the WhatsApp bridge or save the session.", file=sys.stderr)
    return 1
