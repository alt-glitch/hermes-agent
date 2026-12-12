"""CLI presentation and shell alias policy for portable profile archives."""

import tarfile
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.commands.profile.names import Refused, write_wrapper
from hermes.core.profiles import archive, names

if TYPE_CHECKING:
    from hermes.cli.context import Context


def export_profile(ctx: Context) -> int:
    raw = ctx.args.profile_name
    try:
        profile = names.parse(raw)
        output = ctx.args.output or str(archive.managed_output(ctx.home.root, profile, ctx.environ))
        destination = str(Path(output)).removesuffix(".tar.gz").removesuffix(".tgz") + ".tar.gz"
        written = archive.export_profile(ctx.home.store, profile, destination)
    except (ValueError, OSError) as error:
        return Refused(f"Error: {error}").report()
    print(f"✓ Exported '{raw}' to {written}")
    return 0


def import_profile(ctx: Context) -> int:
    try:
        home = archive.import_profile(ctx.home, Path(ctx.args.archive), ctx.environ, name=ctx.args.import_name)
    except (ValueError, OSError, EOFError, tarfile.TarError) as error:
        return Refused(f"Error: {error}").report()
    profile = home.profile
    print(f"✓ Imported profile '{profile}' at {home.path}")
    if names.alias_collision(profile.name, ctx.home, ctx.environ) is None:
        wrapper = write_wrapper(profile.name, profile.name, ctx.environ)
        if wrapper is not None:
            print(f"  Wrapper created: {wrapper}")
    print()
    return 0
