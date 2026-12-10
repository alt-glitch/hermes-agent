"""`hermes curator` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('curator',),
      help='Background skill maintenance (curator) — status, run, pause, pin',
      description='The curator is an auxiliary-model background task that periodically reviews agent-created skills, prunes stale ones, consolidates overlaps, and archives obsolete skills. Bundled and hub-installed skills are never touched. Archives are recoverable; auto-deletion never happens.',
      arguments=(
        S(dest='curator_command'),
    )),
    C(('curator', 'status'),
      help='Show curator status and skill stats'),
    C(('curator', 'usage'),
      help='Show usage telemetry for ALL skills (built-in, hub, agent, plugin) with provenance',
      arguments=(
        A('--sort', default='activity', choices=('activity', 'recent', 'name'), help='Sort order: activity (most-used first, default), recent (most-recently-active first), or name (alphabetical)'),
        A('--provenance', choices=('agent', 'bundled', 'hub', 'external', 'plugin'), help='Only show skills of this origin'),
        A('--json', action='store_true', help='Emit the full report as JSON instead of a table'),
    )),
    C(('curator', 'run'),
      help='Trigger a curator review now',
      arguments=(
        A('--sync', '--synchronous', action='store_true', help='Wait for the LLM review pass to finish (default for manual runs)', dest='synchronous'),
        A('--background', action='store_true', help='Start the LLM review pass in a background thread and return immediately'),
        A('--dry-run', action='store_true', help='Report only — no state changes, no archives, no consolidation (use this to preview what curator would do)'),
        A('--consolidate', action='store_true', help='Force the LLM umbrella-building consolidation pass on for this run, overriding the config default (off). Without this flag the run is prune-only unless `curator.consolidate: true` is set.'),
    )),
    C(('curator', 'pause'),
      help='Pause the curator until resumed'),
    C(('curator', 'resume'),
      help='Resume a paused curator'),
    C(('curator', 'pin'),
      help='Pin a skill so the curator never auto-transitions it',
      arguments=(
        A('skill', help='Skill name'),
    )),
    C(('curator', 'unpin'),
      help='Unpin a skill',
      arguments=(
        A('skill', help='Skill name'),
    )),
    C(('curator', 'lock'),
      help='Lock a skill so the agent cannot change it (skill_manage, write_file, patch and terminal refuse; it stays readable and auto-loadable; your own edits are unaffected)',
      arguments=(
        A('skill', help='Skill name'),
    )),
    C(('curator', 'unlock'),
      help='Lift a content lock',
      arguments=(
        A('skill', help='Skill name'),
    )),
    C(('curator', 'list-unmanaged'),
      help='List curation-eligible skills with no provenance marker'),
    C(('curator', 'adopt'),
      help='Hand unmanaged skills to the curator (provenance is a user declaration)',
      arguments=(
        A('skill', nargs='*', help='Skill name(s) to adopt. Omit when using --all-unmanaged.'),
        A('--all-unmanaged', action='store_true', help='Adopt every curation-eligible skill that has no provenance marker'),
        A('--dry-run', action='store_true', help='List what would be adopted without writing anything'),
        A('--yes', action='store_true', help='Skip the confirmation prompt for --all-unmanaged'),
    )),
    C(('curator', 'restore'),
      help='Restore an archived skill',
      arguments=(
        A('skill', help='Skill name'),
    )),
    C(('curator', 'list-archived'),
      help='List archived skills'),
    C(('curator', 'archive'),
      help='Manually archive a skill (move to .archive/, excluded from prompt)',
      arguments=(
        A('skill', help='Skill name'),
    )),
    C(('curator', 'prune'),
      help='Bulk-archive curator-managed skills idle for >= N days (default: curator.archive_after_days)',
      arguments=(
        A('--days', type=int, help='Archive skills idle for at least N days (default: curator.archive_after_days, 30)'),
        A('-y', '--yes', action='store_true', help='Skip the confirmation prompt'),
        A('--dry-run', action='store_true', help='Show what would be archived without doing it'),
    )),
    C(('curator', 'backup'),
      help='Take a manual tar.gz snapshot of ~/.hermes/skills/ (curator also does this automatically before every real run)',
      arguments=(
        A('--reason', help="Free-text label stored in manifest.json (default: 'manual')"),
    )),
    C(('curator', 'rollback'),
      help='Restore ~/.hermes/skills/ from a curator snapshot, or a single mutation by ledger entry id (see `hermes curator ledger`)',
      arguments=(
        A('entry_id', nargs='?', help='Ledger entry id for single-mutation rollback (from `hermes curator ledger`). Omit for whole-tree snapshot rollback.'),
        A('--list', action='store_true', help='List available snapshots and exit without restoring'),
        A('--id', help='Snapshot id to restore (see `--list`); default: newest', dest='backup_id'),
        A('-y', '--yes', action='store_true', help='Skip confirmation prompt'),
    )),
    C(('curator', 'ledger'),
      help='List the per-mutation skill audit ledger (all actors: curator/agent/user)',
      arguments=(
        A('--skill', help='Only show entries for this skill'),
        A('--limit', default=20, type=int, help='Max entries to show (default: 20)'),
        A('--compact', action='store_true', help='Rewrite the ledger dropping unchanged paths from every entry (ids and rollback preserved)'),
    )),
    C(('curator', 'purge'),
      help='Delete archived skills older than curator.archive_ttl_days (explicit only — never automatic; recorded in the ledger)',
      arguments=(
        A('--days', type=int, help='Override curator.archive_ttl_days for this invocation'),
        A('--dry-run', action='store_true', help='Show what would be purged without deleting'),
        A('-y', '--yes', action='store_true', help='Skip the confirmation prompt'),
    )),
)
