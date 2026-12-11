"""The package roots hand out their names lazily (PEP 562), and a submodule loaded first must not shadow one.

The import system sets `hermes.model.<sub>` to the submodule the first time anything imports it; a lazy root whose
exported name equals a submodule's name then hands out the module instead of the function (seen: `resolve` and
`inventory`, every wire test failing with "'module' object is not callable"). Checked in a fresh interpreter because
the shadowing depends on import order.
"""

import subprocess
import sys

PROBE = """
import importlib, pkgutil, types
import hermes.model, hermes.model.credentials
for package in (hermes.model, hermes.model.credentials):
    for info in pkgutil.walk_packages(package.__path__, package.__name__ + "."):
        importlib.import_module(info.name)
bad = []
for package in (hermes.model, hermes.model.credentials):
    # `_WHERE` names the values the root exports lazily; the declared public submodules that follow them
    # in `__all__` (scripts/lint/boundaries.py reads that list) are exported as themselves.
    for name in package._WHERE:
        if isinstance(getattr(package, name), types.ModuleType):
            bad.append(f"{package.__name__}.{name}")
print(" ".join(bad))
"""


def test_every_exported_name_is_the_value_not_a_submodule_after_every_submodule_loaded() -> None:
    result = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == ""


def test_importing_the_root_loads_no_provider_table_or_wire() -> None:
    probe = "import sys, hermes.model; print(sorted(m for m in sys.modules if m.startswith('hermes.model.')))"
    result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "[]"
