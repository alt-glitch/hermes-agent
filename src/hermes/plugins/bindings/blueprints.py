"""Read-only automation declarations from enabled plugin manifests."""

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from hermes.plugins.runtime.discover import has_any
from hermes.plugins.runtime.shared import shared

if TYPE_CHECKING:
    from hermes_plugin import Blueprint

    from hermes.core.home import Home


def automation_blueprints(home: Home, environ: Mapping[str, str]) -> tuple[Blueprint, ...]:
    """Namespace each declaration by its owner. Listing never activates a plugin."""
    if not has_any(home):
        return ()

    return tuple(replace(template, key=f"{entry.id}:{template.key}")
                 for entry in shared(home, environ).enabled if entry.manifest
                 for template in entry.manifest.blueprints)
