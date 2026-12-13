"""`hermes migrate relay [--all-profiles] [--no-validate]`: the active profile's (or every profile's) legacy
Relay exporter variables, as `main`'s report prints them."""

from typing import TYPE_CHECKING

from hermes.core.home import ProfileId
from hermes.services.migrate import relay

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.migrate import Relay


def run(ctx: Context[Relay]) -> int:
    store = ctx.home.store
    homes = ([store.home(ProfileId.DEFAULT).path, *(store.home(p).path for p in store.profiles())]
             if ctx.args.all_profiles else [ctx.home.path])
    outcomes = [relay.migrate(home) for home in homes]
    report(outcomes)
    for outcome in outcomes:
        if isinstance(outcome, relay.Skipped):
            print(f"  {outcome.home}: nothing to migrate ({outcome.reason}).")
    return 0


def report(outcomes: list[relay.Outcome]) -> None:
    """The notice `hermes update` and `hermes migrate relay` print when a profile was migrated."""
    migrated = [o for o in outcomes if isinstance(o, relay.Migrated)]
    if not migrated:
        return
    print()
    print("\033[1;33m⚠  NeMo Relay exporter configuration migrated\033[0m")
    print("   Relay no longer reads the legacy HERMES_NEMO_RELAY_ATIF_*/ATOF_* variables.")
    print("   Each profile below now has a generated relay-plugins.toml selected by")
    print(f"   {relay.TOML_ENV} in its .env (legacy lines commented out, not deleted):")
    for outcome in migrated:
        label = outcome.home.name if outcome.home.parent.name == "profiles" else "default"
        print(f"     • {label}: {outcome.toml}")
    print("   Restart the gateway to apply the migrated exporter settings. Review the file and adjust paths if needed.")
