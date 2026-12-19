"""`hermes update`: its command paths, in the order its help lists them."""

from hermes.cli.spec import SUPPRESS, A, C, T

NODES = (
    C(
        ("update",),
        handler="hermes.cli.commands.update:main",
        help="Update Hermes Agent to the latest version",
        description="Pull the latest changes from git and reinstall dependencies",
        arguments=(
            A(
                "--gateway",
                action="store_true",
                help="Gateway mode: use file-based IPC for prompts instead of stdin (used internally by /update)",
            ),
            A("--check", action="store_true", help="Check whether an update is available without installing anything"),
            A(
                "--plan",
                action="store_true",
                help="Show the update plan and exit without changing anything: install kind (git/docker/nix), every running Hermes service across all profiles with its supervisor and running code version, and how each will be restarted. Read-only; safe on a live fleet.",
            ),
            A(
                "--list-venv-holders",
                action="store_true",
                help="Print the processes the Windows venv-holder guard would refuse on as a JSON list [{pid, exe, argv, kind}] and exit: 0 when the venv is free, 3 when holders are present. Read-only; kind is gateway / backend (Desktop serve) / hermes:<subcommand> / python, so a scheduled update can stop exactly those PIDs instead of looping. Always [] off Windows.",
            ),
            A(
                "--no-backup",
                action="store_true",
                help="Skip ALL pre-update backups for this run (both the quick state snapshot and the full zip; overrides updates.pre_update_backup)",
            ),
            A(
                "--backup",
                action="store_true",
                help="Force a FULL pre-update backup (quick state snapshot + HERMES_HOME zip) for this run, regardless of updates.pre_update_backup",
            ),
            A(
                "--yes",
                "-y",
                action="store_true",
                help="Run without blocking on prompts: accepts the config-migration and stash-restore prompts, skips the fork-upstream prompt without adding a remote. API-key entry is skipped; run 'hermes config migrate' separately for those.",
            ),
            A(
                "--keep-stash",
                action="store_true",
                help="Do NOT re-apply local changes after the update. Uncommitted changes are still stashed so the update can proceed, but they stay parked in git stash instead of being restored onto the updated code. Used by the desktop updater so local source edits never silently ride along across updates.",
            ),
            A(
                "--branch",
                help="Update against this branch instead of the default (main). If the local checkout is on a different branch, hermes will switch to the requested branch first (auto-stashing any uncommitted changes).",
                metavar="NAME",
            ),
            A(
                "--switch-branch",
                action="store_true",
                help="With updates.parked_branch_strategy: update_in_place configured, override it for this run: switch to the update target and update THERE instead of merging the target into the checked-out branch. The branch is left exactly as it was — no merge commit is written into its history. Use on long-lived feature branches where an update-driven merge commit would pollute the branch. No effect under the default strategy (switch), which already switches. Still refuses to touch a dirty tree.",
            ),
            A(
                "--force",
                action="store_true",
                help="Linux/macOS: stop every gateway this update owns NOW instead of waiting for in-flight work to finish: running turns are interrupted, background subagents and tool/background processes are stopped (anything still alive after ~12s is killed), then the update runs and the gateways restart on the new code. Choose it when starting the update; it cannot interrupt another update that is already waiting. Windows: proceed when another hermes.exe is detected (the Windows pause keeps its drain). Does NOT bypass the Windows venv-process guard (see --force-venv).",
            ),
            A(
                "--force-venv",
                action="store_true",
                help="Windows: mutate the venv even while other processes are running from its interpreter (desktop backend, gateway, terminals). Those processes keep native .pyd files locked, so the dependency sync will likely fail partway and strand the install half-updated. Use only if you know the detected holders are false positives.",
            ),
            A(
                "--set-channel",
                type=T("hermes.cli.types:validate_name"),
                help="Persist the update channel for THIS install (recorded per install in config.yaml under update.installs). Names are resolved from the release archive, not a built-in list. Official source checkouts default to 'stable' (the latest published vX.Y.Z release, exact commit); 'main' follows the source branch. Package channels are baked into their identities.",
                metavar="CHANNEL",
            ),
            A(
                "--install-id",
                action="store_true",
                help="Print this install's id and path (the id keys its per-install channel record in config.yaml) and exit.",
            ),
            A(
                "--channel",
                type=T("hermes.cli.types:validate_name"),
                help="Track CHANNEL for this run only (transient override; --set-channel persists). 'stable' and 'canary' select published releases, 'main' the branch tip. Source installs only.",
                metavar="CHANNEL",
            ),
            A(
                "--no-gateway-restart",
                action="store_true",
                help="Update code and dependencies but defer the fleet restart. Use for updates running inside a gateway cgroup, then restart gateways separately.",
            ),
            # The desktop app's (plans/desktop-main.md): not in main's help, so hidden from it.
            A("--json", action="store_true", help=SUPPRESS),
            A("--desktop-handoff", action="store_true", help=SUPPRESS),
            A("--desktop-pid", type=int, help=SUPPRESS),
            A("--relaunch", help=SUPPRESS),
            A("--relaunch-arg", action="append", default=[], help=SUPPRESS),
            # The new build's part of an update, run by the updater with the new launcher: every profile's
            # enabled plugins' packages (hermes.plugins.installation.prepared). Not in main's help.
            A("--prepare-plugins", action="store_true", help=SUPPRESS),
            # The new build's part of an update, before the safety nets and the gateway restart: every profile's
            # config.yaml migrated by the new ladder (hermes.services.update.configs). Not in main's help.
            A("--migrate-configs", action="store_true", help=SUPPRESS),
            # The new build's part of the first update from main (hermes.services.update.bridge): main's completion
            # after its code moved, against the pre-update snapshots main's updater took. Not in main's help.
            A("--complete-from-main", metavar="SNAPSHOTS", help=SUPPRESS),
            # The new build's part of an update, before the config pass: its bundled skills synced into every
            # profile, said as main says it (hermes.services.update.skills). Not in main's help.
            A("--sync-skills", action="store_true", help=SUPPRESS),
        ),
        # The updater's own pass reports what it migrated (--migrate-configs); the old code's ladder at the
        # start of `hermes update` would only migrate the invoking profile to the old schema first.
        migrate_config=False,
    ),
)
