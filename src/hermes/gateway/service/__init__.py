"""The gateway as a login service: systemd units, macOS launchd and Windows Scheduled Tasks."""

import sys

DESCRIPTION = "Hermes Agent Gateway - Messaging Platform Integration"


def gateway_argv(*args: str) -> list[str]:
    """The installed interpreter and gateway entry point for service-specific flags."""
    return [sys.executable, "-m", "hermes.gateway", *args]
