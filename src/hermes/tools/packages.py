"""The package provisioner the tools of one profile use: the install's declared extras (`pm.Extras`),
which say whether an optional package imports here and install it on first use when the profile
allows lazy installs (`security.allow_lazy_installs`), as `main`'s tools do through `pm.ensure_import`."""

from collections.abc import Mapping
from pathlib import Path

from hermes.tools.registry.types import NoProvisioner, Provisioner
from pm import Extras


def for_home(home: Path, environ: Mapping[str, str]) -> Provisioner:
    """This install's extras for *home*; `NoProvisioner` only for a copy of Hermes that has no project
    file to read its extras from."""
    return Extras.for_home(home, environ) or NoProvisioner()
