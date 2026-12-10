"""`python -m hermes.gateway [--replace] [-v]`: the profile's gateway, as `hermes gateway run`.

What `hermes gateway ensure` / `attach --start` spawn when no gateway serves the profile, so the
desktop and the messaging platforms share one process per profile.
"""
from __future__ import annotations

import argparse
import os
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m hermes.gateway", description="Run the profile's gateway.")
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("-v", "--verbose", action="count", default=0)
    parser.add_argument("-q", "--quiet", action="store_true")
    parser.add_argument("-p", "--profile")
    args = parser.parse_args(argv)
    from hermes.core.home import resolve, set_process_home
    from hermes.gateway._serve import Options, run

    home = resolve(os.environ, args.profile)
    set_process_home(home)
    return run(home, os.environ, Options(replace=args.replace, verbosity=args.verbose, quiet=args.quiet))


if __name__ == "__main__":
    sys.exit(main())
