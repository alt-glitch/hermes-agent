"""`hermes profile`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class Profile(Args):
    profile_action: Annotated[str | None, S(dest='profile_action')]


class ProfileUse(Args):
    profile_name: Annotated[str, A('profile_name', help="Profile name (or 'default')")]


class ProfileCreate(Args):
    profile_name: Annotated[str, A('profile_name', help='Profile name (lowercase, alphanumeric)')]
    clone: Annotated[bool, A('--clone', action='store_true', help='Copy config.yaml, .env, SOUL.md, and skills from active profile (messaging bot tokens/allowlists are left behind; see --clone-channels)')]
    clone_all: Annotated[bool, A('--clone-all', action='store_true', help='Full copy of active profile (all state, excluding per-profile history and messaging channels)')]
    clone_from: Annotated[str | None, A('--clone-from', help='Source profile to clone from; implies --clone unless --clone-all is set', metavar='SOURCE')]
    clone_channels: Annotated[bool, A('--clone-channels', action='store_true', help="Also copy the source's messaging channels (bot tokens, allowlists, platform sections). Two profiles holding one bot token collide; refused when the source is served by a live multiplexed gateway.")]
    sync_imports: Annotated[bool, A('--sync-imports', action='store_true', help='With --clone/--clone-from: also carry over the `hermes import-agent` sync manifest so the new profile stays registered against the same Claude Code / Codex trees (`hermes -p <name> import-agent --sync`). Never syncs config from the source profile.')]
    no_alias: Annotated[bool, A('--no-alias', action='store_true', help='Skip wrapper script creation')]
    isolated_auth: Annotated[bool, A('--isolated-auth', action='store_true', help='Copy the logins (auth.json) once instead of sharing the default profile\'s, like unticking "Share keys & accounts" on the Desktop bot page. Single-use OAuth logins are left out of the copy and read from the default profile, unless the copy\'s saved logins kept another credential for that provider (an API key, or for Nous an agent key). From a named profile its logins are always copied this way.')]
    no_credentials: Annotated[bool, A('--no-credentials', action='store_true', help="Copy no API keys, logins or model from the launch profile (run `<name> setup` afterwards; not with --clone*, which copies the source's keys). The default profile's logins stay readable for any provider the new profile has not signed in to.")]
    no_skills: Annotated[bool, A('--no-skills', action='store_true', help='Create an empty profile with no bundled skills (opts out of `hermes update` skill sync)')]
    description: Annotated[str | None, A('--description', help='One- or two-sentence description of what this profile is good at. Used by the kanban decomposer to route tasks based on role instead of profile name alone. Skip and add later via `hermes profile describe`.')]


class ProfileDelete(Args):
    profile_name: Annotated[str, A('profile_name', help='Profile to delete')]
    yes: Annotated[bool, A('-y', '--yes', action='store_true', help='Skip confirmation prompt')]


class ProfileDescribe(Args):
    profile_name: Annotated[str | None, A('profile_name', nargs='?', help='Profile to describe (omit + use --all --auto to sweep)')]
    text: Annotated[str | None, A('--text', help='Set description to this exact text (overwrites any existing description)')]
    auto: Annotated[bool, A('--auto', action='store_true', help='Auto-generate description via the auxiliary LLM (uses auxiliary.profile_describer)')]
    overwrite: Annotated[bool, A('--overwrite', action='store_true', help='With --auto, replace user-authored descriptions too (default: only fill in missing or previously-auto descriptions)')]
    all_missing: Annotated[bool, A('--all', action='store_true', help='With --auto, run on every profile missing a description', dest='all_missing')]


class ProfileShow(Args):
    profile_name: Annotated[str, A('profile_name', help='Profile to show')]


class ProfileAlias(Args):
    profile_name: Annotated[str, A('profile_name', help='Profile name')]
    remove: Annotated[bool, A('--remove', action='store_true', help='Remove the wrapper script')]
    alias_name: Annotated[str | None, A('--name', help='Custom alias name (default: profile name)', metavar='NAME', dest='alias_name')]


class ProfileRename(Args):
    old_name: Annotated[str, A('old_name', help='Current profile name')]
    new_name: Annotated[str, A('new_name', help="New profile name (for 'default': a display name — the canonical id stays 'default')")]


class ProfileExport(Args):
    profile_name: Annotated[str, A('profile_name', help='Profile to export')]
    output: Annotated[str | None, A('-o', '--output', help='Output file (default: a managed profile-exports/<name>-<timestamp>.tar.gz under the default Hermes home)')]


class ProfileImport(Args):
    archive: Annotated[str, A('archive', help='Path to .tar.gz archive')]
    import_name: Annotated[str | None, A('--name', help='Profile name (default: inferred from archive)', metavar='NAME', dest='import_name')]



class ProfileInfo(Args):
    profile_name: Annotated[str, A('profile_name', help='Profile to inspect')]


class ProfilePurgeIdentity(Args):
    profile_name: Annotated[str, A('profile_name', help='Deleted profile name')]


class ProfileMigrateIdentity(Args):
    old_name: Annotated[str, A('old_name', help='Profile name before the rename')]
    new_name: Annotated[str, A('new_name', help='Profile name after the rename')]

NODES = (
    C(('profile',),
      handler='hermes.cli.commands.profile:profile_status',
      help='Manage profiles — multiple isolated Hermes instances',
      arguments=Profile),
    C(('profile', 'list'),
      handler='hermes.cli.commands.profile:list_profiles',
      help='List all profiles'),
    C(('profile', 'use'),
      handler='hermes.cli.commands.profile.manage:use_profile',
      help='Set sticky default profile',
      arguments=ProfileUse),
    C(('profile', 'create'),
      handler='hermes.cli.commands.profile.create:create_profile',
      help='Create a new profile',
      arguments=ProfileCreate),
    C(('profile', 'delete'),
      handler='hermes.cli.commands.profile.manage:delete_profile',
      help='Delete a profile',
      arguments=ProfileDelete),
    C(('profile', 'describe'),
      handler='hermes.cli.commands.profile.manage:describe_profile',
      help="Read or set a profile's description (used by the kanban orchestrator)",
      arguments=ProfileDescribe),
    C(('profile', 'show'),
      handler='hermes.cli.commands.profile.manage:show_profile',
      help='Show profile details',
      arguments=ProfileShow),
    C(('profile', 'alias'),
      handler='hermes.cli.commands.profile.manage:alias_profile',
      help='Manage wrapper scripts',
      arguments=ProfileAlias),
    C(('profile', 'rename'),
      handler='hermes.cli.commands.profile.manage:rename_profile',
      help="Rename a profile ('default': sets a display name; id unchanged)",
      arguments=ProfileRename),
    C(('profile', 'purge-identity'),
      handler='hermes.cli.commands.profile.manage:purge_identity',
      help="Retry a deleted profile's session/routing identity purge",
      description='Re-run the session/routing identity purge that `hermes profile delete` performs automatically. The profile directory is already gone when this is needed: state still keyed by the deleted profile name (routing keys, heartbeats, routing/delivery rows) is deleted. Run it after restarting the gateway (which reloads the routing index from the DB) or after stopping it. Idempotent.',
      arguments=ProfilePurgeIdentity),
    C(('profile', 'migrate-identity'),
      handler='hermes.cli.commands.profile.manage:migrate_identity',
      help="Retry a renamed profile's session/routing identity migration",
      description='Re-run the session/routing identity migration that `hermes profile rename` performs automatically. The rename has already happened when this is needed, so pass the OLD and NEW names: state still keyed by the old profile name (session keys, profile_name, heartbeats, routing/delivery rows) is rekeyed to the new one. Run it after restarting the gateway (which reloads the routing index from the DB) or after stopping it. Idempotent.',
      arguments=ProfileMigrateIdentity),
    C(('profile', 'export'),
      handler='hermes.cli.commands.profile.archive:export_profile',
      help='Export a profile to archive',
      arguments=ProfileExport),
    C(('profile', 'import'),
      handler='hermes.cli.commands.profile.archive:import_profile',
      help='Import a profile from archive',
      arguments=ProfileImport),
    C(('profile', 'install'),
      help='Install a profile distribution from a git URL or local directory',
      description='Install a Hermes profile distribution. SOURCE can be a git URL (github.com/user/repo, https://..., git@...) or a local directory containing distribution.yaml at its root.',
      arguments=(
        A('source', help='Distribution source (git URL or local directory)'),
        A('--name', help='Override profile name (default: read from manifest)', metavar='NAME', dest='install_name'),
        A('--alias', action='store_true', help='Create a shell wrapper alias for the installed profile'),
        A('--force', action='store_true', help='Overwrite an existing profile of the same name (user data preserved)'),
        A('-y', '--yes', action='store_true', help='Skip manifest preview confirmation'),
    )),
    C(('profile', 'update'),
      help='Re-pull a distribution and apply updates (user data preserved)',
      description='Fetch the distribution from its recorded source and overwrite distribution-owned files (SOUL.md, mcp.json) and the skills and cron jobs the distribution ships; skills or cron jobs you added yourself stay in place. User data (memories, sessions, auth, .env) is never touched. config.yaml is preserved unless --force-config is passed.',
      arguments=(
        A('profile_name', help='Profile to update'),
        A('--force-config', action='store_true', help='Also overwrite config.yaml (normally preserved to keep user overrides)'),
        A('-y', '--yes', action='store_true', help='Skip confirmation'),
    )),
    C(('profile', 'info'),
      handler='hermes.cli.commands.profile.distribution:info_profile',
      help="Show a profile's distribution manifest (version, requirements, source)",
      arguments=ProfileInfo),
)
