"""Credentials of the model stack: the ``auth.json`` store and the credential pools in it.

- ``store``: ``auth.json`` on disk (v1), its lock, atomic saves, and how two views of one pool
  row merge (the latest health event wins, a token generation is never rolled back).
"""

from providers.creds import store

__all__ = ["store"]
