"""Environment variables, read through one typed reader.

A variable is declared once as an `EnvVar[T]`: its name and the function that turns its text into
a `T`. `read(environ, var)` gives the `T`, or `None` when the variable is unset, empty, or does not
parse (a bad value means "not set", never a guess). The environment is passed in (the kernel reads
no process state at import); `os.environ` is handed over once, at the program's entry.

The variables the kernel itself reads are declared here; a package declares its own next to the
code that reads them, with the same parsers.
"""

import math
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

from hermes.core import scalars
from hermes.core.secret import Secret
from hermes.core.units import Seconds


class EnvVar[T]:
    """A typed environment variable: `EnvVar("HERMES_HOME", as_path)`."""

    __slots__ = ("doc", "name", "parse")

    def __init__(self, name: str, parse: Callable[[str], T | None], doc: str = "") -> None:
        self.name, self.parse, self.doc = name, parse, doc

    def __repr__(self) -> str:
        return f"EnvVar({self.name!r})"


def read[T](environ: Mapping[str, str], var: EnvVar[T]) -> T | None:
    """The variable's value, or None when unset, empty after stripping, or unparsable."""
    raw = environ.get(var.name)
    if raw is None or not raw.strip():
        return None
    try:
        return var.parse(raw)
    except ValueError:
        return None


def is_set(environ: Mapping[str, str], var: EnvVar[object]) -> bool:
    """Whether the variable holds a value that parses (the meaning of "set" every reader shares)."""
    return read(environ, var) is not None


# --- parsers -------------------------------------------------------------------------------------


def as_text(raw: str) -> str:
    """The text with surrounding whitespace removed."""
    return raw.strip()


def as_flag(raw: str) -> bool | None:
    """`scalars.TRUE_WORDS` / `FALSE_WORDS`; any other word is unset."""
    word = raw.strip().lower()
    if word in scalars.TRUE_WORDS:
        return True
    if word in scalars.FALSE_WORDS:
        return False
    return None


def as_int(raw: str) -> int | None:
    """Decimal digits with an optional sign; anything else is unset."""
    text = raw.strip()
    return int(text) if text.lstrip("+-").isdecimal() and text.lstrip("+-").isascii() else None


def as_seconds(raw: str) -> Seconds | None:
    """A duration: `90` (seconds), `30s`, `5 min`, `1h30m`."""
    return Seconds(scalars.parse_duration(raw))


def as_path(raw: str) -> Path:
    """A path as written (no `~` or `$VAR` expansion: `paths.expand_user` does that, given the
    environment it should use)."""
    return Path(raw.strip())


def as_secret(raw: str) -> Secret:
    """A credential, whitespace around it dropped (a pasted key often carries a newline)."""
    return Secret(raw.strip())


def as_number(raw: str) -> float | None:
    try:
        value = float(raw.strip())
    except ValueError:
        return None
    return value if math.isfinite(value) else None


# --- the variables the kernel reads --------------------------------------------------------------

HERMES_HOME: Final = EnvVar("HERMES_HOME", as_path, "The profile home to use (overrides -p and the sticky profile).")
HERMES_LANGUAGE: Final = EnvVar("HERMES_LANGUAGE", as_text, "The language of user-facing text.")
TZ: Final = EnvVar("TZ", as_text, "The host's zone, when the configured `timezone` is unset.")
HOME: Final = EnvVar("HOME", as_path, "The user's home directory (what `~` means).")
NO_COLOR: Final = EnvVar("NO_COLOR", as_text, "Any value: no colour in terminal output (no-color.org).")
SERVED_PROFILE: Final = EnvVar(
    "HERMES_GATEWAY_SERVED_PROFILE", as_text,
    "Set by a gateway serving several profiles in a profile other than the launch one: its model calls never mint a "
    "cloud identity the profile did not configure itself (`AMBIENT_IDENTITY`, main's ambient-chain refusal).")
# The cloud identities the process environment can lend a profile's model calls: a served profile keeps only those
# its own `.env` sets.
AMBIENT_IDENTITY: Final = ("AZURE_TENANT_ID", "AZURE_CLIENT_ID", "AZURE_CLIENT_SECRET", "AZURE_FEDERATED_TOKEN_FILE",
                           "GOOGLE_APPLICATION_CREDENTIALS", "VERTEX_CREDENTIALS_PATH")
