"""Rebuild gateway slots as the service user, then exec the original container command."""

import os
import site
import subprocess
import sys
from pathlib import Path


def restore(command: list[str]) -> None:
    from hermes.cli.argv import scan
    from hermes.core.home import env_home, resolve
    from hermes.gateway.service import s6

    foreground = None
    if Path(command[0]).name == "hermes":
        args = scan(command[1:])
        if args.command_path == ("gateway",) and args.command_index is not None:
            tail = args.rest[args.command_index + 1:]
            if not tail or tail[0] == "run":
                foreground = resolve(os.environ, args.profile).profile
    s6.restore(Path("/run/hermes-service"), env_home(os.environ), os.environ, foreground=foreground)


if __name__ == "__main__":
    for package in Path("/opt/hermes/venv").glob("lib*/**/site-packages"):
        site.addsitedir(str(package))
    os.environ.pop("HERMES_S6_BOOT", None)
    try:
        restore(sys.argv[1:])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"[boot] Could not register profile gateways: {error}", file=sys.stderr)
    os.execvp(sys.argv[1], sys.argv[1:])
