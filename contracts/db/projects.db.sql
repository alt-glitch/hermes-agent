-- projects.db
-- user_version=0 journal_mode=wal
-- index idx_project_folders_path on project_folders
CREATE INDEX idx_project_folders_path
    ON project_folders(path);
-- table discovered_repos on discovered_repos
CREATE TABLE discovered_repos (
    root          TEXT PRIMARY KEY,
    label         TEXT,
    last_seen     INTEGER NOT NULL
);
-- table project_folders on project_folders
CREATE TABLE project_folders (
    project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    path        TEXT NOT NULL,
    label       TEXT,
    is_primary  INTEGER NOT NULL DEFAULT 0,
    added_at    INTEGER NOT NULL,
    PRIMARY KEY (project_id, path)
);
-- table project_meta on project_meta
CREATE TABLE project_meta (
    key    TEXT PRIMARY KEY,
    value  TEXT
);
-- table projects on projects
CREATE TABLE projects (
    id            TEXT PRIMARY KEY,
    slug          TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    description   TEXT,
    icon          TEXT,
    color         TEXT,
    board_slug    TEXT,
    primary_path  TEXT,
    created_at    INTEGER NOT NULL,
    archived      INTEGER NOT NULL DEFAULT 0
);
