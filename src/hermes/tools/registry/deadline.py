"""How long the calls of one round may run before the turn answers for them (`main`'s `timeouts.tools`).

The calls of a parallel segment share one deadline (`main` agent/tool_executor.py `_ConcurrentBatch`, c1784e9093: a
call that never returns held the whole round, and the turn with it). It is `timeouts.tools.concurrent_batch` seconds,
else `HERMES_CONCURRENT_TOOL_TIMEOUT_S`, else 420 (above web_extract's own 360 s). 0 or a negative number turns it
off. A value that is not a number (a YAML `true`, words; NaN in the config) is ignored with a warning and the next
source decides, as `main`'s `resolve_timeout` does. The deadline counts from the segment's start and leaves out the
time a person spent answering a question meanwhile, and only that (`main` 3305cfd2bb, #79719: measuring the time
spent inside the approval step let a wedged plugin hook push the deadline out for ever).

A call still running at the deadline is answered with `main`'s words (`timed_out`); a result that arrived before the
answer is written wins over them (`main` 22a137ed40).
"""

import logging
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from hermes.core.config.store import Config
from hermes.core.units import Seconds

logger = logging.getLogger(__name__)

BATCH_KEY: Final = "concurrent_batch"
BATCH_ENV: Final = "HERMES_CONCURRENT_TOOL_TIMEOUT_S"
DEFAULT_BATCH: Final = Seconds(420.0)
# The longest wait every platform's timers accept (`main`'s MAX_SAFE_TIMEOUT_S): a year, or what fits a DWORD of
# milliseconds on Windows.
MAX_SAFE: Final = Seconds((0xFFFFFFFF - 1000) / 1000.0 if os.name == "nt" else 31_536_000.0)


def _number(raw: object) -> float | None:
    """*raw* as a number, None when it is none (a bool is not a number here: YAML `true` is no 1 s)."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _clamped(value: float) -> Seconds | None:
    """No deadline for 0, less, or NaN (`main`'s `clamp_timeout`); at most `MAX_SAFE`."""
    return None if math.isnan(value) or value <= 0 else Seconds(min(value, MAX_SAFE))


def limit(config: Config, environ: Mapping[str, str], key: str = BATCH_KEY, env: str | None = BATCH_ENV,
          default: Seconds | None = DEFAULT_BATCH) -> Seconds | None:
    """The seconds `timeouts.tools.<key>` allows (None: no deadline): the config's value, else *env*'s, else
    *default*."""
    section = config.get(("timeouts", "tools"))
    raw = section.get(key) if isinstance(section, Mapping) else None
    if raw is not None:
        if (value := _number(raw)) is not None and not math.isnan(value):
            return _clamped(value)
        logger.warning("timeouts.tools.%s: invalid value %r in config.yaml; ignoring", key, raw)
    text = (environ.get(env) or "").strip() if env is not None else ""
    if text:
        if (value := _number(text)) is not None:
            return _clamped(value)   # NaN here turns the deadline off, as in `main`
        logger.warning("invalid %s=%r; ignoring", env, text)
    return None if default is None else _clamped(default)


@dataclass(frozen=True, slots=True)
class Deadline:
    """`limit` seconds from `start` (a monotonic time), pushed out by the waiting on a person since then: `waited` is
    the conversation's whole waiting at `start` (`Turn.human_wait_s`)."""

    start: float
    limit: Seconds
    waited: float

    def left(self, now: float, waited: float) -> float:
        """Seconds still to go at *now*, when the conversation has waited *waited* seconds on a person in all
        (never less than at the start: what counts is the difference)."""
        return self.start + self.limit + max(0.0, waited - self.waited) - now


def timed_out(name: str, limit: Seconds) -> str:
    """What the model reads for a call still running at the deadline (`main`'s `_unfinished_tool_result`)."""
    return f"Error executing tool '{name}': timed out after {limit:.1f}s"
