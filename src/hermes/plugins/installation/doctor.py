"""`hermes plugins doctor`, the child process: import one plugin and resolve everything it names.

Run as `python -m hermes.plugins.installation.doctor <plugin dir> <home>` by `hermes plugins doctor`, so a plugin that
hangs or kills its interpreter cannot take the command down with it. Prints one line per finding, then a
summary; lines starting with `ERROR` are failures.
"""

import os
import sys
import time
from pathlib import Path


def main(argv: list[str]) -> int:
    from hermes_plugin import ManifestError, load_manifest

    from hermes.core.config.store import ConfigStore
    from hermes.core.home import Home
    from hermes.plugins.runtime.handle import PluginHandle
    from hermes.plugins.runtime.load import Activation, Unavailable

    root, home = Path(argv[0]), Home.at(argv[1])
    started = time.monotonic()
    try:
        manifest = load_manifest(root)
    except ManifestError as error:
        print("ERROR: plugin.toml has problems: " + "; ".join(map(str, error.problems)))
        return 0
    store = ConfigStore(home.path)
    environ = dict(os.environ)
    handle = PluginHandle(home, manifest, root, environ, user_config=store.user, dotenv=lambda: {})
    activation = Activation(handle, home, environ)
    errors = 0
    try:
        activation.ensure()
    except Unavailable as missing:
        print(f"ERROR: Plugin load failed ({missing.stage}): {missing.reason}")
        return 0
    for where, ref in manifest.refs():
        try:
            activation.resolve(ref)
        except Unavailable as missing:
            errors += 1
            print(f"ERROR: {where} = {ref}: {missing.reason}")
    activation.close()
    offers = manifest.contributions()
    if not errors:
        print("OK: manifest parsing, import, setup and every handler it names passed "
              f"({time.monotonic() - started:.2f}s)")
    print("registrations: " + (", ".join(f"{n} {kind}" for kind, n in offers.items()) or "nothing"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
