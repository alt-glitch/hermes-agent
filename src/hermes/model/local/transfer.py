"""Model downloads: resumable, pausable, never a half file under a model's name.

Bytes land in `models/.downloads/<name>.part` (outside the listing) and are renamed into place only once
the whole file arrived. A pause stops between chunks and keeps the part; the next run resumes it with a
`Range` request, and starts over when the server ignores the range.
"""

import os
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import httpx

_CHUNK: Final = 1 << 20
_TIMEOUT: Final = httpx.Timeout(30.0, read=60.0)

type Progress = Callable[[int, int | None], None]
"""(bytes done across the plan, total when known)."""


class Paused(Exception):
    """The transfer stopped at a pause request; its parts are kept for a resume."""


class TransferError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Source:
    url: str
    dest: Path
    size: int = 0
    """Expected bytes; 0 when only the server knows."""


def run(plan: Sequence[Source], partials: Path, *, client: httpx.Client, pause: threading.Event,
        progress: Progress) -> None:
    """Fetch every file of *plan* not already on disk. `Paused` on a pause request, `TransferError` when a
    file cannot be fetched whole."""
    sizes = [s.size if s.size > 0 else None for s in plan]
    finished = 0
    for index, source in enumerate(plan):
        if source.dest.is_file():
            known = sizes[index]
            finished += known if known is not None else source.dest.stat().st_size
            continue
        part = partials / f"{source.dest.name}.part"

        def report(done: int, total: int | None, *, index: int = index, base: int = finished) -> None:
            if total is not None and sizes[index] is None:
                sizes[index] = total
            known = None if any(s is None for s in sizes) else sum(s for s in sizes if s is not None)
            progress(base + done, known)

        received = _fetch(source, part, client=client, pause=pause, report=report)
        source.dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(part, source.dest)
        finished += received


def _fetch(source: Source, part: Path, *, client: httpx.Client, pause: threading.Event,
           report: Callable[[int, int | None], None]) -> int:
    part.parent.mkdir(parents=True, exist_ok=True)
    offset = part.stat().st_size if part.is_file() else 0
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    try:
        with client.stream("GET", source.url, headers=headers, follow_redirects=True, timeout=_TIMEOUT) as response:
            if offset and response.status_code == 416:
                return offset
            if response.status_code not in (200, 206):
                raise TransferError(f"{source.url}: HTTP {response.status_code}")
            if offset and response.status_code == 200:
                offset = 0  # the server ignored the range: start over
            length = response.headers.get("Content-Length")
            total = offset + int(length) if length and length.isdigit() else (source.size or None)
            done = offset
            report(done, total)
            with part.open("r+b" if offset else "wb") as sink:
                sink.seek(offset)
                sink.truncate()
                for chunk in response.iter_bytes(_CHUNK):
                    sink.write(chunk)
                    done += len(chunk)
                    report(done, total)
                    if pause.is_set():
                        sink.flush()
                        raise Paused(source.dest.name)
                sink.flush()
                os.fsync(sink.fileno())
    except httpx.HTTPError as error:
        raise TransferError(f"{source.url}: {error}") from None
    if total is not None and done != total:
        raise TransferError(f"{source.dest.name}: received {done} of {total} bytes")
    return done
