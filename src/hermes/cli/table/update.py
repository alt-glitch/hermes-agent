"""`hermes update`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import SUPPRESS, A, Args, C, T


class Update(Args):
    gateway: Annotated[bool, A(
                "--gateway",
                action="store_true",
                help="Gateway mode: use file-based IPC for prompts instead of stdin (used internally by /update)",
            )]
    check: Annotated[bool, A("--check", action="store_true", help="Check whether an update is available without installing anything")]
    plan: Annotated[bool, A(
                "--plan",
                action="store_true",
                help="Show the update plan and exit without changing anything: install kind (git/docker/nix), every running Hermes service across all profiles with its supervisor and running code version, and how each will be restarted. Read-only; safe on a live fleet.",
            )]
    list_venv_holders: Annotated[bool, A(
                "--list-venv-holders",
                action="store_true",
                help="Print the processes the Windows venv-holder guard would refuse on as a JSON list [{pid, exe, argv, kind}] and exit: 0 when the venv is free, 3 when holders are present. Read-only; kind is gateway / backend (Desktop serve) / hermes:<subcommand> / python, so a scheduled update can stop exactly those PIDs instead of looping. Always [] off Windows.",
            )]
    no_backup: Annotated[bool, A(
                "--no-backup",
                action="store_true",
                help="Skip ALL pre-update backups for this run (both the quick state snapshot and the full zip; overrides updates.pre_update_backup)",
            )]
    backup: Annotated[bool, A(
                "--backup",
                action="store_true",
                help="Force a FULL pre-update backup (quick state snapshot + HERMES_HOME zip) for this run, regardless of updates.pre_update_backup",
            )]
    yes: Annotated[bool, A(
                "--yes",
                "-y",
                action="store_true",
                help="Run without blocking on prompts: accepts the config-migration and stash-restore prompts, skips the fork-upstream prompt without adding a remote. API-key entry is skipped; run 'hermes config migrate' separately for those.",
            )]
    keep_stash: Annotated[bool, A(
                "--keep-stash",
                action="store_true",
                help="Do NOT re-apply local changes after the update. Uncommitted changes are still stashed so the update can proceed, but they stay parked in git stash instead of being restored onto the updated code. Used by the desktop updater so local source edits never silently ride along across updates.",
            )]
    branch: Annotated[str | None, A(
                "--branch",
                help="Update against this branch instead of the default (main). If the local checkout is on a different branch, hermes will switch to the requested branch first (auto-stashing any uncommitted changes).",
                metavar="NAME",
            )]
    switch_branch: Annotated[bool, A(
                "--switch-branch",
                action="store_true",
                help="With updates.parked_branch_strategy: update_in_place configured, override it for this run: switch to the update target and update THERE instead of merging the target into the checked-out branch. The branch is left exactly as it was — no merge commit is written into its history. Use on long-lived feature branches where an update-driven merge commit would pollute the branch. No effect under the default strategy (switch), which already switches. Still refuses to touch a dirty tree.",
            )]
    force: Annotated[bool, A(
                "--force",
                action="store_true",
                help="Linux/macOS: stop every gateway this update owns NOW instead of waiting for in-flight work to finish: running turns are interrupted, background subagents and tool/background processes are stopped (anything still alive after ~12s is killed), then the update runs and the gateways restart on the new code. Choose it when starting the update; it cannot interrupt another update that is already waiting. Windows: proceed when another hermes.exe is detected (the Windows pause keeps its drain). Does NOT bypass the Windows venv-process guard (see --force-venv).",
            )]
    force_venv: Annotated[bool, A(
                "--force-venv",
                action="store_true",
                help="Windows: mutate the venv even while other processes are running from its interpreter (desktop backend, gateway, terminals). Those processes keep native .pyd files locked, so the dependency sync will likely fail partway and strand the install half-updated. Use only if you know the detected holders are false positives.",
            )]
    set_channel: Annotated[str | None, A(
                "--set-channel",
                type=T("hermes.cli.types:validate_name"),
                help="Persist the update channel for THIS install (recorded per install in config.yaml under update.installs). Names are resolved from the release archive, not a built-in list. Official source checkouts default to 'stable' (the latest published vX.Y.Z release, exact commit); 'main' follows the source branch. Package channels are baked into their identities.",
                metavar="CHANNEL",
            )]
    install_id: Annotated[bool, A(
                "--install-id",
                action="store_true",
                help="Print this install's id and path (the id keys its per-install channel record in config.yaml) and exit.",
            )]
    channel: Annotated[str | None, A(
                "--channel",
                type=T("hermes.cli.types:validate_name"),
                help="Track CHANNEL for this run only (transient override; --set-channel persists). 'stable' and 'canary' select published releases, 'main' the branch tip. Source installs only.",
                metavar="CHANNEL",
            )]
    no_gateway_restart: Annotated[bool, A(
                "--no-gateway-restart",
                action="store_true",
                help="Update code and dependencies but defer the fleet restart. Use for updates running inside a gateway cgroup, then restart gateways separately.",
            )]
    json: Annotated[bool, A("--json", action="store_true", help=SUPPRESS)]
    desktop_handoff: Annotated[bool, A("--desktop-handoff", action="store_true", help=SUPPRESS)]
    desktop_pid: Annotated[int | None, A("--desktop-pid", type=int, help=SUPPRESS)]
    relaunch: Annotated[str | None, A("--relaunch", help=SUPPRESS)]
    relaunch_arg: Annotated[list[str], A("--relaunch-arg", action="append", default=[], help=SUPPRESS)]


NODES = (
    C(
        ("update",),
        handler="hermes.cli.commands.update:main",
        help="Update Hermes Agent to the latest version",
        description="Pull the latest changes from git and reinstall dependencies",
        arguments=Update,
    ),
)
