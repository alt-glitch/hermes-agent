"""`hermes skills` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('skills',),
      help='Search, install, configure, and manage skills',
      description='Search, install, inspect, audit, configure, and manage skills from skills.sh, well-known agent skill endpoints, GitHub, ClawHub, and other registries.',
      arguments=(
        S(dest='skills_action'),
    )),
    C(('skills', 'trust'),
      help='Trust a project so its repo-local skills (./.hermes/skills, ./.agents/skills) load',
      arguments=(
        A('path', nargs='?', help='Project root to trust (default: enclosing git checkout of cwd)'),
    )),
    C(('skills', 'untrust'),
      help='Revoke project-skill trust for a repo',
      arguments=(
        A('path', nargs='?', help='Project root to untrust (default: enclosing git checkout of cwd)'),
    )),
    C(('skills', 'browse'),
      help='Browse all available skills (paginated)',
      arguments=(
        A('--page', default=1, type=int, help='Page number (default: 1)'),
        A('--size', default=20, type=int, help='Results per page (default: 20)'),
        A('--source', default='all', choices=['all', 'official', 'skills-sh', 'well-known', 'github', 'clawhub', 'lobehub', 'browse-sh', 'nvidia', 'openai', 'anthropic', 'huggingface', 'voltagent', 'gstack', 'minimax'], help='Filter by source or provider (e.g. nvidia, openai) (default: all)'),
    )),
    C(('skills', 'search'),
      help='Search skill registries',
      arguments=(
        A('query', help='Search query'),
        A('--source', default='all', choices=['all', 'official', 'skills-sh', 'well-known', 'github', 'clawhub', 'lobehub', 'browse-sh', 'nvidia', 'openai', 'anthropic', 'huggingface', 'voltagent', 'gstack', 'minimax'], help='Filter by source or provider (e.g. nvidia, openai)'),
        A('--limit', default=25, type=int, help='Max results'),
        A('--json', action='store_true', help='Output JSON instead of a table (full identifiers, scripting-friendly)'),
    )),
    C(('skills', 'install'),
      help='Install a skill',
      arguments=(
        A('identifier', help='Skill identifier (e.g. openai/skills/skill-creator) or a direct HTTP(S) URL to a SKILL.md file'),
        A('--category', default='', help='Category folder to install into'),
        A('--name', default='', help='Override the skill name (useful when installing from a URL whose SKILL.md has no `name:` frontmatter)'),
        A('--force', action='store_true', help='Install despite blocked scan verdict'),
        A('--yes', '-y', action='store_true', help='Skip confirmation prompt (needed in TUI mode)'),
    )),
    C(('skills', 'inspect'),
      help='Preview a skill without installing',
      arguments=(
        A('identifier', help='Skill identifier'),
    )),
    C(('skills', 'list'),
      help='List installed skills',
      arguments=(
        A('--source', default='all', choices=['all', 'hub', 'builtin', 'local']),
        A('--enabled-only', action='store_true', help='Hide disabled skills. Use with -p <profile> to see exactly which skills will load for that profile.'),
    )),
    C(('skills', 'check'),
      help='Check installed hub skills for updates',
      arguments=(
        A('name', nargs='?', help='Specific skill to check (default: all)'),
    )),
    C(('skills', 'update'),
      help='Update installed hub skills',
      arguments=(
        A('name', nargs='?', help='Specific skill to update (default: all outdated skills)'),
        A('--force', action='store_true', help='Overwrite skills you have edited locally (they are skipped by default)'),
    )),
    C(('skills', 'audit'),
      help='Re-scan installed hub skills',
      arguments=(
        A('name', nargs='?', help='Specific skill to audit (default: all)'),
        A('--deep', action='store_true', help='Run AST-level analysis on Python files (opt-in diagnostic)'),
    )),
    C(('skills', 'uninstall'),
      help='Remove a hub-installed skill',
      arguments=(
        A('name', help='Skill name to remove'),
        A('--yes', '-y', action='store_true', help='Skip confirmation prompt'),
    )),
    C(('skills', 'reset'),
      help="Reset a bundled skill — clears 'user-modified' tracking so updates work again",
      description="Clear a bundled skill's entry from the sync manifest (~/.hermes/skills/.bundled_manifest) so future 'hermes update' runs stop marking it as user-modified. Pass --restore to also replace the current copy with the bundled version.",
      arguments=(
        A('name', help='Skill name to reset (e.g. google-workspace)'),
        A('--restore', action='store_true', help='Also delete the current copy and re-copy the bundled version'),
        A('--yes', '-y', action='store_true', help='Skip confirmation prompt when using --restore'),
    )),
    C(('skills', 'list-modified'),
      help="List bundled skills you've edited (which `hermes update` keeps)",
      description='Show the bundled skills whose local copy differs from the version last synced, i.e. the ones `hermes update` reports as user-modified and skips. Use `hermes skills diff <name>` to see changes and `hermes skills reset <name>` to resume updates.',
      arguments=(
        A('--json', action='store_true', help='Output the list as JSON'),
    )),
    C(('skills', 'diff'),
      help='Show how your copy of a bundled skill differs from the stock version',
      description='Print a unified diff between your local copy of a bundled skill and the current bundled (stock) version, so you can confirm what changed before running `hermes skills reset`.',
      arguments=(
        A('name', help='Skill name to diff (e.g. google-workspace)'),
    )),
    C(('skills', 'opt-out'),
      help='Stop bundled skills from being seeded into this profile',
      description='Write the .no-bundled-skills marker so the installer, `hermes update`, and any direct sync stop seeding bundled skills into the active profile. By default nothing already on disk is touched. Pass --remove to ALSO delete bundled skills that are unmodified (user-edited and hub/local skills are never removed).',
      arguments=(
        A('--remove', action='store_true', help='Also delete already-present unmodified bundled skills'),
        A('--yes', '-y', action='store_true', help='Skip confirmation prompt when using --remove'),
    )),
    C(('skills', 'opt-in'),
      help='Re-enable bundled-skill seeding (undo opt-out)',
      description='Remove the .no-bundled-skills marker so bundled skills are seeded again on the next `hermes update`. Pass --sync to re-seed now.',
      arguments=(
        A('--sync', action='store_true', help='Re-seed bundled skills immediately instead of waiting for update'),
    )),
    C(('skills', 'repair-official'),
      help='Backfill or restore official optional skills from repo source',
      description="Repair official optional skill provenance. By default, only backfills hub metadata for exact matches. Pass --restore to replace missing or mutated active copies from optional-skills/, moving existing copies to a restore backup first. Use name 'all' to repair every optional skill.",
      arguments=(
        A('name', help="Official optional skill folder/frontmatter name, or 'all'"),
        A('--restore', action='store_true', help='Restore from official optional source, backing up existing matching copies'),
        A('--yes', '-y', action='store_true', help='Skip confirmation prompt when using --restore'),
    )),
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
      arguments=(
        A('output', help='Output JSON file path (use - for stdout)'),
    )),
    C(('skills', 'snapshot', 'import'),
      help='Import and install skills from a file',
      arguments=(
        A('input', help='Input JSON file path'),
        A('--force', action='store_true', help='Force install despite caution verdict'),
    )),
    C(('skills', 'tap'),
      help='Manage skill sources',
      arguments=(
        S(dest='tap_action'),
    )),
    C(('skills', 'tap', 'list'),
      help='List configured taps'),
    C(('skills', 'tap', 'add'),
      help='Add a GitHub repo as skill source',
      arguments=(
        A('repo', help='GitHub repo (e.g. owner/repo)'),
    )),
    C(('skills', 'tap', 'remove'),
      help='Remove a tap',
      arguments=(
        A('name', help='Tap name to remove'),
    )),
    C(('skills', 'config'),
      help='Interactive skill configuration — enable/disable individual skills'),
)
