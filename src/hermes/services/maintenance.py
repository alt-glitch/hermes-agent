"""Short-lived maintenance worker bound to the gateway's profile.

The gateway timer and Desktop start these operations in their own process so archiving and
network requests cannot hold a gateway connection loop or share a current profile with it.
"""

import os
import sys
import time
from collections.abc import Mapping
from datetime import UTC, datetime

from hermes.core import fs
from hermes.core.config.store import Config, ConfigStore
from hermes.core.config.views import CuratorSection
from hermes.core.home import Home
from hermes.core.profiles.ownership import ProfileOwner
from hermes.services import diagnostics
from hermes.tools.knowledge.skills import curator
from hermes.tools.scheduling import jobs


def review(home: Home, environ: Mapping[str, str], *, automatic: bool = False,
           preview: bool = False, owner: ProfileOwner | None = None, consolidate: bool = False) -> str:
    owner = owner or ProfileOwner.bind(home.path)
    if owner.path != home.path:
        raise ValueError("The selected profile changed.")
    owner.check()
    store = ConfigStore(home.path)
    if environ.get("HERMES_IGNORE_USER_CONFIG") == "1":
        if consolidate:
            raise ValueError("Curator model review needs the profile configuration.")
        env = dict(environ)
        config = Config({})
    else:
        env = {**environ, **store.env().resolve(environ)}
        owner.check()
        config = store.load(lookup=env.get)
    owner.check()
    options = config.view(CuratorSection)
    if automatic:
        if not curator.due(home, options, datetime.now(UTC), owner):
            return ""
        for name in ("state.db", "state.db-wal"):
            path = home.path / name
            if path.exists() and time.time() - path.stat().st_mtime < options.min_idle_hours * 3600:
                return ""
    owner.check()
    claim = fs.FileLock(home.path / "curator.run.lock", timeout=0)
    try:
        claim.acquire()
    except fs.LockTimeout:
        if automatic:
            return ""
        raise ValueError("A skill review is already running.") from None
    try:
        owner.check()
        cron = jobs.Store(home, lambda: datetime.now(UTC))
        protected = {skill for row in cron.read().records()
                     for skill in jobs.skills(row.get("skill"), row.get("skills"))} if cron.path.exists() else set()
        if consolidate or options.consolidate:
            from hermes.services import curation

            return curation.run(home, owner, env, config, protected, automatic=automatic, preview=preview)
        result = curator.review(home, config, env, protected, owner=owner, scheduled=automatic, preview=preview)
        return result.summary if result else ""
    finally:
        claim.release()


def run_due(home: Home, environ: Mapping[str, str], *, owner: ProfileOwner | None = None) -> None:
    from hermes.store import sweep

    owner = owner or ProfileOwner.bind(home.path)
    if owner.problem():
        return
    sweep.run_due(home, environ, owner=owner)
    if owner.problem():
        return
    try:
        diagnostics.expire(home, environ)
    finally:
        if not owner.problem() and (home.path / "skills").is_dir():
            review(home, environ, automatic=True, owner=owner)


def main(args: list[str], environ: Mapping[str, str]) -> int:
    home = Home.at(environ["HERMES_HOME"])
    match args:
        case ["tick", device, inode] if device.isdecimal() and inode.isdecimal():
            run_due(home, environ, owner=ProfileOwner(home.path, (int(device), int(inode))))
        case ["curator", device, inode, *flags] if device.isdecimal() and inode.isdecimal():
            if flags not in ([], ["--consolidate"]):
                return 2
            owner = ProfileOwner(home.path, (int(device), int(inode)))
            try:
                review(home, environ, owner=owner, consolidate=bool(flags))
            except (OSError, ValueError):
                return 1
        case ["curator"]:
            review(home, environ)
        case ["public-summary", "--consent", version]:
            print(diagnostics.share(home, version, environ))
        case _:
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:], os.environ))
