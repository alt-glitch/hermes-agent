"""Markers every test kind may use.

- `platforms(*names)`: run only on hosts named here: `linux`, `macos`, `windows`, or `posix`.
- `spawns_gateway_lookalike`: the test runs a process that looks like a gateway to a process scan.
"""

import sys

import pytest

_HOST = {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(sys.platform, sys.platform)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "platforms(*names): run only on these hosts (linux, macos, windows, posix)")
    config.addinivalue_line("markers", "spawns_gateway_lookalike: runs a process a gateway scan would match")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        for mark in item.iter_markers("platforms"):
            allowed = set(mark.args)
            if _HOST not in allowed and not ("posix" in allowed and _HOST != "windows"):
                item.add_marker(pytest.mark.skip(reason=f"runs only on {', '.join(sorted(allowed))}"))


@pytest.fixture(autouse=True)
def _process_home_unpinned():
    """An entry point pins the home its process serves. A test that runs one in-process must not
    leave that pin for the next test, which would then read the wrong home."""
    yield
    from hermes.core import home

    home.set_process_home(None)
