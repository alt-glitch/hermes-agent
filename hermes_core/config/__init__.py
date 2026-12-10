"""Configuration: ``config.yaml`` for behaviour, ``.env`` for secrets.

- ``schema``: what each key is (default, kind, secret routing, docs), and ``config set`` typing.
- ``table``: the schema as data, one entry per key (generated once from the old defaults).
- ``yaml``: reading config text into typed values, and editing it in place by node spans.
- ``migrations``: the ``_config_version`` ladder that upgrades an older file.
"""
