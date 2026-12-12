"""Release-owned plugin data, identical in a checkout and a non-editable wheel.

Wheel installers place data under the environment prefix. The embedded launcher adds its
relocatable venv's site-packages to a separate interpreter, so sys.prefix can name the wrong
environment. Locate the files relative to the copy of Hermes actually imported.
"""

from pathlib import Path


def release_root(module: Path = Path(__file__)) -> Path:
    library = module.resolve().parents[2]
    if library.name == "src" and (library.parent / "pyproject.toml").is_file():
        return library.parent
    # pip --target places the data next to the package. Regular venv layouts are
    # Lib/site-packages (Windows) and lib/pythonX.Y/site-packages (POSIX).
    for base in (library, library.parents[1], library.parents[2]):
        root = base / "share" / "hermes-agent"
        if (root / "plugins").is_dir():
            return root
    return library / "share" / "hermes-agent"
