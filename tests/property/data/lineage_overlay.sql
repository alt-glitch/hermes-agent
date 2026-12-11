-- The lineage overlay as builds of hermes.store before its removal put it on state.db (frozen copy,
-- rw/core 59798bfea8, src/hermes/store/schema/state.sql and _lineage.py). Test data only: the judge of
-- hermes.store.lineage compares the queries with what these triggers and this backfill derive.
-- Sections: columns, objects (indexes and triggers), trigram (only on the external-content trigram
-- index), backfill. Statements end with ';' on a line of their own end or at END;.
-- section: columns
ALTER TABLE sessions ADD COLUMN lineage_root_id TEXT;
ALTER TABLE sessions ADD COLUMN lineage_activity_at REAL;
-- section: objects
CREATE INDEX idx_sessions_lineage_root ON sessions(lineage_root_id);
CREATE INDEX idx_sessions_lineage_activity
    ON sessions(lineage_activity_at DESC, started_at DESC, id DESC) WHERE lineage_root_id = id;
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
CREATE TRIGGER sessions_lineage_activity_update AFTER UPDATE OF last_activity_at, started_at ON sessions
WHEN old.last_activity_at IS NOT new.last_activity_at OR old.started_at IS NOT new.started_at
BEGIN
    UPDATE sessions SET lineage_activity_at = (SELECT MAX(COALESCE((SELECT MAX(_act_v.v) FROM (SELECT _lin_m.last_activity_at AS v UNION ALL SELECT (SELECT MAX(_act_m.timestamp) FROM messages _act_m INDEXED BY idx_messages_session WHERE _act_m.session_id = _lin_m.id AND _act_m.timestamp BETWEEN 0.0 AND 4200000000.0)) _act_v WHERE _act_v.v BETWEEN 0.0 AND 4200000000.0), (SELECT _win.v FROM (SELECT _lin_m.started_at AS v) _win WHERE _win.v BETWEEN 0.0 AND 4200000000.0))) FROM sessions _lin_m WHERE _lin_m.lineage_root_id = sessions.id) WHERE id IN (SELECT lineage_root_id FROM sessions WHERE id = new.id);
END;
CREATE TRIGGER messages_lineage_activity_insert AFTER INSERT ON messages
WHEN new.timestamp BETWEEN 0.0 AND 4200000000.0
BEGIN
    -- A newer timestamp is the chain's new freshest; an older one can still replace a fallback, so recompute.
    UPDATE sessions SET lineage_activity_at = CASE
        WHEN lineage_activity_at IS NULL OR lineage_activity_at <= new.timestamp THEN new.timestamp
        ELSE (SELECT MAX(COALESCE((SELECT MAX(_act_v.v) FROM (SELECT _lin_m.last_activity_at AS v UNION ALL SELECT (SELECT MAX(_act_m.timestamp) FROM messages _act_m INDEXED BY idx_messages_session WHERE _act_m.session_id = _lin_m.id AND _act_m.timestamp BETWEEN 0.0 AND 4200000000.0)) _act_v WHERE _act_v.v BETWEEN 0.0 AND 4200000000.0), (SELECT _win.v FROM (SELECT _lin_m.started_at AS v) _win WHERE _win.v BETWEEN 0.0 AND 4200000000.0))) FROM sessions _lin_m WHERE _lin_m.lineage_root_id = sessions.id) END
    WHERE id = (SELECT lineage_root_id FROM sessions WHERE id = new.session_id);
END;
CREATE TRIGGER messages_lineage_activity_delete AFTER DELETE ON messages
WHEN old.timestamp BETWEEN 0.0 AND 4200000000.0
BEGIN
    UPDATE sessions SET lineage_activity_at = (SELECT MAX(COALESCE((SELECT MAX(_act_v.v) FROM (SELECT _lin_m.last_activity_at AS v UNION ALL SELECT (SELECT MAX(_act_m.timestamp) FROM messages _act_m INDEXED BY idx_messages_session WHERE _act_m.session_id = _lin_m.id AND _act_m.timestamp BETWEEN 0.0 AND 4200000000.0)) _act_v WHERE _act_v.v BETWEEN 0.0 AND 4200000000.0), (SELECT _win.v FROM (SELECT _lin_m.started_at AS v) _win WHERE _win.v BETWEEN 0.0 AND 4200000000.0))) FROM sessions _lin_m WHERE _lin_m.lineage_root_id = sessions.id) WHERE id IN (SELECT lineage_root_id FROM sessions WHERE id = old.session_id);
END;
CREATE TRIGGER messages_lineage_activity_update AFTER UPDATE OF timestamp, session_id ON messages
WHEN old.timestamp IS NOT new.timestamp OR old.session_id IS NOT new.session_id
BEGIN
    UPDATE sessions SET lineage_activity_at = (SELECT MAX(COALESCE((SELECT MAX(_act_v.v) FROM (SELECT _lin_m.last_activity_at AS v UNION ALL SELECT (SELECT MAX(_act_m.timestamp) FROM messages _act_m INDEXED BY idx_messages_session WHERE _act_m.session_id = _lin_m.id AND _act_m.timestamp BETWEEN 0.0 AND 4200000000.0)) _act_v WHERE _act_v.v BETWEEN 0.0 AND 4200000000.0), (SELECT _win.v FROM (SELECT _lin_m.started_at AS v) _win WHERE _win.v BETWEEN 0.0 AND 4200000000.0))) FROM sessions _lin_m WHERE _lin_m.lineage_root_id = sessions.id) WHERE id IN (SELECT lineage_root_id FROM sessions WHERE id IN (old.session_id, new.session_id));
END;
-- section: trigram
CREATE TRIGGER sessions_fts_trigram_scope_leave
AFTER UPDATE OF source, model_config ON sessions
WHEN (old.source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(old.model_config) THEN old.model_config ELSE json_object() END), '$._delegate_from') IS NULL) AND NOT (new.source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._delegate_from') IS NULL)
BEGIN
    INSERT INTO messages_fts_trigram(messages_fts_trigram, rowid, content, tool_name)
    SELECT 'delete', m.id, m.content, m.tool_name FROM messages m
    WHERE m.session_id = old.id AND m.role <> 'tool' AND (m.id > COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta WHERE key = 'fts_rebuild_high_water'), -1) OR m.id <= COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta WHERE key = 'fts_rebuild_progress'), -1));
END;
CREATE TRIGGER sessions_fts_trigram_scope_enter
AFTER UPDATE OF source, model_config ON sessions
WHEN NOT (old.source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(old.model_config) THEN old.model_config ELSE json_object() END), '$._delegate_from') IS NULL) AND (new.source NOT IN ('cron', 'subagent') AND json_extract((CASE WHEN json_valid(new.model_config) THEN new.model_config ELSE json_object() END), '$._delegate_from') IS NULL)
BEGIN
    INSERT INTO messages_fts_trigram(rowid, content, tool_name)
    SELECT m.id, m.content, m.tool_name FROM messages m
    WHERE m.session_id = new.id AND m.role <> 'tool' AND (m.id > COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta WHERE key = 'fts_rebuild_high_water'), -1) OR m.id <= COALESCE((SELECT CAST(value AS INTEGER) FROM state_meta WHERE key = 'fts_rebuild_progress'), -1));
END;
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
-- section: backfill
WITH RECURSIVE walk(id, root) AS (
    SELECT _lin_c.id, _lin_c.id FROM sessions _lin_c
    WHERE NOT EXISTS (SELECT 1 FROM sessions _lin_q WHERE _lin_q.id = _lin_c.parent_session_id AND _lin_q.end_reason = 'compression' AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._branched_from'), '') != _lin_q.id AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._delegate_from'), '') != _lin_q.id AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._reset_from'), '') != _lin_q.id AND COALESCE(_lin_c.source, '') != 'tool' AND NOT (NOT ((COALESCE(_lin_q.created_source, '') = 'subagent' OR COALESCE(_lin_q.source, '') = 'subagent' OR COALESCE(json_extract((CASE WHEN json_valid(_lin_q.model_config) THEN _lin_q.model_config ELSE json_object() END), '$._delegate_from'), '') <> '') AND json_extract((CASE WHEN json_valid(_lin_q.model_config) THEN _lin_q.model_config ELSE json_object() END), '$._chat_adopted') IS NULL) AND ((COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._delegate_from'), '') <> '' OR COALESCE(_lin_c.created_source, '') = 'subagent') AND json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._reset_from') IS NULL AND json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._chat_adopted') IS NULL)))
    UNION
    SELECT _lin_c.id, CASE WHEN _lin_q.end_reason = 'compression' AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._branched_from'), '') != _lin_q.id AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._delegate_from'), '') != _lin_q.id AND COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._reset_from'), '') != _lin_q.id AND COALESCE(_lin_c.source, '') != 'tool' AND NOT (NOT ((COALESCE(_lin_q.created_source, '') = 'subagent' OR COALESCE(_lin_q.source, '') = 'subagent' OR COALESCE(json_extract((CASE WHEN json_valid(_lin_q.model_config) THEN _lin_q.model_config ELSE json_object() END), '$._delegate_from'), '') <> '') AND json_extract((CASE WHEN json_valid(_lin_q.model_config) THEN _lin_q.model_config ELSE json_object() END), '$._chat_adopted') IS NULL) AND ((COALESCE(json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._delegate_from'), '') <> '' OR COALESCE(_lin_c.created_source, '') = 'subagent') AND json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._reset_from') IS NULL AND json_extract((CASE WHEN json_valid(_lin_c.model_config) THEN _lin_c.model_config ELSE json_object() END), '$._chat_adopted') IS NULL)) THEN walk.root ELSE _lin_c.id END
    FROM walk JOIN sessions _lin_q ON _lin_q.id = walk.id
    JOIN sessions _lin_c ON _lin_c.parent_session_id = walk.id)
UPDATE sessions SET lineage_root_id = walk.root FROM walk
WHERE sessions.id = walk.id AND sessions.lineage_root_id IS NOT walk.root;
UPDATE sessions SET lineage_root_id = id WHERE lineage_root_id IS NULL;
UPDATE sessions SET lineage_activity_at = (SELECT MAX(COALESCE((SELECT MAX(_act_v.v) FROM (SELECT _lin_m.last_activity_at AS v UNION ALL SELECT (SELECT MAX(_act_m.timestamp) FROM messages _act_m INDEXED BY idx_messages_session WHERE _act_m.session_id = _lin_m.id AND _act_m.timestamp BETWEEN 0.0 AND 4200000000.0)) _act_v WHERE _act_v.v BETWEEN 0.0 AND 4200000000.0), (SELECT _win.v FROM (SELECT _lin_m.started_at AS v) _win WHERE _win.v BETWEEN 0.0 AND 4200000000.0))) FROM sessions _lin_m WHERE _lin_m.lineage_root_id = sessions.id) WHERE lineage_root_id = id;
