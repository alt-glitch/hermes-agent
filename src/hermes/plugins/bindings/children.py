"""Programs a plugin starts of its own: a Python child that imports the plugin's packages, and a program Hermes
provisions, installed from a command the person ran. Loaded only when a plugin asks (it imports the tools layer's
child environment and the package manager).
"""

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from hermes_plugin import ChildPython, Manifest, PluginError

import pm
from hermes.core.home import Home
from hermes.plugins import requirements
from hermes.tools.exec import child_environ


def python_child(manifest: Manifest, home: Home, environ: Mapping[str, str]) -> ChildPython:
    """Hermes' interpreter (-P: never the launch directory's modules) with the environment every child of Hermes
    gets (`child_environ`: credentials only by name), the profile's HERMES_HOME, and the plugin's side environment
    on PYTHONPATH (`main` ran its plugins' helpers with its own interpreter and PYTHONPATH the same way)."""
    child = child_environ(environ)
    child["HERMES_HOME"] = str(home.path)
    paths = [*requirements.import_path(manifest, home, environ),
             *(p for p in child.get("PYTHONPATH", "").split(os.pathsep) if p)]
    if paths:
        child["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(paths))
    return ChildPython((sys.executable, "-P"), child)


def install_program(home: Home, environ: Mapping[str, str], name: str) -> Path:
    """pm's tool *name* for this install, installed now when missing (the person ran a setup command)."""
    layout = pm.Layout.resolve({**environ, "HERMES_HOME": str(home.path)})
    try:
        tool = pm.ensure_tool(layout, name)
    except (pm.InstallError, KeyError) as failed:
        raise PluginError(f"could not install {name}: {failed}") from None
    if not tool.binary:
        raise PluginError(f"{name} was installed but has no program to run")
    return Path(tool.binary)
