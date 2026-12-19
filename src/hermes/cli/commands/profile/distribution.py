"""`hermes profile install`, `update` and `info`: profile distributions with `main`'s screens (`profile_cmd.py`).

The work is `hermes.core.profiles.distribution`; this module previews, asks and reports. Cron jobs a distribution
ships are merged by `hermes.tools.scheduling.definitions`, new ones paused.
"""

import sys
import tempfile
from datetime import datetime
from pathlib import Path

from hermes.cli.context import Context
from hermes.cli.table.profile import ProfileInfo, ProfileInstall, ProfileUpdate
from hermes.core import clock
from hermes.core import home as homes
from hermes.core.config.env import EnvFile
from hermes.core.config.store import ConfigStore
from hermes.core.config.views import ConfigRoot
from hermes.core.json import JsonValue
from hermes.core.profiles import distribution as dist
from hermes.core.profiles import names
from hermes.services import install as installed
from hermes.tools.scheduling import definitions
from hermes.tools.scheduling.jobs import Store, StoreError

MANIFEST = dist.MANIFEST


def _confirm(prompt: str) -> bool:
    """y/N; end of input or Ctrl-C is a no (`main`'s profile prompt)."""
    try:
        return input(prompt).strip().lower() in {"y", "yes"}
    except EOFError, KeyboardInterrupt:
        return False


def _version(ctx: Context[object]) -> str:
    """This Hermes's version as a distribution's `hermes_requires` is checked against."""
    facts, _stamp = installed.read(installed.executing_root(), ctx.home, ctx.environ)
    return installed.version(facts)[0]


def _merge_jobs(ctx: Context[object]) -> dist.MergeJobs:
    def merge(source: Path, jobs_file: Path, reason: str) -> None:
        home = homes.Home.at(jobs_file.parent.parent)
        config = ConfigStore(home.path).load(lookup=ctx.environ.get)
        configured = ctx.environ.get("HERMES_TIMEZONE") or config.view(ConfigRoot).timezone
        zone = clock.zone_or_host(configured or None, environ=ctx.environ)[0]
        try:
            definitions.import_into(source, Store(home, lambda: datetime.now(zone)), reason, zone)
        except StoreError as error:
            raise ValueError(str(error)) from None

    return merge


def _has_key(path: Path, name: str) -> bool:
    try:
        return EnvFile.parse(path.read_bytes()).get(name) is not None
    except (OSError, UnicodeDecodeError, ValueError):
        return False


def _show(ctx: Context[object], plan: dist.Plan) -> None:
    """The preview `main` prints before asking (`_render_distribution_plan`)."""
    manifest = plan.manifest
    out = [f"\nDistribution: {manifest.name} v{manifest.version}"]
    if manifest.description:
        out.append(f"  {manifest.description}")
    if manifest.author:
        out.append(f"  Author:   {manifest.author}")
    if manifest.hermes_requires:
        out.append(f"  Requires: Hermes {manifest.hermes_requires}")
    out += [f"  Source:   {plan.provenance}", f"  Target:   {plan.target}"]
    if plan.existing:
        out.append("  (profile exists — will overwrite distribution-owned files only)" if plan.is_distribution else
                   "  ⚠ Profile exists but is NOT a distribution.  Installing here will\n"
                   "    overwrite its SOUL.md and mcp.json and replace any skill or cron job\n"
                   "    of the same name the distribution ships.\n"
                   "    Your memories, sessions, auth.json, and .env will be preserved,\n"
                   "    but any hand-edits to distribution-owned files will be lost.")
    if manifest.env_requires:
        out.append("\n  Env vars:")
        for need in manifest.env_requires:
            tag = "required" if need.required else "optional"
            # The shell's environment or the target profile's .env: a key already set is not asked for.
            have = ctx.environ.get(need.name) is not None or (plan.target.is_dir() and
                                                             _has_key(plan.target / ".env", need.name))
            status = "✓ set" if have else ("needs setting" if need.required else "—")
            out.append(f"    • {need.name} ({tag}, {status})" + (f" — {need.description}" if need.description
                                                                    else ""))
    if plan.has_cron:
        out.append("\n  ⚠ This distribution ships cron jobs.  They will NOT run automatically — review and enable "
                   "manually.")
    print("\n".join(out))


def install_profile(ctx: Context[ProfileInstall]) -> int:
    """`hermes profile install SOURCE`: preview (staged in a scratch folder, so declining changes nothing), ask,
    then install from a fresh staging."""
    args, store = ctx.args, ctx.home.store
    try:
        version = _version(ctx)
        with tempfile.TemporaryDirectory(prefix="hermes_dist_preview_") as work:
            preview = dist.plan(args.source, Path(work), store, ctx.environ, version, name=args.install_name)
            _show(ctx, preview)
            if not args.yes and not _confirm("\nProceed with install? [y/N] "):
                print("Install cancelled.")
                return 0
        with tempfile.TemporaryDirectory(prefix="hermes_dist_install_") as work:
            plan = dist.plan(args.source, Path(work), store, ctx.environ, version, name=args.install_name)
            dist.install(plan, store, _merge_jobs(ctx), force=args.force)
            wrapper = None
            if args.alias and names.alias_collision(plan.profile.name, ctx.home, ctx.environ) is None:
                try:
                    wrapper = names.write_wrapper(plan.profile.name, plan.profile.name, ctx.environ)
                except names.WrapperError as error:
                    print(error)
    except (dist.DistributionError, ValueError, OSError) as error:
        print(f"Error: {error}")
        return 1
    manifest = plan.manifest
    out = [f"\n✓ Installed '{manifest.name}' v{manifest.version}", f"  Profile path: {plan.target}"]
    if wrapper is not None:
        out.append(f"  Wrapper created: {wrapper}")
    if manifest.env_requires:
        out.append(f"  Next: copy .env.EXAMPLE to .env and fill in required keys:\n    {plan.target}/.env.EXAMPLE")
    if plan.has_cron:
        out.append(f"  Cron jobs were included but are NOT scheduled automatically.\n  Review them with:  hermes -p "
                   f"{manifest.name} cron list")
    out.append(f"\n  Use with:      hermes -p {manifest.name} chat")
    print("\n".join(out))
    return 0


def update_profile(ctx: Context[ProfileUpdate]) -> int:
    """`hermes profile update NAME`: the recorded source read again, owned files replaced, user data kept."""
    args, store = ctx.args, ctx.home.store
    try:
        profile = names.parse(args.profile_name)
        current = dist.read(store.home(profile).path)
        if current is None:
            print(f"Error: Profile '{profile}' is not a distribution (no {MANIFEST}). Only profiles installed via "
                  "`hermes profile install` can be updated.")
            return 1
        if not args.yes:
            print(f"\nUpdate '{profile}' from: {current.source or '(no source)'}")
            print(f"  Currently at version {current.version}")
            print("  --force-config set: config.yaml WILL be overwritten." if args.force_config else
                  "  config.yaml will be preserved (pass --force-config to overwrite).")
            print("  User data (memories, sessions, auth, .env) will NOT be touched.")
            if not _confirm("\nProceed? [y/N] "):
                print("Update cancelled.")
                return 0
        plan = dist.update(store, profile, ctx.environ, _version(ctx), _merge_jobs(ctx),
                           force_config=args.force_config)
    except (dist.DistributionError, homes.InvalidProfileName, ValueError, OSError) as error:
        print(f"Error: {error}")
        return 1
    print(f"\n✓ Updated '{plan.manifest.name}' → v{plan.manifest.version}")
    if plan.has_cron:
        print(f"  Cron files were refreshed.  Review with:  hermes -p {plan.manifest.name} cron list")
    return 0


def info_profile(ctx: Context[ProfileInfo]) -> int:
    """`hermes profile info NAME`: the manifest as `main` prints it (`profile_cmd._profile_info`)."""
    raw = ctx.args.profile_name
    try:
        profile = names.parse(raw)
        home = ctx.home.store.home(profile).path
        if not home.is_dir():
            raise dist.DistributionError(names.unknown(profile))
        manifest = dist.read(home)
    except (homes.InvalidProfileName, dist.DistributionError) as error:
        print(f"Error: {error}")
        return 1
    if manifest is None:
        print(f"Profile '{raw}' is not a distribution (no {MANIFEST}).")
        return 0
    out = [f"\nDistribution: {manifest.name}", f"Version:      {manifest.version}"]
    fields = (("Description:  ", manifest.description), ("Author:       ", manifest.author),
              ("License:      ", manifest.license), ("Requires:     Hermes ", manifest.hermes_requires),
              ("Source:       ", manifest.source), ("Installed:    ", manifest.installed_at))
    out += [label + value for label, value in fields if value]
    if manifest.env_requires:
        out.append("\nEnvironment variables:")
        for need in manifest.env_requires:
            line = f"  {need.name} ({'required' if need.required else 'optional'})"
            out.append(line + (f" — {need.description}" if need.description else ""))
            if need.default is not None:
                out.append(f"      default: {_python_text(need.default)}")
    sys.stdout.write("\n".join(out) + "\n\n")
    return 0


def _python_text(value: JsonValue) -> str:
    """How `main` prints a YAML value with `print(f"{value}")`: Python's spelling (`True`, `['a']`)."""
    return str(value)
