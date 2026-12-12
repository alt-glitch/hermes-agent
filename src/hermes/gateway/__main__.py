"""`python -m hermes.gateway [--replace] [-v]`: the profile's gateway, as `hermes gateway run`.

What `hermes gateway ensure` / `attach --start` spawn when no gateway serves the profile, so the
desktop and the messaging platforms share one process per profile.
"""

import argparse
import os
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m hermes.gateway", description="Run the profile's gateway.")
    parser.add_argument("--restart", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("-v", "--verbose", action="count", default=0)
    parser.add_argument("-q", "--quiet", action="store_true")
    parser.add_argument("-p", "--profile")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--ensure", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--park-on-config-error", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--planned-stop", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    from hermes.core.home import resolve, set_process_home
    from hermes.gateway.process.serve import Options, planned_stop, run

    environ = dict(os.environ)
    home = resolve(environ, args.profile)
    if args.planned_stop:  # the service unit's ExecStop: the SIGTERM that follows was asked for
        from hermes.gateway.commands import running

        owner = running(home)
        if owner is not None:
            planned_stop(home, owner.pid)
        return 0
    set_process_home(home)
    if args.restart:
        from types import SimpleNamespace

        from hermes.gateway.commands import restart

        return restart(SimpleNamespace(home=home, environ=environ,
                                       args=SimpleNamespace(detach=True, interrupt=True)))
    code = run(home, environ, Options(replace=args.replace, verbosity=args.verbose, quiet=args.quiet,
                                      force=args.force, ensure=args.ensure))
    # launchd and Task Scheduler cannot be told "do not restart on 78": report it as a clean stop.
    return 0 if code == 78 and args.park_on_config_error else code


if __name__ == "__main__":
    sys.exit(main())
