"""One xAI speech credential for TTS, dictation and live transcription.

Audio is metered. Prefer an API key over a chat subscription and keep borrowed
and stored credentials pinned to the origin where the model layer selected them.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from hermes.model import AuthStore
from hermes.model.credentials import CredentialKind, GrantRef, RefreshError, refresh
from hermes.tools import xai_access
from hermes.tools.media.tts.settings import XAI_BASE, env, xai_base


@dataclass(frozen=True, slots=True)
class Access:
    base_url: str
    token: str = field(repr=False)
    home: Path | None = None
    grant: GrantRef | None = None

    def renew(self, *, rejected: bool) -> str:
        """A peer may have renewed this grant since the failed request."""
        if self.home is None or self.grant is None:
            return ""
        try:
            fresh = refresh(AuthStore.at(self.home), self.grant, force=rejected,
                            failed_access_token=self.token if rejected else "")
        except RefreshError:
            return ""
        return fresh.access_token


def resolve(home: Path | None, environ: Mapping[str, str], override: object,
            *, may_refresh: bool = True) -> Access | None:
    configured = str(override or xai_base(environ)).strip().rstrip("/")
    if home is None:
        key = env(environ, "XAI_API_KEY")
        return Access(configured, key) if key else None
    found = xai_access.select(home, environ, metered=True)
    if found is None:
        return None
    base = configured if found.kind == CredentialKind.ENV else XAI_BASE
    access = Access(base, found.secret.reveal(), home, found.grant)
    if may_refresh and found.refresh_due:
        fresh = access.renew(rejected=False)
        return Access(base, fresh, home, found.grant) if fresh else None
    return access
