"""One busy owner per session across processes: a kernel lease per session under the profile home.

`<home>/rpc/busy/<digest>` (the record) and `<digest>.lease` (the kernel lock), one pair per session
that ever ran a turn here; the digest keeps client-minted ids (any of `[A-Za-z0-9_.:-]`) safe as file
names on every platform. The kernel frees a lease the moment its holder dies, so a crashed server
never leaves a session busy (`hermes.core.proc`).
"""

import hashlib
from pathlib import Path

from hermes.core.fs import read_state
from hermes.core.proc import Lease, LeaseRecord, acquire, lease_holder
from hermes.rpc.types import SessionId


class SessionLeases:
    def __init__(self, home_path: Path) -> None:
        self.root = home_path / "rpc" / "busy"

    def take(self, session: SessionId) -> Lease | None:
        self.root.mkdir(parents=True, exist_ok=True)
        lease = acquire(self._path(session), timeout=5.0)
        return lease if isinstance(lease, Lease) else None

    def held(self, session: SessionId) -> bool:
        return lease_holder(self._path(session)) is not None

    def holder(self, session: SessionId) -> int | None:
        """The pid the holder published, for the message only (liveness is the kernel lock's)."""
        record = read_state(self._path(session), LeaseRecord.parse)
        return record.owner.pid if isinstance(record, LeaseRecord) else None

    def _path(self, session: SessionId) -> Path:
        return self.root / hashlib.sha256(session.encode()).hexdigest()[:32]
