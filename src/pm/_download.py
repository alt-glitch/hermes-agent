"""Downloads, verified before they are kept.

A download lands in `<store>/.downloads/<sha256>.part`, resumes from where a killed run stopped,
and is renamed to `<sha256>` only after its bytes hash to the pin: a file under its final name is
complete by construction (PM-07), and two installers fetching the same artifact serialize on its
lock and converge on one file. When the upstream URL fails, the same bytes are fetched from the
mirror named in `artifact-mirror.json` (`<origin>/<prefix><sha256>`).
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Final

from pm._fs import locked, retry_held

if TYPE_CHECKING:
    import ssl

_CHUNK: Final = 1 << 20
_TIMEOUT: Final = 60
type Progress = Callable[[int, int], None]


class DownloadError(Exception):
    pass


def tls_context() -> ssl.SSLContext:
    """The OS certificate store through truststore, as `main`'s pm trusts it (a corporate root installed on the
    machine verifies). Where pm runs on an interpreter without it, the system's OpenSSL store, or a known CA
    bundle when the interpreter ships none (a standalone CPython on macOS loads no system roots by itself)."""
    import ssl

    try:
        import truststore
    except ImportError:
        pass
    else:
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context = ssl.create_default_context()
    if context.cert_store_stats().get("x509_ca", 0) == 0:
        for bundle in (os.environ.get("SSL_CERT_FILE"), "/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt",
                       "/etc/pki/tls/certs/ca-bundle.crt", "/data/data/com.termux/files/usr/etc/tls/cert.pem"):
            if bundle and os.path.isfile(bundle):
                context.load_verify_locations(bundle)
                break
    return context


def open_url(url: str, *, headers: dict[str, str] | None = None, offset: int = 0):
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "hermes-pm", **(headers or {})})
    if offset:
        request.add_header("Range", f"bytes={offset}-")
    context = tls_context() if url.startswith("https:") else None
    return urllib.request.urlopen(request, timeout=_TIMEOUT, context=context)


def get_json(url: str, headers: dict[str, str] | None = None) -> object:
    with open_url(url, headers=headers) as response:
        return json.loads(response.read().decode("utf-8-sig"))


def mirror_url(sha256: str, mirror_file: Path) -> str | None:
    try:
        data = json.loads(mirror_file.read_text(encoding="utf-8-sig"))
        return f"{data['origin'].rstrip('/')}/{data['prefix']}{sha256}"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def fetch(url: str, sha256: str, downloads: Path, *, mirror: str | None = None,
          progress: Progress | None = None) -> Path:
    """The verified file for *sha256*, downloading it when it is not already here."""
    final = downloads / sha256
    if final.is_file():
        return final
    downloads.mkdir(parents=True, exist_ok=True)
    with locked(downloads / f"{sha256}.lock"):
        if final.is_file():
            return final  # another installer finished it while this one waited
        import urllib.error

        errors = []
        for candidate in (url, mirror):
            if candidate is None:
                continue
            try:
                _download(candidate, sha256, final, progress)
                return final
            except (OSError, urllib.error.URLError, DownloadError) as error:
                errors.append(f"{candidate}: {error}")
        raise DownloadError("; ".join(errors))


def _download(url: str, sha256: str, final: Path, progress: Progress | None) -> None:
    part = final.with_name(final.name + ".part")
    digest = hashlib.sha256()
    offset = part.stat().st_size if part.is_file() else 0
    if offset:
        with part.open("rb") as handle:
            while chunk := handle.read(_CHUNK):
                digest.update(chunk)
    import urllib.error

    try:
        response = open_url(url, offset=offset)
    except urllib.error.HTTPError as error:
        if error.code != 416 or not offset:
            raise
        response = None  # the partial file is already whole
    if response is not None:
        with response:
            if offset and response.status != 206:  # the server ignored the range: start over
                offset, digest = 0, hashlib.sha256()
            total = offset + int(response.headers.get("Content-Length") or 0)
            with part.open("ab" if offset else "wb") as sink:
                done = offset
                while chunk := response.read(_CHUNK):
                    sink.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    if progress is not None:
                        progress(done, total)
                sink.flush()
                os.fsync(sink.fileno())
    if digest.hexdigest() != sha256:
        part.unlink(missing_ok=True)  # never resume from bytes that do not hash to the pin
        raise DownloadError(f"sha256 mismatch: got {digest.hexdigest()}, pinned {sha256}")
    retry_held(lambda: os.replace(part, final))


def hash_url(url: str) -> str:
    """sha256 of what *url* serves now (for pinning a new artifact)."""
    digest = hashlib.sha256()
    with open_url(url) as response:
        while chunk := response.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
