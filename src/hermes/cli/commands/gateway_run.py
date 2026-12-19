"""`hermes gateway run`: the gateway, with the command line's collaborators passed in.

The gateway serves every live profile of the root in one process; each served profile's `config.yaml` is
brought to this build's schema before the gateway reads it (`hermes.services.config_upgrade.on_start`, quiet:
its lines go to the log), as the command line already did for the launch profile. The gateway package may not
import `hermes.services`, so the upgrade is handed to it here. So are enabled plugins' Python packages this
build has not prepared (`hermes.plugins.installation.prepared`): each profile's, before it serves.
"""

from collections.abc import Mapping

import hermes.plugins as plugins
from hermes.core.home import Home
from hermes.gateway import commands
from hermes.services.config_upgrade import on_start


def _upgrade(home: Home, environ: Mapping[str, str]) -> None:
    on_start(home, environ, quiet=True)
    plugins.enable_defaults_at_start(home, environ)
    if plugins.has_any(home):
        plugins.prepare_at_start(home, environ, server=True)


def run(ctx: commands.Invocation) -> int:
    plugins.enable_defaults_at_start(ctx.home, ctx.environ)   # the launch profile's, before it serves
    if plugins.has_any(ctx.home):
        plugins.prepare_at_start(ctx.home, ctx.environ, server=True)
    return commands.run(ctx, upgrade=_upgrade)
