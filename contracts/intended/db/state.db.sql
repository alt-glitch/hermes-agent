-- state.db
-- user_version=0 journal_mode=wal
-- index idx_async_delegations_delivery on async_delegations
CREATE INDEX idx_async_delegations_delivery
    ON async_delegations(delivery_state, completed_at);
-- index idx_compression_locks_expires on compression_locks
CREATE INDEX idx_compression_locks_expires ON compression_locks(expires_at);
-- index idx_hosted_room_events_cursor on hosted_room_events
CREATE INDEX idx_hosted_room_events_cursor ON hosted_room_events(room_id, seq);
-- index idx_hosted_room_events_kind on hosted_room_events
CREATE INDEX idx_hosted_room_events_kind ON hosted_room_events(room_id, kind, seq);
-- index idx_messages_active_null on messages
CREATE INDEX idx_messages_active_null
    ON messages(active) WHERE active IS NULL;
-- index idx_messages_assistant_calls_by_session on messages
CREATE INDEX idx_messages_assistant_calls_by_session
    ON messages(session_id)
    WHERE role = 'assistant' AND tool_calls IS NOT NULL;
-- index idx_messages_display_backfill on messages
CREATE INDEX idx_messages_display_backfill
    ON messages(session_id) WHERE (display_order IS NULL OR display_identity IS NULL)
    AND (active = 1 OR compacted = 1);
-- index idx_messages_display_identity on messages
CREATE INDEX idx_messages_display_identity
    ON messages(session_id, display_identity, display_order)
    WHERE display_identity IS NOT NULL AND (active = 1 OR compacted = 1);
-- index idx_messages_display_page on messages
CREATE INDEX idx_messages_display_page
    ON messages(session_id, display_order, active DESC, id DESC)
    WHERE active = 1 OR compacted = 1;
-- index idx_messages_platform_msg_id on messages
CREATE INDEX idx_messages_platform_msg_id ON messages(session_id, platform_message_id) WHERE platform_message_id IS NOT NULL;
-- index idx_messages_session on messages
CREATE INDEX idx_messages_session ON messages(session_id, timestamp);
-- index idx_messages_session_active on messages
CREATE INDEX idx_messages_session_active
    ON messages(session_id, active, timestamp);
-- index idx_messages_session_id on messages
CREATE INDEX idx_messages_session_id ON messages(session_id, id);
-- index idx_messages_session_uid on messages
CREATE INDEX idx_messages_session_uid
    ON messages(session_id, message_uid) WHERE active = 1;
-- index idx_session_admissions_cron_request on session_admissions
CREATE INDEX idx_session_admissions_cron_request
    ON session_admissions(principal_id, request_id, target_session_id) WHERE principal_id = 'cron-owner';
-- index idx_session_model_usage_model on session_model_usage
CREATE INDEX idx_session_model_usage_model ON session_model_usage(model);
-- index idx_session_model_usage_session on session_model_usage
CREATE INDEX idx_session_model_usage_session ON session_model_usage(session_id);
-- index idx_session_turn_leases_expires on session_turn_leases
CREATE INDEX idx_session_turn_leases_expires ON session_turn_leases(expires_at);
-- index idx_sessions_effective_activity on sessions
CREATE INDEX idx_sessions_effective_activity
    ON sessions(COALESCE(last_activity_at, started_at) DESC, started_at DESC);
-- index idx_sessions_gateway_peer on sessions
CREATE INDEX idx_sessions_gateway_peer
    ON sessions(source, user_id, chat_id, chat_type, thread_id, started_at DESC);
-- index idx_sessions_handoff_state on sessions
CREATE INDEX idx_sessions_handoff_state
    ON sessions(handoff_state, started_at);
-- index idx_sessions_lineage_activity on sessions
CREATE INDEX idx_sessions_lineage_activity
    ON sessions(lineage_activity_at DESC, started_at DESC, id DESC) WHERE lineage_root_id = id;
-- index idx_sessions_lineage_root on sessions
CREATE INDEX idx_sessions_lineage_root ON sessions(lineage_root_id);
-- index idx_sessions_local_created_started on sessions
CREATE INDEX idx_sessions_local_created_started
    ON sessions(created_source, started_at DESC)
    WHERE source = 'local';
-- index idx_sessions_model_config_key_live on sessions
CREATE INDEX idx_sessions_model_config_key_live
    ON sessions(started_at DESC)
    WHERE json_extract((CASE WHEN json_valid(model_config) THEN model_config ELSE json_object() END), '$.cron_inbox') IS NOT NULL
      AND COALESCE(end_reason, '') != 'compression';
-- index idx_sessions_parent on sessions
CREATE INDEX idx_sessions_parent ON sessions(parent_session_id);
-- index idx_sessions_project_id on sessions
CREATE INDEX idx_sessions_project_id
    ON sessions(project_id)
    WHERE project_id IS NOT NULL;
-- index idx_sessions_session_key on sessions
CREATE INDEX idx_sessions_session_key
    ON sessions(session_key, started_at DESC);
-- index idx_sessions_source on sessions
CREATE INDEX idx_sessions_source ON sessions(source);
-- index idx_sessions_source_id on sessions
CREATE INDEX idx_sessions_source_id ON sessions(source, id);
-- index idx_sessions_started on sessions
CREATE INDEX idx_sessions_started ON sessions(started_at DESC);
-- index idx_sessions_system_prompt_hash on sessions
CREATE INDEX idx_sessions_system_prompt_hash
    ON sessions(system_prompt_hash);
-- index idx_sessions_title_unique on sessions
CREATE UNIQUE INDEX idx_sessions_title_unique ON sessions(title) WHERE title IS NOT NULL;
-- index idx_sessions_tool_names on sessions
CREATE INDEX idx_sessions_tool_names
    ON sessions(tool_names);
-- index idx_state_meta_local_lineage on state_meta
CREATE INDEX idx_state_meta_local_lineage ON state_meta((CASE WHEN key GLOB 'gateway.local_policy.v1:*' AND json_valid(value) THEN json_array_length(value, '$.lineage') END))
;
-- index idx_state_meta_local_policy_target on state_meta
CREATE INDEX idx_state_meta_local_policy_target
    ON state_meta(key, (CASE WHEN json_valid(value) THEN json_extract(value, '$.entry.session_id') END))
    WHERE key GLOB 'gateway.local_policy.v1:*'
;
-- index idx_state_meta_local_target on state_meta
CREATE INDEX idx_state_meta_local_target ON state_meta (
    CAST(CASE WHEN json_valid(value) THEN json_extract(value, '$.entry.session_id') END AS TEXT)
) WHERE key GLOB 'gateway.local_policy.v1:*'
;
-- index idx_worker_executions_session_status on worker_executions
CREATE INDEX idx_worker_executions_session_status
    ON worker_executions(session_id, status);
-- index session_admissions_pending on session_admissions
CREATE INDEX session_admissions_pending
    ON session_admissions(target_session_id, status, seq);
-- table async_delegations on async_delegations
CREATE TABLE async_delegations (
    delegation_id TEXT PRIMARY KEY,
    origin_session TEXT NOT NULL,
    origin_ui_session_id TEXT NOT NULL DEFAULT '',
    parent_session_id TEXT,
    state TEXT NOT NULL,
    dispatched_at REAL NOT NULL,
    completed_at REAL,
    updated_at REAL NOT NULL,
    event_json TEXT,
    result_json TEXT,
    delivery_state TEXT NOT NULL DEFAULT 'pending',
    delivery_attempts INTEGER NOT NULL DEFAULT 0,
    delivered_at REAL,
    owner_pid INTEGER,
    owner_started_at INTEGER,
    task_json TEXT,
    -- Owner-side execution fence (unified runtime).
    owner_execution_id TEXT,
    delivery_claim TEXT,
    delivery_claimed_at REAL,
    -- Mirrors the delegation tool's own CREATE TABLE (tools/async_delegation.py
    -- _initialize_schema). Keeping the canonical fresh-install shape identical
    -- to the tool's avoids a silent schema drift: the tool's lazy
    -- ALTER TABLE ADD COLUMN used to be the only source of this column, so two
    -- databases at the same schema_version had different
    -- async_delegations shapes depending on whether the delegation tool had
    -- ever run, breaking rebuild/replay pipelines that reconstruct state.db
    -- from the canonical schema (#94691).
    origin_session_id TEXT NOT NULL DEFAULT ''
);
-- table compression_locks on compression_locks
CREATE TABLE compression_locks (
    session_id TEXT PRIMARY KEY,
    holder TEXT NOT NULL,
    acquired_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
-- table conversation_generations on conversation_generations
CREATE TABLE conversation_generations (
    source TEXT NOT NULL,
    session_key TEXT NOT NULL,
    generation INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source, session_key)
);
-- table delivery_obligations on delivery_obligations
CREATE TABLE delivery_obligations (
            obligation_id TEXT PRIMARY KEY,
            session_key TEXT NOT NULL,
            platform TEXT NOT NULL,
            chat_id TEXT NOT NULL,
            thread_id TEXT,
            content TEXT NOT NULL,
            state TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            owner_pid INTEGER,
            owner_started_at INTEGER,
            last_error TEXT,
            adapter_profile TEXT
        );
-- table gateway_heartbeats on gateway_heartbeats
CREATE TABLE gateway_heartbeats (
    backend_id TEXT PRIMARY KEY,
    pid INTEGER NOT NULL,
    started_at REAL NOT NULL,
    last_heartbeat REAL NOT NULL,
    profile TEXT NOT NULL DEFAULT '',
    host TEXT NOT NULL DEFAULT ''
);
-- table gateway_hygiene_state on gateway_hygiene_state
CREATE TABLE gateway_hygiene_state (
    session_key TEXT PRIMARY KEY,
    failure_streak INTEGER NOT NULL DEFAULT 0
);
-- table gateway_routing on gateway_routing
CREATE TABLE gateway_routing (
    scope TEXT NOT NULL DEFAULT '',
    session_key TEXT NOT NULL,
    entry_json TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (scope, session_key)
);
-- table hosted_room_events on hosted_room_events
CREATE TABLE hosted_room_events (
            room_id TEXT NOT NULL,
            seq INTEGER NOT NULL CHECK (seq >= 1),
            event_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            actor_json TEXT NOT NULL,
            authority_epoch INTEGER CHECK (authority_epoch IS NULL OR authority_epoch >= 1),
            payload_json TEXT NOT NULL,
            created_at REAL NOT NULL,
            PRIMARY KEY (room_id, seq),
            UNIQUE (room_id, event_id),
            FOREIGN KEY (room_id) REFERENCES hosted_rooms(room_id)
        );
-- table hosted_room_links on hosted_room_links
CREATE TABLE hosted_room_links (
            room_id TEXT NOT NULL,
            member_id TEXT NOT NULL,
            target_url TEXT NOT NULL,
            target_profile TEXT NOT NULL,
            grant TEXT NOT NULL,
            catalog_json TEXT NOT NULL,
            cancellation_scope_id TEXT NOT NULL,
            trace_id TEXT NOT NULL,
            transport_security TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'ready',
            updated_at REAL NOT NULL,
            PRIMARY KEY (room_id, member_id)
        );
-- table hosted_room_owed_revokes on hosted_room_owed_revokes
CREATE TABLE hosted_room_owed_revokes (
            room_id TEXT NOT NULL,
            member_id TEXT NOT NULL,
            grant_digest TEXT NOT NULL,
            target_url TEXT NOT NULL,
            grant TEXT NOT NULL,
            expires_at REAL NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt_at REAL NOT NULL,
            created_at REAL NOT NULL,
            held INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (room_id, member_id, grant_digest)
        );
-- table hosted_room_peer_reservations on hosted_room_peer_reservations
CREATE TABLE hosted_room_peer_reservations (
            room_id TEXT NOT NULL,
            member_id TEXT NOT NULL,
            target_profile TEXT NOT NULL,
            authority_gateway_id TEXT NOT NULL,
            authority_epoch INTEGER NOT NULL CHECK (authority_epoch >= 1),
            expires_at REAL NOT NULL,
            revoked_at REAL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (room_id, member_id, target_profile)
        );
-- table hosted_room_remote_runs on hosted_room_remote_runs
CREATE TABLE hosted_room_remote_runs (
            room_id TEXT NOT NULL,
            home_install_id TEXT NOT NULL,
            authority_gateway_id TEXT NOT NULL,
            authority_epoch INTEGER NOT NULL CHECK (authority_epoch >= 1),
            member_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            execution_generation INTEGER NOT NULL CHECK (execution_generation >= 1),
            target_install_id TEXT NOT NULL,
            target_profile TEXT NOT NULL,
            run_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (
                room_id, home_install_id, authority_gateway_id, authority_epoch,
                member_id, target_install_id, target_profile, task_id,
                execution_generation
            )
        );
-- table hosted_room_retired_ids on hosted_room_retired_ids
CREATE TABLE hosted_room_retired_ids (
            room_id TEXT PRIMARY KEY,
            retired_at REAL NOT NULL
        );
-- table hosted_room_revoked_grants on hosted_room_revoked_grants
CREATE TABLE hosted_room_revoked_grants (
            scope_key TEXT PRIMARY KEY,
            expires_at REAL NOT NULL,
            revoked_before REAL NOT NULL
        );
-- table hosted_rooms on hosted_rooms
CREATE TABLE hosted_rooms (
            room_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            members_json TEXT NOT NULL,
            authority_gateway_id TEXT NOT NULL,
            authority_epoch INTEGER NOT NULL DEFAULT 1 CHECK (authority_epoch >= 1),
            next_seq INTEGER NOT NULL DEFAULT 1 CHECK (next_seq >= 1),
            event_bytes INTEGER NOT NULL DEFAULT 0 CHECK (event_bytes >= 0),
            revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            disbanded_at REAL
        );
-- table messages on messages
CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    role TEXT NOT NULL,
    content TEXT,
    tool_call_id TEXT,
    tool_calls TEXT,
    tool_name TEXT,
    effect_disposition TEXT,
    timestamp REAL NOT NULL,
    token_count INTEGER,
    finish_reason TEXT,
    reasoning TEXT,
    reasoning_content TEXT,
    reasoning_details TEXT,
    codex_reasoning_items TEXT,
    codex_message_items TEXT,
    platform_message_id TEXT,
    observed INTEGER DEFAULT 0,
    _compressed_summary INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    compacted INTEGER NOT NULL DEFAULT 0,
    api_content TEXT,
    display_kind TEXT,
    display_metadata TEXT,
    display_identity BLOB,
    display_order INTEGER,
    message_uid TEXT,
    absorbed_message_uids TEXT,
    tool_call_uids TEXT,
    tool_call_uid TEXT
);
-- table messages_fts on messages_fts
CREATE VIRTUAL TABLE messages_fts USING fts5(
    content,
    tool_name,
    tool_calls,
    content='messages_fts_src',
    content_rowid='id'
);
-- table messages_fts_config on messages_fts_config
CREATE TABLE 'messages_fts_config'(k PRIMARY KEY, v) WITHOUT ROWID;
-- table messages_fts_data on messages_fts_data
CREATE TABLE 'messages_fts_data'(id INTEGER PRIMARY KEY, block BLOB);
-- table messages_fts_docsize on messages_fts_docsize
CREATE TABLE 'messages_fts_docsize'(id INTEGER PRIMARY KEY, sz BLOB);
-- table messages_fts_idx on messages_fts_idx
CREATE TABLE 'messages_fts_idx'(segid, term, pgno, PRIMARY KEY(segid, term)) WITHOUT ROWID;
-- table messages_fts_trigram on messages_fts_trigram
CREATE VIRTUAL TABLE messages_fts_trigram USING fts5(
    content,
    tool_name,
    content='messages_fts_trigram_src',
    content_rowid='id',
    tokenize='trigram'
);
-- table messages_fts_trigram_config on messages_fts_trigram_config
CREATE TABLE 'messages_fts_trigram_config'(k PRIMARY KEY, v) WITHOUT ROWID;
-- table messages_fts_trigram_data on messages_fts_trigram_data
CREATE TABLE 'messages_fts_trigram_data'(id INTEGER PRIMARY KEY, block BLOB);
-- table messages_fts_trigram_docsize on messages_fts_trigram_docsize
CREATE TABLE 'messages_fts_trigram_docsize'(id INTEGER PRIMARY KEY, sz BLOB);
-- table messages_fts_trigram_idx on messages_fts_trigram_idx
CREATE TABLE 'messages_fts_trigram_idx'(segid, term, pgno, PRIMARY KEY(segid, term)) WITHOUT ROWID;
-- table resumable_subagents on resumable_subagents
CREATE TABLE resumable_subagents (
    subagent_id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    stop_cause TEXT,
    owner_pid INTEGER,
    owner_started_at INTEGER,
    record_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    expires_at REAL
);
-- table runtime_epoch on runtime_epoch
CREATE TABLE runtime_epoch (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    epoch INTEGER NOT NULL CHECK (epoch > 0),
    instance_id TEXT NOT NULL
);
-- table schema_version on schema_version
CREATE TABLE schema_version (
    version INTEGER NOT NULL
);
-- table session_admissions on session_admissions
CREATE TABLE session_admissions (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id TEXT NOT NULL UNIQUE,
    request_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    target_session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE RESTRICT,
    lineage_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    payload_digest TEXT NOT NULL,
    intent TEXT NOT NULL CHECK (intent IN ('queue','steer','redirect')),
    status TEXT NOT NULL CHECK (status IN ('queued','started','unknown','terminal')),
    outcome TEXT,
    owner_epoch INTEGER,
    generation INTEGER,
    UNIQUE (principal_id, target_session_id, request_id),
    CHECK (status != 'started' OR (owner_epoch IS NOT NULL AND generation IS NOT NULL))
);
-- table session_model_usage on session_model_usage
CREATE TABLE session_model_usage (
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    billing_provider TEXT NOT NULL DEFAULT '',
    billing_base_url TEXT NOT NULL DEFAULT '',
    billing_mode TEXT NOT NULL DEFAULT '',
    task TEXT NOT NULL DEFAULT '',
    api_call_count INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd REAL NOT NULL DEFAULT 0,
    actual_cost_usd REAL NOT NULL DEFAULT 0,
    cost_status TEXT,
    cost_source TEXT,
    first_seen REAL,
    last_seen REAL,
    PRIMARY KEY (session_id, model, billing_provider, billing_base_url, billing_mode, task)
);
-- table session_turn_leases on session_turn_leases
CREATE TABLE session_turn_leases (
    conversation_id TEXT PRIMARY KEY,
    holder TEXT NOT NULL,
    acquired_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
-- table sessions on sessions
CREATE TABLE sessions (
    id TEXT PRIMARY KEY,
    runtime_revision INTEGER NOT NULL DEFAULT 0,
    runtime_generation INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    created_source TEXT,
    user_id TEXT,
    session_key TEXT,
    chat_id TEXT,
    chat_type TEXT,
    thread_id TEXT,
    display_name TEXT,
    origin_json TEXT,
    expiry_finalized INTEGER DEFAULT 0,
    model TEXT,
    model_config TEXT,
    system_prompt TEXT,
    system_prompt_hash TEXT,
    parent_session_id TEXT,
    started_at REAL NOT NULL,
    ended_at REAL,
    end_reason TEXT,
    message_count INTEGER DEFAULT 0,
    tool_call_count INTEGER DEFAULT 0,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    cache_read_tokens INTEGER DEFAULT 0,
    cache_write_tokens INTEGER DEFAULT 0,
    reasoning_tokens INTEGER DEFAULT 0,
    cwd TEXT,
    git_branch TEXT,
    git_repo_root TEXT,
    git_metadata_generation INTEGER NOT NULL DEFAULT 0,
    billing_provider TEXT,
    billing_base_url TEXT,
    billing_mode TEXT,
    estimated_cost_usd REAL,
    actual_cost_usd REAL,
    cost_status TEXT,
    cost_source TEXT,
    pricing_version TEXT,
    title TEXT,
    title_source TEXT,
    last_activity_at REAL,
    last_activity_description TEXT,
    last_activity_provenance TEXT,
    api_call_count INTEGER DEFAULT 0,
    handoff_state TEXT,
    handoff_platform TEXT,
    handoff_error TEXT,
    compression_failure_cooldown_until REAL,
    compression_failure_error TEXT,
    compression_fallback_streak INTEGER NOT NULL DEFAULT 0,
    compression_ineffective_count INTEGER NOT NULL DEFAULT 0,
    compression_recovery_deadline REAL,
    compression_overload_streak INTEGER NOT NULL DEFAULT 0,
    profile_name TEXT,
    transport_profile TEXT,
    rewind_count INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    auto_archived INTEGER NOT NULL DEFAULT 0,
    pinned INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0,
    last_read_at REAL,
    tool_names TEXT,
    transcript_revision INTEGER NOT NULL DEFAULT 0,
    prompt_cache_clock TEXT,
    project_id TEXT,
    lineage_root_id TEXT,
    lineage_activity_at REAL,
    FOREIGN KEY (parent_session_id) REFERENCES sessions(id),
    FOREIGN KEY (system_prompt_hash) REFERENCES system_prompts(hash)
);
-- table state_meta on state_meta
CREATE TABLE state_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
-- table system_prompts on system_prompts
CREATE TABLE system_prompts (
    hash TEXT PRIMARY KEY,
    prompt TEXT NOT NULL
);
-- table worker_executions on worker_executions
CREATE TABLE worker_executions (
    execution_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE RESTRICT,
    kind TEXT NOT NULL CHECK (kind IN ('cron','child','compute','kanban')),
    owner_epoch INTEGER NOT NULL,
    generation INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('registered','running','unknown','terminal')),
    adoption_digest TEXT NOT NULL,
    last_sequence INTEGER NOT NULL DEFAULT 0 CHECK (last_sequence >= 0)
);
-- table worker_receipts on worker_receipts
CREATE TABLE worker_receipts (
    execution_id TEXT NOT NULL REFERENCES worker_executions(execution_id) ON DELETE RESTRICT,
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    payload_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY (execution_id, sequence)
);
-- trigger messages_display_identity_delete on messages
CREATE TRIGGER messages_display_identity_delete
AFTER DELETE ON messages WHEN old.active = 1 OR old.compacted = 1
BEGIN
    UPDATE messages SET display_order = (
        SELECT MIN(peer.id) FROM messages AS peer
        WHERE peer.session_id = old.session_id AND (peer.active = 1 OR peer.compacted = 1)
          AND peer.display_identity = old.display_identity
    ) WHERE session_id = old.session_id AND (active = 1 OR compacted = 1)
      AND display_identity = old.display_identity;
END;
-- trigger messages_display_identity_update on messages
CREATE TRIGGER messages_display_identity_update
AFTER UPDATE OF role, content, timestamp, tool_call_id, tool_calls, tool_name,
                display_kind ON messages
WHEN new.role IS NOT old.role
  OR new.content IS NOT old.content
  OR new.timestamp IS NOT old.timestamp
  OR new.tool_call_id IS NOT old.tool_call_id
  OR new.tool_calls IS NOT old.tool_calls
  OR new.tool_name IS NOT old.tool_name
  OR new.display_kind IS NOT old.display_kind
BEGIN
    UPDATE messages SET display_identity = NULL, display_order = NULL
    WHERE id = new.id OR (
        session_id = old.session_id AND display_identity = old.display_identity
        AND (active = 1 OR compacted = 1)
    );
END;
-- trigger messages_display_order_insert on messages
CREATE TRIGGER messages_display_order_insert
AFTER INSERT ON messages WHEN new.display_order IS NULL
BEGIN
    UPDATE messages SET display_order = COALESCE((
        SELECT display_order FROM messages
        WHERE session_id = new.session_id AND id <> new.id
          AND (active = 1 OR compacted = 1)
          AND display_identity = new.display_identity AND display_order IS NOT NULL
        ORDER BY display_order LIMIT 1
    ), new.id) WHERE id = new.id;
END;
-- trigger messages_display_revision_update on messages
CREATE TRIGGER messages_display_revision_update
AFTER UPDATE OF codex_reasoning_items, codex_message_items, display_kind, display_metadata ON messages
BEGIN
    -- A reaction, a display rewrite or checkpoint pruning: a transcript poller's cursor
    -- (transcript_cursor_state) keys on these too. Its own name, so an older build's open, which
    -- recreates the trigger above with that build's column list, leaves this one in place.
    UPDATE sessions SET transcript_revision = transcript_revision + 1 WHERE id = new.session_id;
END;
-- trigger messages_display_visibility_update on messages
CREATE TRIGGER messages_display_visibility_update
AFTER UPDATE OF active, compacted ON messages
WHEN (new.active = 1 OR new.compacted = 1) <> (old.active = 1 OR old.compacted = 1)
BEGIN
    UPDATE messages SET display_order = MIN(new.id, COALESCE((
        SELECT display_order FROM messages
        WHERE session_id = new.session_id AND id <> new.id
          AND (active = 1 OR compacted = 1)
          AND display_identity = new.display_identity AND display_order IS NOT NULL
        ORDER BY display_order LIMIT 1
    ), new.id)) WHERE id = new.id
      AND (new.active = 1 OR new.compacted = 1);
    UPDATE messages SET display_order = (SELECT display_order FROM messages WHERE id = new.id)
    WHERE session_id = new.session_id AND id <> new.id AND (active = 1 OR compacted = 1)
      AND display_identity = new.display_identity
      AND (new.active = 1 OR new.compacted = 1);
    UPDATE messages SET display_order = (
        SELECT MIN(peer.id) FROM messages AS peer
        WHERE peer.session_id = old.session_id AND (peer.active = 1 OR peer.compacted = 1)
          AND peer.display_identity = old.display_identity
    ) WHERE session_id = old.session_id AND (active = 1 OR compacted = 1)
      AND display_identity = old.display_identity
      AND NOT (new.active = 1 OR new.compacted = 1);
END;
-- trigger messages_fts_delete on messages
CREATE TRIGGER messages_fts_delete AFTER DELETE ON messages
WHEN (old.id > COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta
                         WHERE key = 'fts_rebuild_high_water'), -1)
   OR old.id <= COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta
                          WHERE key = 'fts_rebuild_progress'), -1))
BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content, tool_name, tool_calls)
    VALUES (
        'delete',
        old.id,
        CASE WHEN old.role = 'tool'
         THEN substr(COALESCE(old.content, ''), 1, 8192)
         ELSE old.content END,
        old.tool_name,
        old.tool_calls
    );
END;
-- trigger messages_fts_insert on messages
CREATE TRIGGER messages_fts_insert AFTER INSERT ON messages
WHEN (new.id > COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta
                         WHERE key = 'fts_rebuild_high_water'), -1)
   OR new.id <= COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta
                          WHERE key = 'fts_rebuild_progress'), -1))
BEGIN
    INSERT INTO messages_fts(rowid, content, tool_name, tool_calls)
    VALUES (
        new.id,
        CASE WHEN new.role = 'tool'
         THEN substr(COALESCE(new.content, ''), 1, 8192)
         ELSE new.content END,
        new.tool_name,
        new.tool_calls
    );
END;
-- trigger messages_fts_trigram_delete on messages
CREATE TRIGGER messages_fts_trigram_delete AFTER DELETE ON messages
WHEN old.role <> 'tool'
   AND EXISTS (SELECT 1 FROM sessions
               WHERE id = old.session_id AND source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(model_config) THEN model_config ELSE json_object() END), '$._delegate_from') IS NULL)
   AND (old.id > COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta
                           WHERE key = 'fts_rebuild_high_water'), -1)
     OR old.id <= COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta
                            WHERE key = 'fts_rebuild_progress'), -1))
BEGIN
    INSERT INTO messages_fts_trigram(messages_fts_trigram, rowid, content, tool_name)
    VALUES ('delete', old.id, old.content, old.tool_name);
END;
-- trigger messages_fts_trigram_insert on messages
CREATE TRIGGER messages_fts_trigram_insert AFTER INSERT ON messages
WHEN new.role <> 'tool'
   AND EXISTS (SELECT 1 FROM sessions
               WHERE id = new.session_id AND source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(model_config) THEN model_config ELSE json_object() END), '$._delegate_from') IS NULL)
   AND (new.id > COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta
                           WHERE key = 'fts_rebuild_high_water'), -1)
     OR new.id <= COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta
                            WHERE key = 'fts_rebuild_progress'), -1))
BEGIN
    INSERT INTO messages_fts_trigram(rowid, content, tool_name)
    VALUES (new.id, new.content, new.tool_name);
END;
-- trigger messages_fts_trigram_move on messages
CREATE TRIGGER messages_fts_trigram_move
AFTER UPDATE OF session_id ON messages
WHEN old.session_id IS NOT new.session_id AND old.role <> 'tool'
   AND old.content IS new.content AND old.tool_name IS new.tool_name AND old.role IS new.role
   AND (old.id > COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta WHERE key = 'fts_rebuild_high_water'), -1) OR old.id <= COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta WHERE key = 'fts_rebuild_progress'), -1))
BEGIN
    INSERT INTO messages_fts_trigram(messages_fts_trigram, rowid, content, tool_name)
    SELECT 'delete', old.id, old.content, old.tool_name
    WHERE EXISTS (SELECT 1 FROM sessions WHERE id = old.session_id AND source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(model_config) THEN model_config ELSE json_object() END), '$._delegate_from') IS NULL);
    INSERT INTO messages_fts_trigram(rowid, content, tool_name)
    SELECT new.id, new.content, new.tool_name
    WHERE EXISTS (SELECT 1 FROM sessions WHERE id = new.session_id AND source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(model_config) THEN model_config ELSE json_object() END), '$._delegate_from') IS NULL);
END;
-- trigger messages_fts_trigram_update on messages
CREATE TRIGGER messages_fts_trigram_update
AFTER UPDATE OF content, tool_name, role ON messages
WHEN (old.content IS NOT new.content
    OR old.tool_name IS NOT new.tool_name
    OR old.role IS NOT new.role)
   AND (old.id > COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta
                           WHERE key = 'fts_rebuild_high_water'), -1)
     OR old.id <= COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta
                            WHERE key = 'fts_rebuild_progress'), -1))
BEGIN
    INSERT INTO messages_fts_trigram(messages_fts_trigram, rowid, content, tool_name)
    SELECT 'delete', old.id, old.content, old.tool_name
    WHERE old.role <> 'tool'
      AND EXISTS (SELECT 1 FROM sessions
                  WHERE id = old.session_id AND source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(model_config) THEN model_config ELSE json_object() END), '$._delegate_from') IS NULL);
    INSERT INTO messages_fts_trigram(rowid, content, tool_name)
    SELECT new.id, new.content, new.tool_name
    WHERE new.role <> 'tool'
      AND EXISTS (SELECT 1 FROM sessions
                  WHERE id = new.session_id AND source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(model_config) THEN model_config ELSE json_object() END), '$._delegate_from') IS NULL);
END;
-- trigger messages_fts_update on messages
CREATE TRIGGER messages_fts_update
AFTER UPDATE OF content, tool_name, tool_calls, role ON messages
WHEN (old.content IS NOT new.content
    OR old.tool_name IS NOT new.tool_name
    OR old.tool_calls IS NOT new.tool_calls
    OR old.role IS NOT new.role)
   AND (old.id > COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta
                           WHERE key = 'fts_rebuild_high_water'), -1)
     OR old.id <= COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta
                            WHERE key = 'fts_rebuild_progress'), -1))
BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content, tool_name, tool_calls)
    VALUES (
        'delete',
        old.id,
        CASE WHEN old.role = 'tool'
         THEN substr(COALESCE(old.content, ''), 1, 8192)
         ELSE old.content END,
        old.tool_name,
        old.tool_calls
    );
    INSERT INTO messages_fts(rowid, content, tool_name, tool_calls)
    VALUES (
        new.id,
        CASE WHEN new.role = 'tool'
         THEN substr(COALESCE(new.content, ''), 1, 8192)
         ELSE new.content END,
        new.tool_name,
        new.tool_calls
    );
END;
-- trigger messages_lineage_activity_delete on messages
CREATE TRIGGER messages_lineage_activity_delete AFTER DELETE ON messages
WHEN old.timestamp BETWEEN 0.0 AND 4200000000.0
BEGIN
    UPDATE sessions SET lineage_activity_at = (SELECT MAX(COALESCE((SELECT MAX(_act_v.v) FROM (SELECT _lin_m.last_activity_at AS v UNION ALL SELECT (SELECT MAX(_act_m.timestamp) FROM messages _act_m INDEXED BY idx_messages_session WHERE _act_m.session_id = _lin_m.id AND _act_m.timestamp BETWEEN 0.0 AND 4200000000.0)) _act_v WHERE _act_v.v BETWEEN 0.0 AND 4200000000.0), (SELECT _win.v FROM (SELECT _lin_m.started_at AS v) _win WHERE _win.v BETWEEN 0.0 AND 4200000000.0))) FROM sessions _lin_m WHERE _lin_m.lineage_root_id = sessions.id) WHERE id IN (SELECT lineage_root_id FROM sessions WHERE id = old.session_id);
END;
-- trigger messages_lineage_activity_insert on messages
CREATE TRIGGER messages_lineage_activity_insert AFTER INSERT ON messages
WHEN new.timestamp BETWEEN 0.0 AND 4200000000.0
BEGIN
    -- A newer timestamp is the chain's new freshest; an older one can still replace a fallback, so recompute.
    UPDATE sessions SET lineage_activity_at = CASE
        WHEN lineage_activity_at IS NULL OR lineage_activity_at <= new.timestamp THEN new.timestamp
        ELSE (SELECT MAX(COALESCE((SELECT MAX(_act_v.v) FROM (SELECT _lin_m.last_activity_at AS v UNION ALL SELECT (SELECT MAX(_act_m.timestamp) FROM messages _act_m INDEXED BY idx_messages_session WHERE _act_m.session_id = _lin_m.id AND _act_m.timestamp BETWEEN 0.0 AND 4200000000.0)) _act_v WHERE _act_v.v BETWEEN 0.0 AND 4200000000.0), (SELECT _win.v FROM (SELECT _lin_m.started_at AS v) _win WHERE _win.v BETWEEN 0.0 AND 4200000000.0))) FROM sessions _lin_m WHERE _lin_m.lineage_root_id = sessions.id) END
    WHERE id = (SELECT lineage_root_id FROM sessions WHERE id = new.session_id);
END;
-- trigger messages_lineage_activity_update on messages
CREATE TRIGGER messages_lineage_activity_update AFTER UPDATE OF timestamp, session_id ON messages
WHEN old.timestamp IS NOT new.timestamp OR old.session_id IS NOT new.session_id
BEGIN
    UPDATE sessions SET lineage_activity_at = (SELECT MAX(COALESCE((SELECT MAX(_act_v.v) FROM (SELECT _lin_m.last_activity_at AS v UNION ALL SELECT (SELECT MAX(_act_m.timestamp) FROM messages _act_m INDEXED BY idx_messages_session WHERE _act_m.session_id = _lin_m.id AND _act_m.timestamp BETWEEN 0.0 AND 4200000000.0)) _act_v WHERE _act_v.v BETWEEN 0.0 AND 4200000000.0), (SELECT _win.v FROM (SELECT _lin_m.started_at AS v) _win WHERE _win.v BETWEEN 0.0 AND 4200000000.0))) FROM sessions _lin_m WHERE _lin_m.lineage_root_id = sessions.id) WHERE id IN (SELECT lineage_root_id FROM sessions WHERE id IN (old.session_id, new.session_id));
END;
-- trigger messages_message_uid_insert on messages
CREATE TRIGGER messages_message_uid_insert
AFTER INSERT ON messages WHEN new.message_uid IS NULL
BEGIN
    -- Every row carries a message_uid, whoever wrote it: a build that predates the column binds NULL, so
    -- the store mints one on its behalf (the current build always binds a uid; this never fires for it).
    -- The note lives inside the body: a comment before DROP/CREATE would defeat the settled-trigger skip.
    UPDATE messages SET message_uid = lower(hex(randomblob(16))) WHERE id = new.id;
END;
-- trigger messages_transcript_revision_update on messages
CREATE TRIGGER messages_transcript_revision_update
AFTER UPDATE OF role, content, api_content, tool_calls, tool_call_id, tool_name, reasoning, reasoning_content,
    reasoning_details ON messages
BEGIN
    -- An in-place rewrite (prompt expansion, multimodal context, a redaction) moves neither the
    -- active row count nor the highest id; this write-side revision is what a transcript-derived
    -- cache keys on (conversation_revision). Whoever wrote the row, old builds included.
    UPDATE sessions SET transcript_revision = transcript_revision + 1 WHERE id = new.session_id;
END;
-- trigger sessions_fts_trigram_scope_enter on sessions
CREATE TRIGGER sessions_fts_trigram_scope_enter
AFTER UPDATE OF source, model_config ON sessions
WHEN NOT (old.source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(old.model_config) THEN old.model_config ELSE json_object() END), '$._delegate_from') IS NULL) AND (new.source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._delegate_from') IS NULL)
BEGIN
    INSERT INTO messages_fts_trigram(rowid, content, tool_name)
    SELECT m.id, m.content, m.tool_name FROM messages m
    WHERE m.session_id = new.id AND m.role <> 'tool' AND (m.id > COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta WHERE key = 'fts_rebuild_high_water'), -1) OR m.id <= COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta WHERE key = 'fts_rebuild_progress'), -1));
END;
-- trigger sessions_fts_trigram_scope_leave on sessions
CREATE TRIGGER sessions_fts_trigram_scope_leave
AFTER UPDATE OF source, model_config ON sessions
WHEN (old.source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(old.model_config) THEN old.model_config ELSE json_object() END), '$._delegate_from') IS NULL) AND NOT (new.source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._delegate_from') IS NULL)
BEGIN
    INSERT INTO messages_fts_trigram(messages_fts_trigram, rowid, content, tool_name)
    SELECT 'delete', m.id, m.content, m.tool_name FROM messages m
    WHERE m.session_id = old.id AND m.role <> 'tool' AND (m.id > COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta WHERE key = 'fts_rebuild_high_water'), -1) OR m.id <= COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta WHERE key = 'fts_rebuild_progress'), -1));
END;
-- trigger sessions_lineage_activity_update on sessions
CREATE TRIGGER sessions_lineage_activity_update AFTER UPDATE OF last_activity_at, started_at ON sessions
WHEN old.last_activity_at IS NOT new.last_activity_at OR old.started_at IS NOT new.started_at
BEGIN
    UPDATE sessions SET lineage_activity_at = (SELECT MAX(COALESCE((SELECT MAX(_act_v.v) FROM (SELECT _lin_m.last_activity_at AS v UNION ALL SELECT (SELECT MAX(_act_m.timestamp) FROM messages _act_m INDEXED BY idx_messages_session WHERE _act_m.session_id = _lin_m.id AND _act_m.timestamp BETWEEN 0.0 AND 4200000000.0)) _act_v WHERE _act_v.v BETWEEN 0.0 AND 4200000000.0), (SELECT _win.v FROM (SELECT _lin_m.started_at AS v) _win WHERE _win.v BETWEEN 0.0 AND 4200000000.0))) FROM sessions _lin_m WHERE _lin_m.lineage_root_id = sessions.id) WHERE id IN (SELECT lineage_root_id FROM sessions WHERE id = new.id);
END;
-- trigger sessions_lineage_delete on sessions
CREATE TRIGGER sessions_lineage_delete AFTER DELETE ON sessions
BEGIN
    UPDATE sessions SET lineage_root_id = _lin_w.root FROM (
        WITH RECURSIVE walk(id, root) AS (
            SELECT _lin_o.id, _lin_o.id FROM sessions _lin_o WHERE _lin_o.parent_session_id = old.id
            UNION
            SELECT _lin_c.id, CASE WHEN _lin_q.end_reason = 'compression' AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._branched_from'), '') != _lin_q.id AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._delegate_from'), '') != _lin_q.id AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._reset_from'), '') != _lin_q.id AND COALESCE(_lin_c.source, '') != 'tool' AND NOT (NOT ((COALESCE(_lin_q.created_source, '') = 'subagent' OR COALESCE(_lin_q.source, '') = 'subagent' OR COALESCE(json_extract((CASE WHEN json_valid(_lin_q.model_config) THEN _lin_q.model_config ELSE json_object() END), '$._delegate_from'), '') <> '') AND json_extract((CASE WHEN json_valid(_lin_q.model_config) THEN _lin_q.model_config ELSE json_object() END), '$._chat_adopted') IS NULL) AND ((COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._delegate_from'), '') <> '' OR COALESCE(_lin_c.created_source, '') = 'subagent') AND json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._reset_from') IS NULL AND json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._chat_adopted') IS NULL)) THEN walk.root ELSE _lin_c.id END
            FROM walk JOIN sessions _lin_q ON _lin_q.id = walk.id
            JOIN sessions _lin_c ON _lin_c.parent_session_id = walk.id)
        SELECT id, root FROM walk) AS _lin_w
    WHERE sessions.id = _lin_w.id AND sessions.lineage_root_id IS NOT _lin_w.root;
    UPDATE sessions SET lineage_activity_at = (SELECT MAX(COALESCE((SELECT MAX(_act_v.v) FROM (SELECT _lin_m.last_activity_at AS v UNION ALL SELECT (SELECT MAX(_act_m.timestamp) FROM messages _act_m INDEXED BY idx_messages_session WHERE _act_m.session_id = _lin_m.id AND _act_m.timestamp BETWEEN 0.0 AND 4200000000.0)) _act_v WHERE _act_v.v BETWEEN 0.0 AND 4200000000.0), (SELECT _win.v FROM (SELECT _lin_m.started_at AS v) _win WHERE _win.v BETWEEN 0.0 AND 4200000000.0))) FROM sessions _lin_m WHERE _lin_m.lineage_root_id = sessions.id) WHERE id IN (SELECT old.lineage_root_id UNION SELECT id FROM sessions WHERE parent_session_id = old.id);
END;
-- trigger sessions_lineage_insert on sessions
CREATE TRIGGER sessions_lineage_insert AFTER INSERT ON sessions
BEGIN
    UPDATE sessions SET lineage_root_id = _lin_w.root FROM (
        WITH RECURSIVE walk(id, root) AS (
            SELECT new.id, COALESCE((SELECT COALESCE(_lin_p.lineage_root_id, _lin_p.id) FROM sessions _lin_p WHERE _lin_p.id = new.parent_session_id AND _lin_p.end_reason = 'compression' AND COALESCE(json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._branched_from'), '') != _lin_p.id AND COALESCE(json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._delegate_from'), '') != _lin_p.id AND COALESCE(json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._reset_from'), '') != _lin_p.id AND COALESCE(new.source, '') != 'tool' AND NOT (NOT ((COALESCE(_lin_p.created_source, '') = 'subagent' OR COALESCE(_lin_p.source, '') = 'subagent' OR COALESCE(json_extract((CASE WHEN json_valid(_lin_p.model_config) THEN _lin_p.model_config ELSE json_object() END), '$._delegate_from'), '') <> '') AND json_extract((CASE WHEN json_valid(_lin_p.model_config) THEN _lin_p.model_config ELSE json_object() END), '$._chat_adopted') IS NULL) AND ((COALESCE(json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._delegate_from'), '') <> '' OR COALESCE(new.created_source, '') = 'subagent') AND json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._reset_from') IS NULL AND json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._chat_adopted') IS NULL))), new.id)
            UNION
            SELECT _lin_c.id, CASE WHEN _lin_q.end_reason = 'compression' AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._branched_from'), '') != _lin_q.id AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._delegate_from'), '') != _lin_q.id AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._reset_from'), '') != _lin_q.id AND COALESCE(_lin_c.source, '') != 'tool' AND NOT (NOT ((COALESCE(_lin_q.created_source, '') = 'subagent' OR COALESCE(_lin_q.source, '') = 'subagent' OR COALESCE(json_extract((CASE WHEN json_valid(_lin_q.model_config) THEN _lin_q.model_config ELSE json_object() END), '$._delegate_from'), '') <> '') AND json_extract((CASE WHEN json_valid(_lin_q.model_config) THEN _lin_q.model_config ELSE json_object() END), '$._chat_adopted') IS NULL) AND ((COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._delegate_from'), '') <> '' OR COALESCE(_lin_c.created_source, '') = 'subagent') AND json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._reset_from') IS NULL AND json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._chat_adopted') IS NULL)) THEN walk.root ELSE _lin_c.id END
            FROM walk JOIN sessions _lin_q ON _lin_q.id = walk.id
            JOIN sessions _lin_c ON _lin_c.parent_session_id = walk.id)
        SELECT id, root FROM walk) AS _lin_w
    WHERE sessions.id = _lin_w.id AND sessions.lineage_root_id IS NOT _lin_w.root;
    UPDATE sessions SET lineage_activity_at = (SELECT MAX(COALESCE((SELECT MAX(_act_v.v) FROM (SELECT _lin_m.last_activity_at AS v UNION ALL SELECT (SELECT MAX(_act_m.timestamp) FROM messages _act_m INDEXED BY idx_messages_session WHERE _act_m.session_id = _lin_m.id AND _act_m.timestamp BETWEEN 0.0 AND 4200000000.0)) _act_v WHERE _act_v.v BETWEEN 0.0 AND 4200000000.0), (SELECT _win.v FROM (SELECT _lin_m.started_at AS v) _win WHERE _win.v BETWEEN 0.0 AND 4200000000.0))) FROM sessions _lin_m WHERE _lin_m.lineage_root_id = sessions.id) WHERE id IN (SELECT lineage_root_id FROM sessions WHERE id IN (WITH RECURSIVE _lin_d(id) AS (SELECT new.id UNION SELECT _lin_k.id FROM _lin_d JOIN sessions _lin_k ON _lin_k.parent_session_id = _lin_d.id) SELECT id FROM _lin_d));
END;
-- trigger sessions_lineage_update on sessions
CREATE TRIGGER sessions_lineage_update
AFTER UPDATE OF parent_session_id, end_reason, source, created_source, model_config ON sessions
WHEN old.parent_session_id IS NOT new.parent_session_id
  OR old.end_reason IS NOT new.end_reason
  OR old.source IS NOT new.source
  OR old.created_source IS NOT new.created_source
  OR json_extract((CASE WHEN json_valid(old.model_config) THEN old.model_config ELSE json_object() END), '$._branched_from') IS NOT json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._branched_from')
  OR json_extract((CASE WHEN json_valid(old.model_config) THEN old.model_config ELSE json_object() END), '$._delegate_from') IS NOT json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._delegate_from')
  OR json_extract((CASE WHEN json_valid(old.model_config) THEN old.model_config ELSE json_object() END), '$._reset_from') IS NOT json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._reset_from')
  OR json_extract((CASE WHEN json_valid(old.model_config) THEN old.model_config ELSE json_object() END), '$._chat_adopted') IS NOT json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._chat_adopted')
BEGIN
    UPDATE sessions SET lineage_root_id = _lin_w.root FROM (
        WITH RECURSIVE walk(id, root) AS (
            SELECT new.id, COALESCE((SELECT COALESCE(_lin_p.lineage_root_id, _lin_p.id) FROM sessions _lin_p WHERE _lin_p.id = new.parent_session_id AND _lin_p.end_reason = 'compression' AND COALESCE(json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._branched_from'), '') != _lin_p.id AND COALESCE(json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._delegate_from'), '') != _lin_p.id AND COALESCE(json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._reset_from'), '') != _lin_p.id AND COALESCE(new.source, '') != 'tool' AND NOT (NOT ((COALESCE(_lin_p.created_source, '') = 'subagent' OR COALESCE(_lin_p.source, '') = 'subagent' OR COALESCE(json_extract((CASE WHEN json_valid(_lin_p.model_config) THEN _lin_p.model_config ELSE json_object() END), '$._delegate_from'), '') <> '') AND json_extract((CASE WHEN json_valid(_lin_p.model_config) THEN _lin_p.model_config ELSE json_object() END), '$._chat_adopted') IS NULL) AND ((COALESCE(json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._delegate_from'), '') <> '' OR COALESCE(new.created_source, '') = 'subagent') AND json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._reset_from') IS NULL AND json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._chat_adopted') IS NULL))), new.id)
            UNION
            SELECT _lin_c.id, CASE WHEN _lin_q.end_reason = 'compression' AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._branched_from'), '') != _lin_q.id AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._delegate_from'), '') != _lin_q.id AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._reset_from'), '') != _lin_q.id AND COALESCE(_lin_c.source, '') != 'tool' AND NOT (NOT ((COALESCE(_lin_q.created_source, '') = 'subagent' OR COALESCE(_lin_q.source, '') = 'subagent' OR COALESCE(json_extract((CASE WHEN json_valid(_lin_q.model_config) THEN _lin_q.model_config ELSE json_object() END), '$._delegate_from'), '') <> '') AND json_extract((CASE WHEN json_valid(_lin_q.model_config) THEN _lin_q.model_config ELSE json_object() END), '$._chat_adopted') IS NULL) AND ((COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._delegate_from'), '') <> '' OR COALESCE(_lin_c.created_source, '') = 'subagent') AND json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._reset_from') IS NULL AND json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._chat_adopted') IS NULL)) THEN walk.root ELSE _lin_c.id END
            FROM walk JOIN sessions _lin_q ON _lin_q.id = walk.id
            JOIN sessions _lin_c ON _lin_c.parent_session_id = walk.id)
        SELECT id, root FROM walk) AS _lin_w
    WHERE sessions.id = _lin_w.id AND sessions.lineage_root_id IS NOT _lin_w.root;
    UPDATE sessions SET lineage_activity_at = (SELECT MAX(COALESCE((SELECT MAX(_act_v.v) FROM (SELECT _lin_m.last_activity_at AS v UNION ALL SELECT (SELECT MAX(_act_m.timestamp) FROM messages _act_m INDEXED BY idx_messages_session WHERE _act_m.session_id = _lin_m.id AND _act_m.timestamp BETWEEN 0.0 AND 4200000000.0)) _act_v WHERE _act_v.v BETWEEN 0.0 AND 4200000000.0), (SELECT _win.v FROM (SELECT _lin_m.started_at AS v) _win WHERE _win.v BETWEEN 0.0 AND 4200000000.0))) FROM sessions _lin_m WHERE _lin_m.lineage_root_id = sessions.id) WHERE id IN (SELECT lineage_root_id FROM sessions WHERE id IN (WITH RECURSIVE _lin_d(id) AS (SELECT new.id UNION SELECT _lin_k.id FROM _lin_d JOIN sessions _lin_k ON _lin_k.parent_session_id = _lin_d.id) SELECT id FROM _lin_d) OR id = old.lineage_root_id);
END;
-- trigger sessions_list_revision_delete on sessions
CREATE TRIGGER sessions_list_revision_delete
AFTER DELETE ON sessions
BEGIN
    INSERT INTO state_meta(key, value) VALUES ('sessions_list_revision', 1)
    ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1;
END;
-- trigger sessions_list_revision_insert on sessions
CREATE TRIGGER sessions_list_revision_insert
AFTER INSERT ON sessions
BEGIN
    INSERT INTO state_meta(key, value) VALUES ('sessions_list_revision', 1)
    ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1;
END;
-- trigger sessions_list_revision_update on sessions
CREATE TRIGGER sessions_list_revision_update
AFTER UPDATE OF id, source, session_key, display_name, model, parent_session_id, started_at, ended_at, end_reason, message_count, tool_call_count, cwd, git_branch, git_repo_root, title, title_source, profile_name, archived, pinned, hidden, last_read_at, handoff_state, project_id ON sessions
WHEN old.id IS NOT new.id
  OR old.source IS NOT new.source
  OR old.session_key IS NOT new.session_key
  OR old.display_name IS NOT new.display_name
  OR old.model IS NOT new.model
  OR old.parent_session_id IS NOT new.parent_session_id
  OR old.started_at IS NOT new.started_at
  OR old.ended_at IS NOT new.ended_at
  OR old.end_reason IS NOT new.end_reason
  OR old.message_count IS NOT new.message_count
  OR old.tool_call_count IS NOT new.tool_call_count
  OR old.cwd IS NOT new.cwd
  OR old.git_branch IS NOT new.git_branch
  OR old.git_repo_root IS NOT new.git_repo_root
  OR old.title IS NOT new.title
  OR old.title_source IS NOT new.title_source
  OR old.profile_name IS NOT new.profile_name
  OR old.archived IS NOT new.archived
  OR old.pinned IS NOT new.pinned
  OR old.hidden IS NOT new.hidden
  OR old.last_read_at IS NOT new.last_read_at
  OR old.handoff_state IS NOT new.handoff_state
  OR old.project_id IS NOT new.project_id
BEGIN
    INSERT INTO state_meta(key, value) VALUES ('sessions_list_revision', 1)
    ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1;
END;
-- trigger sessions_runtime_ledger_delete_guard on sessions
CREATE TRIGGER sessions_runtime_ledger_delete_guard
BEFORE DELETE ON sessions
WHEN EXISTS (SELECT 1 FROM session_admissions WHERE target_session_id = old.id)
  OR EXISTS (SELECT 1 FROM worker_executions WHERE session_id = old.id)
BEGIN
    SELECT RAISE(ABORT, 'Refused to delete a session that has gateway runtime history: state.db was upgraded by a newer Hermes, and this older Hermes cannot delete such sessions. Downgrading is unsupported. Run hermes update to go back to the newer release, or restore the pre-update snapshot: https://hermes-agent.nousresearch.com/docs/getting-started/updating#rolling-back-to-an-older-release');
END;
-- view messages_fts_src on messages_fts_src
CREATE VIEW messages_fts_src AS
    SELECT id,
           CASE WHEN role = 'tool'
                THEN substr(COALESCE(content, ''), 1, 8192)
                ELSE content END AS content,
           tool_name, tool_calls
    FROM messages;
-- view messages_fts_trigram_src on messages_fts_trigram_src
CREATE VIEW messages_fts_trigram_src AS
    SELECT m.id, m.role, m.content, m.tool_name
    FROM messages AS m
    JOIN sessions AS s ON s.id = m.session_id
    WHERE m.role <> 'tool' AND s.source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(s.model_config) THEN s.model_config ELSE json_object() END), '$._delegate_from') IS NULL;
