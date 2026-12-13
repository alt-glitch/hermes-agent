"""`hermes sessions`: its command paths, in the order its help lists them."""

from typing import Annotated, Literal

from hermes.cli.spec import A, Args, C, S, handlers


class SessionsList(Args):
    source: Annotated[str | None, A('--source', help='Filter by source (cli, telegram, discord, etc.)')]
    all: Annotated[bool, A('--all', action='store_true', help='Show every source (cron, webhook, push, kanban, tool, one-shot) and sessions with no messages')]
    limit: Annotated[int, A('--limit', default=20, type=int, help='Max sessions to show')]
    workspace: Annotated[str | None, A('--workspace', help='Only sessions in one workspace: a git repo root or project dir (matched by path substring or basename).', metavar='NEEDLE')]


class SessionsImport(Args):
    from_source: Annotated[Literal["claude", "codex"] | None, A('--from', choices=['claude', 'codex'], help='Which tool to import from (default: pick across both)', dest='from_source')]
    path: Annotated[str | None, A('path', nargs='?', help='Path to a specific session JSONL file (skips the picker)')]


class SessionsExport(Args):
    output: Annotated[str | None, A('output', nargs='?', help='Where to write. jsonl/html/trace: a file path, or a directory (existing, or ending in /) to write a default-named file into; - for stdout (jsonl/trace only; jsonl requires OUTPUT). md/qmd: a directory, one file per session (default: <hermes home>/session-exports)', metavar='OUTPUT')]
    format: Annotated[str, A('--format', default='jsonl', choices=['jsonl', 'md', 'qmd', 'html', 'trace'], help="Export format (default: jsonl). 'trace' emits Claude Code JSONL for the Hugging Face Agent Trace Viewer")]
    upload: Annotated[bool, A('--upload', action='store_true', help='trace only: upload to your Hugging Face traces dataset instead of writing a local file (needs HF_TOKEN)')]
    public: Annotated[bool, A('--public', action='store_true', help='trace --upload only: create/update a public dataset instead of private')]
    no_redact: Annotated[bool, A('--no-redact', action='store_true', help='trace only: skip the forced secret redaction; only use after manual review')]
    only: Annotated[str | None, A('--only', choices=['user-prompts'], help='Export only a filtered view (user-prompts: one prompt record per line for jsonl, headed sections for md)')]
    session_id: Annotated[str | None, A('--session-id', help='Session ID or unique prefix to export')]
    older_than: Annotated[str | None, A('--older-than', help="Only export sessions older than AGE (duration like '5h'/'2d', bare number of days, or an ISO timestamp). Filtered exports include pinned and archived sessions, so they back up everything a matching prune could delete", metavar='AGE')]
    newer_than: Annotated[str | None, A('--newer-than', help="Only match sessions active within the last AGE (e.g. '5h', '2d') or after an ISO timestamp", metavar='AGE')]
    before: Annotated[str | None, A('--before', help="Only match sessions started before TIME (duration ago like '5h', or ISO timestamp like '2026-07-05 14:30')", metavar='TIME')]
    after: Annotated[str | None, A('--after', help="Only match sessions started at/after TIME (duration ago like '5h', or ISO timestamp)", metavar='TIME')]
    source: Annotated[str | None, A('--source', help='Only match sessions from this source')]
    title: Annotated[str | None, A('--title', help='Only match sessions whose title contains this substring')]
    end_reason: Annotated[str | None, A('--end-reason', help='Only match sessions with this end reason')]
    cwd: Annotated[str | None, A('--cwd', help='Only match sessions whose working directory is under this path')]
    min_messages: Annotated[int | None, A('--min-messages', type=int, help='Only match sessions with >= N messages')]
    max_messages: Annotated[int | None, A('--max-messages', type=int, help='Only match sessions with <= N messages')]
    model: Annotated[str | None, A('--model', help="Only match sessions whose model name contains this substring (e.g. 'sonnet', 'gpt-5', 'hermes')")]
    provider: Annotated[str | None, A('--provider', help='Only match sessions billed through this provider (e.g. openrouter, anthropic, nous)')]
    user: Annotated[str | None, A('--user', help='Only match sessions from this user ID')]
    chat_id: Annotated[str | None, A('--chat-id', help='Only match sessions from this chat/channel ID')]
    chat_type: Annotated[str | None, A('--chat-type', help='Only match sessions with this chat type (e.g. dm, group)')]
    branch: Annotated[str | None, A('--branch', help='Only match sessions whose git branch contains this substring')]
    min_tokens: Annotated[int | None, A('--min-tokens', type=int, help='Only match sessions with >= N total tokens (input+output)')]
    max_tokens: Annotated[int | None, A('--max-tokens', type=int, help='Only match sessions with <= N total tokens (input+output)')]
    min_cost: Annotated[float | None, A('--min-cost', type=float, help='Only match sessions costing >= N USD (actual or estimated)')]
    max_cost: Annotated[float | None, A('--max-cost', type=float, help='Only match sessions costing <= N USD (actual or estimated)')]
    min_tool_calls: Annotated[int | None, A('--min-tool-calls', type=int, help='Only match sessions with >= N tool calls')]
    max_tool_calls: Annotated[int | None, A('--max-tool-calls', type=int, help='Only match sessions with <= N tool calls')]
    dry_run: Annotated[bool, A('--dry-run', action='store_true', help='List matching sessions without changing anything')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip confirmation')]
    redact: Annotated[bool, A('--redact', action='store_true', help='Redact secrets (API keys, tokens, credentials) from exported content')]
    lineage: Annotated[str, A('--lineage', default='single', choices=['single', 'logical'], help='md/qmd only: export one row or its compression lineage')]
    delete_after_verified: Annotated[bool, A('--delete-after-verified', action='store_true', help='md/qmd only: after verified single-session export, delete that session (needs --yes)')]
    force: Annotated[bool, A('--force', action='store_true', help='md/qmd only: overwrite an existing export file')]


class SessionsDelete(Args):
    session_id: Annotated[str, A('session_id', help='Session ID to delete')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip confirmation')]


class SessionsRename(Args):
    session_id: Annotated[str, A('session_id', help='Session ID to rename')]
    title: Annotated[list[str], A('title', nargs='+', help='New title for the session')]


class SessionsPin(Args):
    session_ids: Annotated[list[str], A('session_ids', nargs='+', help='Session ID(s) or unique prefix(es) to pin')]


class SessionsUnpin(Args):
    session_ids: Annotated[list[str], A('session_ids', nargs='+', help='Session ID(s) or unique prefix(es) to unpin')]


class SessionsPinned(Args):
    json: Annotated[bool, A('--json', action='store_true', help='Emit machine-readable JSON (for backup/restore scripting)')]


class SessionsPrune(Args):
    older_than: Annotated[str | None, A('--older-than', help="Delete sessions older than AGE — days if bare number, or a duration like '5h'/'2d'/'1w', or an ISO timestamp (bare prune with no filters defaults to 90 days; any filter matches all ages)", metavar='AGE')]
    newer_than: Annotated[str | None, A('--newer-than', help="Only match sessions active within the last AGE (e.g. '5h', '2d') or after an ISO timestamp", metavar='AGE')]
    before: Annotated[str | None, A('--before', help="Only match sessions started before TIME (duration ago like '5h', or ISO timestamp like '2026-07-05 14:30')", metavar='TIME')]
    after: Annotated[str | None, A('--after', help="Only match sessions started at/after TIME (duration ago like '5h', or ISO timestamp)", metavar='TIME')]
    source: Annotated[str | None, A('--source', help='Only match sessions from this source')]
    title: Annotated[str | None, A('--title', help='Only match sessions whose title contains this substring')]
    end_reason: Annotated[str | None, A('--end-reason', help='Only match sessions with this end reason')]
    cwd: Annotated[str | None, A('--cwd', help='Only match sessions whose working directory is under this path')]
    min_messages: Annotated[int | None, A('--min-messages', type=int, help='Only match sessions with >= N messages')]
    max_messages: Annotated[int | None, A('--max-messages', type=int, help='Only match sessions with <= N messages')]
    model: Annotated[str | None, A('--model', help="Only match sessions whose model name contains this substring (e.g. 'sonnet', 'gpt-5', 'hermes')")]
    provider: Annotated[str | None, A('--provider', help='Only match sessions billed through this provider (e.g. openrouter, anthropic, nous)')]
    user: Annotated[str | None, A('--user', help='Only match sessions from this user ID')]
    chat_id: Annotated[str | None, A('--chat-id', help='Only match sessions from this chat/channel ID')]
    chat_type: Annotated[str | None, A('--chat-type', help='Only match sessions with this chat type (e.g. dm, group)')]
    branch: Annotated[str | None, A('--branch', help='Only match sessions whose git branch contains this substring')]
    min_tokens: Annotated[int | None, A('--min-tokens', type=int, help='Only match sessions with >= N total tokens (input+output)')]
    max_tokens: Annotated[int | None, A('--max-tokens', type=int, help='Only match sessions with <= N total tokens (input+output)')]
    min_cost: Annotated[float | None, A('--min-cost', type=float, help='Only match sessions costing >= N USD (actual or estimated)')]
    max_cost: Annotated[float | None, A('--max-cost', type=float, help='Only match sessions costing <= N USD (actual or estimated)')]
    min_tool_calls: Annotated[int | None, A('--min-tool-calls', type=int, help='Only match sessions with >= N tool calls')]
    max_tool_calls: Annotated[int | None, A('--max-tool-calls', type=int, help='Only match sessions with <= N tool calls')]
    dry_run: Annotated[bool, A('--dry-run', action='store_true', help='List matching sessions without changing anything')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip confirmation')]
    include_archived: Annotated[bool, A('--include-archived', action='store_true', help='Also delete archived sessions (excluded by default)')]
    include_pinned: Annotated[bool, A('--include-pinned', action='store_true', help='Also delete pinned sessions (excluded by default — pin is a keep flag)')]
    never_active: Annotated[bool, A('--never-active', action='store_true', help='Instead of ended sessions, delete keyed gateway rows that were opened and never used (no messages, tokens, tool calls or title) and are older than AGE (default 30 days). Ordinary prune can never reach these — it only ever selects ended sessions')]
    force: Annotated[bool, A('--force', action='store_true', help='With no gateway running: run even while another Hermes process (Desktop, dashboard, cron) holds state.db — rewriting the store under a live writer can leave every agent refusing turns until all writers are stopped. With the gateway running, prune always goes through it')]


class SessionsArchive(Args):
    older_than: Annotated[str | None, A('--older-than', help="Only archive sessions older than AGE (duration like '5h'/'2d', bare number of days, or ISO timestamp)", metavar='AGE')]
    newer_than: Annotated[str | None, A('--newer-than', help="Only match sessions active within the last AGE (e.g. '5h', '2d') or after an ISO timestamp", metavar='AGE')]
    before: Annotated[str | None, A('--before', help="Only match sessions started before TIME (duration ago like '5h', or ISO timestamp like '2026-07-05 14:30')", metavar='TIME')]
    after: Annotated[str | None, A('--after', help="Only match sessions started at/after TIME (duration ago like '5h', or ISO timestamp)", metavar='TIME')]
    source: Annotated[str | None, A('--source', help='Only match sessions from this source')]
    title: Annotated[str | None, A('--title', help='Only match sessions whose title contains this substring')]
    end_reason: Annotated[str | None, A('--end-reason', help='Only match sessions with this end reason')]
    cwd: Annotated[str | None, A('--cwd', help='Only match sessions whose working directory is under this path')]
    min_messages: Annotated[int | None, A('--min-messages', type=int, help='Only match sessions with >= N messages')]
    max_messages: Annotated[int | None, A('--max-messages', type=int, help='Only match sessions with <= N messages')]
    model: Annotated[str | None, A('--model', help="Only match sessions whose model name contains this substring (e.g. 'sonnet', 'gpt-5', 'hermes')")]
    provider: Annotated[str | None, A('--provider', help='Only match sessions billed through this provider (e.g. openrouter, anthropic, nous)')]
    user: Annotated[str | None, A('--user', help='Only match sessions from this user ID')]
    chat_id: Annotated[str | None, A('--chat-id', help='Only match sessions from this chat/channel ID')]
    chat_type: Annotated[str | None, A('--chat-type', help='Only match sessions with this chat type (e.g. dm, group)')]
    branch: Annotated[str | None, A('--branch', help='Only match sessions whose git branch contains this substring')]
    min_tokens: Annotated[int | None, A('--min-tokens', type=int, help='Only match sessions with >= N total tokens (input+output)')]
    max_tokens: Annotated[int | None, A('--max-tokens', type=int, help='Only match sessions with <= N total tokens (input+output)')]
    min_cost: Annotated[float | None, A('--min-cost', type=float, help='Only match sessions costing >= N USD (actual or estimated)')]
    max_cost: Annotated[float | None, A('--max-cost', type=float, help='Only match sessions costing <= N USD (actual or estimated)')]
    min_tool_calls: Annotated[int | None, A('--min-tool-calls', type=int, help='Only match sessions with >= N tool calls')]
    max_tool_calls: Annotated[int | None, A('--max-tool-calls', type=int, help='Only match sessions with <= N tool calls')]
    dry_run: Annotated[bool, A('--dry-run', action='store_true', help='List matching sessions without changing anything')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip confirmation')]
    include_open: Annotated[bool, A('--include-open', action='store_true', help='Also archive never-ended sessions, e.g. Desktop chats')]


class SessionsOptimize(Args):
    force: Annotated[bool, A('--force', action='store_true', help='Run even while another Hermes process (gateway, Desktop, dashboard, cron) holds state.db — rewriting the store under a live writer can leave every agent refusing turns until all writers are stopped')]


class SessionsCleanMarkers(Args):
    dry_run: Annotated[bool, A('--dry-run', action='store_true', help='Report the affected row count without writing')]
    no_backup: Annotated[bool, A('--no-backup', action='store_true', help='Skip the timestamped state.db backup taken before writing (not recommended)')]


class SessionsOptimizeStorage(Args):
    no_vacuum: Annotated[bool, A('--no-vacuum', action='store_true', help="Skip the final VACUUM (index is rebuilt but freed pages aren't returned to the OS until a later VACUUM)")]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip the disk-space confirmation prompt')]
    force: Annotated[bool, A('--force', action='store_true', help='Run even while another Hermes process (gateway, Desktop, dashboard, cron) holds state.db — rewriting the store under a live writer can leave every agent refusing turns until all writers are stopped; the rebuild then paces itself so that process stays responsive (much slower)')]


class SessionsRecover(Args):
    source: Annotated[str, A('--source', required=True, help='Source state.db or preserved backup to inspect/recover')]
    output: Annotated[str | None, A('--output', help='New recovery database path (required unless --inspect-only)')]
    inspect_only: Annotated[bool, A('--inspect-only', action='store_true', help='Only report canonical table readability; do not create an output database')]
    work_dir: Annotated[str | None, A('--work-dir', help='Existing directory for the disposable source copy (defaults beside the output)')]
    chunk_size: Annotated[int, A('--chunk-size', default=1000, type=int, help='Rows committed per recovery batch (default: 1000)')]
    allow_partial: Annotated[bool, A('--allow-partial', action='store_true', help='Best-effort salvage across damaged row ranges; the output remains separate and every skipped range is recorded')]
    report: Annotated[str | None, A('--report', help='JSON report path (defaults to <output>.recovery.json)')]


class SessionsRefreshPrompts(Args):
    session: Annotated[str | None, A('--session', help='Refresh only this session (id or unique prefix)', metavar='SESSION_ID')]
    json: Annotated[bool, A('--json', action='store_true', help='Machine-readable output')]


class SessionsDiscard(Args):
    session: Annotated[str, A('session', help='Session ID or title')]
    admission: Annotated[list[str] | None, A('--admission', action='append', help='Discard only this unknown admission (repeatable; default: every unknown admission)', metavar='ID')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Do not ask for confirmation (required when stdin is not a TTY)')]


class SessionsAdopt(Args):
    dry_run: Annotated[bool, A('--dry-run', action='store_true', help='Only count what would be adopted')]


class SessionsRetitleSkills(Args):
    apply: Annotated[bool, A('--apply', action='store_true', help='Write the new titles (default: dry run)')]
    limit: Annotated[int, A('--limit', default=200, type=int, help='Maximum sessions to examine (default: 200)')]


class SessionsRepairRouting(Args):
    apply: Annotated[bool, A('--apply', action='store_true', help='Perform the adoptions (default: report only)')]
    max_gap_seconds: Annotated[float | None, A('--max-gap-seconds', type=float, help="Window between a keyed predecessor's last activity and an orphan's start for them to count as the same conversation (default: 900)")]


class SessionsRepairProfiles(Args):
    apply: Annotated[bool, A('--apply', action='store_true', help='Perform the repairs (default: report only)')]
    json: Annotated[bool, A('--json', action='store_true', help='Machine-readable report')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip the confirmation prompt')]
    legacy_main: Annotated[Literal['report', 'rekey', 'move'], A('--legacy-main', default='report', choices=('report', 'rekey', 'move'), help="What to do with agent:main rows found inside a named profile's store: 'rekey' them to that profile (a standalone gateway's own history, e.g. after multiplexing was switched on), 'move' them to the default store (a default chat that leaked in), or 'report' (default) — the rows themselves cannot tell the two cases apart")]


class SessionsRepairPrompts(Args):
    apply: Annotated[bool, A('--apply', action='store_true', help='Clear the verified prompts (default: report only)')]
    json: Annotated[bool, A('--json', action='store_true', help='Machine-readable output; with --apply, apply without an interactive confirmation')]
    session_id: Annotated[str | None, A('session_id', nargs='?', help='Destructive override: clear this session even when its stored prompt is healthy')]


class SessionsRepair(Args):
    check_only: Annotated[bool, A('--check-only', action='store_true', help='Only report whether the database opens cleanly; do not modify it')]
    no_backup: Annotated[bool, A('--no-backup', action='store_true', help='Skip the timestamped backup copy (not recommended)')]


class SessionsSetJournalMode(Args):
    mode: Annotated[Literal["delete", "wal"], A('mode', choices=('delete', 'wal'), help='Target journal mode')]
    db: Annotated[str | None, A('--db', help="Convert another Hermes SQLite store (e.g. kanban.db) instead of the profile's state.db", metavar='PATH')]
    force: Annotated[bool, A('--force', action='store_true', help='Proceed when the holder scan itself fails (cannot prove the store is quiet) after stopping every Hermes process yourself; a process the scan does find is still refused')]


class SessionsBrowse(Args):
    source: Annotated[str | None, A('--source', help='Filter by source (cli, telegram, discord, etc.)')]
    limit: Annotated[int, A('--limit', default=500, type=int, help='Max sessions to load (default: 500)')]
    all: Annotated[bool, A('--all', action='store_true', help='Show every source (cron, webhook, push, kanban, tool, one-shot) and sessions with no messages')]


_maintenance = handlers('hermes.cli.commands.sessions.maintenance')
_sessions = handlers('hermes.cli.commands.sessions')
_retention = handlers('hermes.cli.commands.sessions.retention')
_browse = handlers('hermes.cli.commands.sessions.browse')
_gateway = handlers('hermes.cli.commands.sessions.gateway_verbs')
_profiles_repair = handlers('hermes.cli.commands.sessions.profiles_repair')

NODES = (
    C(('sessions',),
      config_free=True,
      handler=_sessions('main'),
      help='Manage session history (list, rename, export, prune, delete)',
      description='View and manage the SQLite session store; with no subcommand, pick a recent conversation to resume (prints the list when not on a terminal)',
      arguments=(
        S(dest='sessions_action'),
    )),
    C(('sessions', 'list'),
      config_free=True,
      handler=_sessions('list_sessions'),
      help='List recent sessions',
      arguments=SessionsList),
    C(('sessions', 'export'),
      config_free=True,
      handler=_sessions('export'),
      help='Export sessions to JSONL, Markdown, or QMD',
      arguments=SessionsExport),
    C(('sessions', 'delete'),
      handler=_sessions('delete'),
      help='Delete a specific session',
      arguments=SessionsDelete),
    C(('sessions', 'prune'),
      handler=_retention('prune'),
      help='Delete old sessions (filterable by time window, source, title, ...)',
      arguments=SessionsPrune),
    C(('sessions', 'archive'),
      handler=_retention('archive'),
      help='Bulk-archive (soft-hide) sessions matching filters — no deletion',
      arguments=SessionsArchive),
    C(('sessions', 'optimize'),
      handler=_maintenance('optimize'),
      help='Reclaim disk space: merge FTS5 segments + VACUUM (no data change)',
      arguments=SessionsOptimize),
    C(('sessions', 'clean-markers'),
      handler=_maintenance('clean_markers'),
      help='Permanently clear stale tool-call marker content left by sessions from before #78148',
      description='Before the #78148 fix, a local tool-call template could persist a bare bracketed marker (e.g. "[memory]") as an assistant turn\'s content instead of real text. This is already repaired in memory on every session load, so running this is optional — it rewrites the affected rows once, in place, so long-lived sessions stop re-scanning/re-repairing the same rows on every resume. Only the content column is touched; tool_calls and every other column on the row are left untouched.',
      arguments=SessionsCleanMarkers),
    C(('sessions', 'optimize-storage'),
      handler=_maintenance('optimize_storage'),
      help='Migrate the search index to the compact v23 layout (reclaims disk on large DBs)',
      description='Rebuild the full-text search index in the compact v23 external-content layout. On large databases this reclaims a large fraction of state.db (the old layout stored duplicate copies of every message and indexed tool output). Runs foreground with progress for every phase (refusing while a gateway or other Hermes process holds state.db, pacing itself if one opens it mid-run) and VACUUMs at the end. Safe to interrupt and re-run — it resumes where it left off. No conversation data is changed; only the search index is rebuilt.',
      arguments=SessionsOptimizeStorage),
    C(('sessions', 'repair'),
      handler=_maintenance('repair'),
      help='Repair a malformed state.db schema so hidden sessions reappear',
      description="Recover a state.db whose schema is malformed (e.g. 'table messages_fts already exists'), which makes Desktop/Dashboard show no sessions. A backup is made first; sessions and messages are preserved and the FTS search index is rebuilt if needed.",
      arguments=SessionsRepair),
    C(('sessions', 'set-journal-mode'),
      handler=_maintenance('set_journal_mode'),
      help='Convert state.db between journal_mode=WAL and DELETE offline (every holder stopped)',
      description='Switch the on-disk journal mode of the session store. Hermes never live-downgrades a WAL database at startup (other processes may hold uncheckpointed commits), so `database.journal_mode: delete` cannot self-apply to an existing WAL store. Run this with the gateway, dashboard and every CLI stopped: it refuses while any process holds the file, switches the mode, and verifies the file header.',
      arguments=SessionsSetJournalMode),
    C(('sessions', 'repair-routing'),
      handler=_maintenance('repair_routing'),
      help='Re-stamp gateway sessions that lost their routing identity',
      description='Find gateway conversations stranded in session rows whose routing identity (session_key/chat_id/origin) was never written — the damage a corrupt state.db write path leaves behind (#82616). Such a row is invisible to restart recovery, so the chat resumes an older session instead. Re-stamps each orphan from the keyed predecessor it continues, and only when that predecessor is unambiguous. Reports without touching the database unless --apply is given.',
      arguments=SessionsRepairRouting),
    C(('sessions', 'repair-profiles'),
      handler=_profiles_repair('repair_profiles'),
      help='Settle session/routing state that landed under the wrong profile',
      description="Scan every profile's state.db (and the gateway's voice-mode / sessions.json files) for durable state crossed between profiles: rows whose profile_name disagrees with their session key, rows sitting in another profile's store, parent links crossing namespaces, routing rows outside the default store or for a profile that no longer exists, and Telegram topic / voice-mode entries missing their bot's profile. Reports without touching anything unless --apply is given; --apply refuses while a gateway is running, snapshots every store first, and is safe to re-run.",
      arguments=SessionsRepairProfiles),
    C(('sessions', 'repair-prompts'),
      handler=_maintenance('repair_prompts'),
      help='Report or clear stored system prompts degraded to a reduced-toolset build',
      description='Repair session rows degraded by the pre-#122822 gateway hygiene/compress bug. Automatic repair requires positive tools[] evidence; rows without a readable pin are reported as unverifiable and never changed by a scan. Clearing a prompt makes the next turn rebuild and persist healthy bytes. Reports without touching anything unless --apply is given; a session_id is an explicit destructive override and can clear even a healthy prompt.',
      arguments=SessionsRepairPrompts),
    C(('sessions', 'refresh-prompts'),
      handler=_maintenance('refresh_prompts'),
      help='Make continuing sessions rebuild their system prompt on their next turn',
      description='After updating SOUL.md, skills or context files in this profile, ask every continuing session (or one with --session) to rebuild its stored system prompt once, on its next turn, from the current sources. Conversation history and session ids are kept; each refreshed session pays one prompt-cache miss. Works while the gateway runs and across restarts. Use -p/--profile to target another profile.',
      arguments=SessionsRefreshPrompts),
    C(('sessions', 'recover'),
      handler=_maintenance('recover'),
      help='Rebuild canonical session data into a separate clean database',
      description='Offline, non-destructive recovery for a damaged state.db. The source database and its WAL/SHM/rollback-journal sidecars are copied before SQLite opens anything. Canonical rows are rebuilt into a new output database; derived search indexes are recreated and the active database is never replaced automatically.',
      arguments=SessionsRecover),
    C(('sessions', 'stats'),
      config_free=True,
      handler=_sessions('stats'),
      help='Show session store statistics'),
    C(('sessions', 'rename'),
      handler=_sessions('rename'),
      help="Set or change a session's title",
      arguments=SessionsRename),
    C(('sessions', 'discard'),
      handler=_gateway('discard'),
      help='Acknowledge turns lost in a gateway crash (unknown admissions) so the session runs again',
      description="After a gateway crash mid-turn, the lost turn is fenced 'unknown' and blocks the session: `hermes chat --resume <id> -q` exits 3 until it is acknowledged. This is the non-interactive form of `/discard <admission>`. The lost input is not replayed.",
      arguments=SessionsDiscard),
    C(('sessions', 'adopt'),
      handler=_gateway('adopt'),
      help="Bring this profile's pre-gateway chats under its gateway (run on the host)",
      description="Chats written before the gateway owned sessions become gateway sessions the first time a native client on this host opens them. This adopts them all at once, so remote clients such as the Webapp can continue them. Run it as the gateway's OS user; use `hermes -p <profile> sessions adopt` for another profile.",
      arguments=SessionsAdopt),
    C(('sessions', 'pin'),
      handler=_sessions('pin'),
      help='Pin session(s) — durable keep flag, exempt from auto-archive',
      description="Set the durable 'keep' flag on one or more sessions. Pinned sessions are exempt from the sessions.auto_archive stale sweep and always appear in listings. The same flag drives the Desktop sidebar's Pinned section — pin from either surface, both see it.",
      arguments=SessionsPin),
    C(('sessions', 'unpin'),
      handler=_sessions('unpin'),
      help='Remove the pin (durable keep flag) from session(s)',
      arguments=SessionsUnpin),
    C(('sessions', 'pinned'),
      config_free=True,
      handler=_sessions('pinned'),
      help='List pinned sessions',
      arguments=SessionsPinned),
    C(('sessions', 'retitle-skills'),
      handler=_maintenance('retitle_skills'),
      help="Re-title sessions whose auto-title came from a /skill's own text",
      description='Sessions opened with a /skill were auto-titled from the expanded message, which embeds the whole skill body — so the title describes the SKILL, not the request. This regenerates those titles from what the user actually typed. Lists what it would change unless --apply is passed.',
      arguments=SessionsRetitleSkills),
    C(('sessions', 'browse'),
      config_free=True,
      handler=_browse('main'),
      help='Interactive session picker — browse, search, and resume sessions',
      arguments=SessionsBrowse),
    C(('sessions', 'import'),
      handler='hermes.cli.commands.sessions.foreign:main',
      help='Import a Claude Code or Codex CLI session into Hermes',
      description="Pull a conversation started in Claude Code (~/.claude/projects) or Codex CLI (~/.codex/sessions) into the Hermes session store so it can be resumed with 'hermes --resume <id>'. The foreign files are only read, never modified.",
      arguments=SessionsImport),
)
