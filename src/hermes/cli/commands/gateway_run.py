"""`hermes gateway run`: the gateway, with the command line's collaborators passed in.

The gateway serves every live profile of the root in one process; each served profile's `config.yaml` is
brought to this build's schema before the gateway reads it (`hermes.services.config_upgrade.on_start`, quiet:
its lines go to the log), as the command line already did for the launch profile. The gateway package may not
import `hermes.services`, so the upgrade is handed to it here. So are enabled plugins' Python packages this
build has not prepared (`hermes.plugins.installation.prepared`): each profile's, before it serves.
"""

from collections.abc import Mapping

from hermes.core.home import Home
from hermes.gateway import commands
from hermes.plugins import prepare_at_start
from hermes.services.config_upgrade import on_start


def _upgrade(home: Home, environ: Mapping[str, str]) -> None:
    on_start(home, environ, quiet=True)
    prepare_at_start(home, environ, quiet=True)


def run(ctx: commands.Invocation) -> int:
    prepare_at_start(ctx.home, ctx.environ)   # the launch profile's, before it serves (lines on stderr)
    return commands.run(ctx, upgrade=_upgrade)
