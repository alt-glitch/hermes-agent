"""How long an audio file plays (ffprobe): Matrix declares it on a voice message, Discord waits that long
for a reply to finish playing in a voice channel."""

import subprocess
from pathlib import Path

from hermes.core.platform import which


def seconds(path: Path) -> float | None:
    """The playing time of *path*, or None where ffprobe is missing or cannot read it."""
    ffprobe = which("ffprobe")
    if ffprobe is None:
        return None
    try:
        done = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of",
                               "default=noprint_wrappers=1:nokey=1", str(path)],
                              capture_output=True, timeout=10, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    try:
        return float(done.stdout.decode().strip() or 0) or None
    except ValueError:
        return None
