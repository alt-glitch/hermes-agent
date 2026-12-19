"""Configuration: ``config.yaml`` for behaviour, ``.env`` for secrets.

- ``schema``: what each key is (default, kind, secret routing, docs), and ``config set`` typing.
- ``table``: the schema as data, one entry per key (generated once from the old defaults).
- ``yaml``: reading config text into typed values, and editing it in place by node spans.
- ``env``: ``EnvFile``, the one ``.env`` grammar for reading and writing.
- ``env_settings``: the catalog of names used by config commands and terminal forwarding.
- ``layers``: defaults, user file, ``${VAR}`` expansion and the managed overlay, as pure functions.
- ``store``: ``ConfigStore`` (one profile's files: locked read-modify-write, secret routing) and
  ``Config``, the effective snapshot.
- ``migrations``: the ``_config_version`` ladder that upgrades an older file.
- ``upgrade``: that ladder applied on disk (``due``, ``upgrade``): copies first, effects, one write.
"""

__all__ = [
    "backups",
    "env",
    "env_settings",
    "layers",
    "migration_table",
    "migrations",
    "retention",
    "schema",
    "secret_refs",
    "section",
    "session_reset",
    "store",
    "table",
    "upgrade",
    "views",
    "yaml",
]
