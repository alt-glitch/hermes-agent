"""Facade: the disk-boundary secret policy (borrowed rows lose their secrets) lives in ``providers.creds.store``."""

from providers.creds.store import fingerprint as fingerprint_secret_value
from providers.creds.store import is_borrowed_source as is_borrowed_credential_source
from providers.creds.store import is_secret_key as _is_secret_payload_key
from providers.creds.store import sanitize_row as sanitize_borrowed_credential_payload

__all__ = ["_is_secret_payload_key", "fingerprint_secret_value", "is_borrowed_credential_source",
           "sanitize_borrowed_credential_payload"]
