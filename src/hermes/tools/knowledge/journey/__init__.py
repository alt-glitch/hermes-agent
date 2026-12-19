"""The learning journey: what the agent has learned, as the desktop Star Map draws it, and the user's
edits and deletes of it.

The graph holds the home's learned skills (not bundled, not mounted from `skills.external_dirs`,
and either created by the agent or `/learn`, or used at least once) and every `MEMORY.md` /
`USER.md` entry as a node. Skills link through their declared `related_skills`; a memory links to the
skills its text names or shares words with.

A memory node's id carries a digest of the entry's text (`memory:<source>:<index>:<fingerprint>`),
so an edit or delete names the entry the user clicked even when the list shifted after the graph was
drawn; an id without one (an older graph) resolves by position. Memory writes take the memory tool's
lock, re-read the file and resolve the id under it, and pass the tool's drift guard. Deleting a skill
archives it (`hermes curator restore` brings it back); editing one goes through the user's skill edit.
"""

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ = ["graph", "node", "timeline", "types"]
