"""`hermes skills`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class SkillsExport(Args):
    output: Annotated[str, A('output', help='Output JSON file path (use - for stdout)')]


class SkillsImport(Args):
    input: Annotated[str, A('input', help='Input JSON file path')]
    force: Annotated[bool, A('--force', action='store_true', help='Force install despite caution verdict')]


class SkillsTapAdd(Args):
    repo: Annotated[str, A('repo', help='GitHub repo (e.g. owner/repo)')]


class SkillsTapRemove(Args):
    name: Annotated[str, A('name', help='Tap name to remove')]


class SkillsProject(Args):
    path: Annotated[str | None, A('path', nargs='?', help='Project root to trust (default: enclosing git checkout of cwd)')]


class SkillsUntrust(Args):
    path: Annotated[str | None, A('path', nargs='?', help='Project root to untrust (default: enclosing git checkout of cwd)')]


class SkillsList(Args):
    source: Annotated[str, A('--source', default='all', choices=['all', 'hub', 'builtin', 'local'])]
    enabled_only: Annotated[bool, A('--enabled-only', action='store_true', help='Hide disabled skills. Use with -p <profile> to see exactly which skills will load for that profile.')]


class SkillsCheck(Args):
    name: Annotated[str | None, A('name', nargs='?', help='Specific skill to check (default: all)')]


class SkillsUpdate(Args):
    name: Annotated[str | None, A('name', nargs='?', help='Specific skill to update (default: all outdated skills)')]
    force: Annotated[bool, A('--force', action='store_true', help='Overwrite skills you have edited locally (they are skipped by default)')]


class SkillsAudit(Args):
    name: Annotated[str | None, A('name', nargs='?', help='Specific skill to audit (default: all)')]
    deep: Annotated[bool, A('--deep', action='store_true', help='Run AST-level analysis on Python files (opt-in diagnostic)')]


class SkillsListModified(Args):
    json: Annotated[bool, A('--json', action='store_true', help='Output the list as JSON')]


class SkillsDiff(Args):
    name: Annotated[str, A('name', help='Skill name to diff (e.g. google-workspace)')]


class SkillsInstall(Args):
    identifier: Annotated[str, A('identifier', help='Skill identifier (e.g. openai/skills/skill-creator) or a direct HTTP(S) URL to a SKILL.md file')]
    category: Annotated[str, A('--category', default='', help='Category folder to install into')]
    name: Annotated[str, A('--name', default='', help='Override the skill name (useful when installing from a URL whose SKILL.md has no `name:` frontmatter)')]
    force: Annotated[bool, A('--force', action='store_true', help='Install despite blocked scan verdict')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip confirmation prompt (needed in TUI mode)')]


class SkillsInspect(Args):
    identifier: Annotated[str, A('identifier', help='Skill identifier')]


class SkillsUninstall(Args):
    name: Annotated[str, A('name', help='Skill name to remove')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip confirmation prompt')]


class SkillsSearch(Args):
    query: Annotated[str, A('query', help='Search query')]
    source: Annotated[str, A('--source', default='all', choices=['all', 'official', 'skills-sh', 'well-known', 'github', 'clawhub', 'lobehub', 'browse-sh', 'nvidia', 'openai', 'anthropic', 'huggingface', 'voltagent', 'gstack', 'minimax'], help='Filter by source or provider (e.g. nvidia, openai)')]
    limit: Annotated[int, A('--limit', default=25, type=int, help='Max results')]
    json: Annotated[bool, A('--json', action='store_true', help='Output JSON instead of a table (full identifiers, scripting-friendly)')]


class SkillsBrowse(Args):
    page: Annotated[int, A('--page', default=1, type=int, help='Page number (default: 1)')]
    size: Annotated[int, A('--size', default=20, type=int, help='Results per page (default: 20)')]
    source: Annotated[str, A('--source', default='all', choices=['all', 'official', 'skills-sh', 'well-known', 'github', 'clawhub', 'lobehub', 'browse-sh', 'nvidia', 'openai', 'anthropic', 'huggingface', 'voltagent', 'gstack', 'minimax'], help='Filter by source or provider (e.g. nvidia, openai) (default: all)')]


class SkillsRepair(Args):
    name: Annotated[str, A('name', help="Official optional skill folder/frontmatter name, or 'all'")]
    restore: Annotated[bool, A('--restore', action='store_true', help='Restore from official optional source, backing up existing matching copies')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip confirmation prompt when using --restore')]


class SkillsReset(Args):
    name: Annotated[str, A('name', help='Skill name to reset (e.g. google-workspace)')]
    restore: Annotated[bool, A('--restore', action='store_true', help='Also delete the current copy and re-copy the bundled version')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip confirmation prompt when using --restore')]


class SkillsOptOut(Args):
    remove: Annotated[bool, A('--remove', action='store_true', help='Also delete already-present unmodified bundled skills')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip confirmation prompt when using --remove')]


class SkillsOptIn(Args):
    sync: Annotated[bool, A('--sync', action='store_true', help='Re-seed bundled skills immediately instead of waiting for update')]


NODES = (
    C(('skills',),
      handler='hermes.cli.commands.skills:usage',
      help='Search, install, configure, and manage skills',
      description='Search, install, inspect, audit, configure, and manage skills from skills.sh, well-known agent skill endpoints, GitHub, ClawHub, and other registries.',
      arguments=(
        S(dest='skills_action'),
    )),
    C(('skills', 'trust'),
      help='Trust a project so its repo-local skills (./.hermes/skills, ./.agents/skills) load',
      handler='hermes.cli.commands.skills.project:trust',
      arguments=SkillsProject),
    C(('skills', 'untrust'),
      help='Revoke project-skill trust for a repo',
      handler='hermes.cli.commands.skills.project:untrust',
      arguments=SkillsUntrust),
    C(('skills', 'browse'),
      help='Browse all available skills (paginated)',
      handler='hermes.cli.commands.skills.hub:browse',
      arguments=SkillsBrowse),
    C(('skills', 'search'),
      help='Search skill registries',
      handler='hermes.cli.commands.skills.hub:search',
      arguments=SkillsSearch),
    C(('skills', 'install'),
      help='Install a skill',
      handler='hermes.cli.commands.skills.hub:install',
      arguments=SkillsInstall),
    C(('skills', 'inspect'),
      help='Preview a skill without installing',
      handler='hermes.cli.commands.skills.hub:inspect',
      arguments=SkillsInspect),
    C(('skills', 'list'),
      help='List installed skills',
      handler='hermes.cli.commands.skills:list_skills',
      arguments=SkillsList),
    C(('skills', 'check'),
      help='Check installed hub skills for updates',
      handler='hermes.cli.commands.skills.check:check',
      arguments=SkillsCheck),
    C(('skills', 'update'),
      help='Update installed hub skills',
      handler='hermes.cli.commands.skills.hub:update',
      arguments=SkillsUpdate),
    C(('skills', 'audit'),
      help='Re-scan installed hub skills',
      handler='hermes.cli.commands.skills.hub:audit',
      arguments=SkillsAudit),
    C(('skills', 'uninstall'),
      help='Remove a hub-installed skill',
      handler='hermes.cli.commands.skills.hub:uninstall',
      arguments=SkillsUninstall),
    C(('skills', 'reset'),
      help="Reset a bundled skill — clears 'user-modified' tracking so updates work again",
      description="Clear a bundled skill's entry from the sync manifest (~/.hermes/skills/.bundled_manifest) so future 'hermes update' runs stop marking it as user-modified. Pass --restore to also replace the current copy with the bundled version.",
      handler='hermes.cli.commands.skills.bundled:reset',
      arguments=SkillsReset),
    C(('skills', 'list-modified'),
      handler='hermes.cli.commands.skills:list_modified',
      help="List bundled skills you've edited (which `hermes update` keeps)",
      description='Show the bundled skills whose local copy differs from the version last synced, i.e. the ones `hermes update` reports as user-modified and skips. Use `hermes skills diff <name>` to see changes and `hermes skills reset <name>` to resume updates.',
      arguments=SkillsListModified),
    C(('skills', 'diff'),
      handler='hermes.cli.commands.skills:diff',
      help='Show how your copy of a bundled skill differs from the stock version',
      description='Print a unified diff between your local copy of a bundled skill and the current bundled (stock) version, so you can confirm what changed before running `hermes skills reset`.',
      arguments=SkillsDiff),
    C(('skills', 'opt-out'),
      help='Stop bundled skills from being seeded into this profile',
      description='Write the .no-bundled-skills marker so the installer, `hermes update`, and any direct sync stop seeding bundled skills into the active profile. By default nothing already on disk is touched. Pass --remove to ALSO delete bundled skills that are unmodified (user-edited and hub/local skills are never removed).',
      handler='hermes.cli.commands.skills.bundled:opt_out',
      arguments=SkillsOptOut),
    C(('skills', 'opt-in'),
      help='Re-enable bundled-skill seeding (undo opt-out)',
      description='Remove the .no-bundled-skills marker so bundled skills are seeded again on the next `hermes update`. Pass --sync to re-seed now.',
      handler='hermes.cli.commands.skills.bundled:opt_in',
      arguments=SkillsOptIn),
    C(('skills', 'repair-official'),
      help='Backfill or restore official optional skills from repo source',
      description="Repair official optional skill provenance. By default, only backfills hub metadata for exact matches. Pass --restore to replace missing or mutated active copies from optional-skills/, moving existing copies to a restore backup first. Use name 'all' to repair every optional skill.",
      handler='hermes.cli.commands.skills.bundled:repair_official',
      arguments=SkillsRepair),
    C(('skills', 'publish'),
      help='Publish a skill to a registry',
      arguments=(
        A('skill_path', help='Path to skill directory'),
        A('--to', default='github', choices=['github', 'clawhub'], help='Target registry'),
        A('--repo', default='', help='Target GitHub repo (e.g. openai/skills)'),
    )),
    C(('skills', 'snapshot'),
      help='Export/import skill configurations',
      arguments=(
        S(dest='snapshot_action'),
    )),
    C(('skills', 'snapshot', 'export'),
      help='Export installed skills to a file',
      handler='hermes.cli.commands.skills.transfer:export',
      arguments=SkillsExport),
    C(('skills', 'snapshot', 'import'),
      help='Import and install skills from a file',
      handler='hermes.cli.commands.skills.transfer:restore',
      arguments=SkillsImport),
    C(('skills', 'tap'),
      help='Manage skill sources',
      arguments=(
        S(dest='tap_action'),
    )),
    C(('skills', 'tap', 'list'),
      handler='hermes.cli.commands.skills:tap_list',
      help='List configured taps'),
    C(('skills', 'tap', 'add'),
      help='Add a GitHub repo as skill source',
      handler='hermes.cli.commands.skills.transfer:add',
      arguments=SkillsTapAdd),
    C(('skills', 'tap', 'remove'),
      help='Remove a tap',
      handler='hermes.cli.commands.skills.transfer:remove',
      arguments=SkillsTapRemove),
    C(('skills', 'config'),
      handler='hermes.cli.commands.skills.configure:configure',
      help='Interactive skill configuration — enable/disable individual skills'),
)
