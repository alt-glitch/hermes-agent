"""`hermes backup` and `hermes import`: a Hermes root into one zip and back, and quick snapshots.

- `exclusions`: the exclusion rule (what a backup leaves out, what an import does not restore, and why).
- `sqlite`: a consistent image of a live database; writing an image into a live database.
- `archive`: the walk and the zip, published whole.
- `routines`: `--routines-paused`, a jobs file with every job that could fire paused.
- `restore`: the import plan, staging and publishing.
- `keep_host`: `--keep-host` (and `--messaging-off`, `--routines-paused`): what the host keeps, the undo point.
- `snapshot`: `-q` snapshots in `<home>/state-snapshots/`.
- `commands`: the two handlers and their screens.
"""

from hermes.services.backup.archive import Report
from hermes.services.backup.archive import archive as write_archive
from hermes.services.backup.commands import Invocation, backup_command, import_command
from hermes.services.backup.snapshot import Snapshot
from hermes.services.backup.snapshot import take as take_snapshot

__all__ = ["Invocation", "Report", "Snapshot", "backup_command", "import_command", "take_snapshot", "write_archive"]
# The submodules other packages may import (scripts/lint/boundaries.py checks it): `/backup` (hermes.slash).
__all__ += ["commands", "snapshot"]
