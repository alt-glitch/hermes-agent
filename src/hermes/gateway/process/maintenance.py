"""The hourly profile sweep. The service rechecks the activity clock and curator pause under lock."""

import asyncio
import logging
import os
import sys
from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.core.home import Home

log = logging.getLogger(__name__)


async def serve(home: Home, environ: Mapping[str, str]) -> None:
    await asyncio.sleep(60)
    while True:
        try:
            if (home.path / "pastes/pending.json").exists() or (home.path / "skills/.usage.json").exists():
                command = [sys.executable, "-I", "-m", "hermes.services.maintenance", "tick"]
                process = await asyncio.create_subprocess_exec(
                    *command,
                    env={**os.environ, **environ, "HERMES_HOME": str(home.path)},
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL)
                if await process.wait():
                    log.warning("The maintenance sweep failed for profile %s", home.profile.name)
        except OSError:
            log.exception("Could not start profile maintenance")
        await asyncio.sleep(3600)
