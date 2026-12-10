"""Layer 0 kernel: the parsed types every layer shares (stdlib only, plus the YAML reader).

Modules:
- ``config``: ``Config``, ``ConfigStore``, ``EnvFile``, the schema table and the migration ladder.
- ``endpoint``: ``Endpoint`` (URL identity) and ``ProviderId`` (one alias table).
- ``text``: ``strip_ansi`` and message splitting.
- ``redact``: ``Redactor``, the one secret-masking engine.
"""
