"""Facade over ``hermes_core.redact`` for the agent and every subsystem that imports ``agent.redact``.

Policy: the launch profile's ``security.redact_secrets`` arrives as ``HERMES_REDACT_SECRETS``; it is
read once (``fix_launch_policy`` at boot, else on first use) and never again, so nothing that sets the
variable later in the session can switch redaction off. A profile served under a home override
follows its own recorded setting (``note_env_policy`` / ``note_config_policy`` /
``resolve_profile_policy``); until one is recorded it redacts. Registered exact values (vault fills,
secret sources) are masked whatever the setting.

This module also classifies terminal commands (does this command print a secret file or an env
dump?), which needs the filesystem and so stays out of the kernel.
"""

from __future__ import annotations

import copy
import functools
import logging
import os
import re
import shlex
import threading

from agent import redact_secret_sources, redact_vault_values
from agent.redact_approval_display import sanitize_command_for_display
from agent.redact_secret_sources import REDACTED_SECRET_SOURCE_VALUE, secret_source_values
from agent.redact_vault_values import (
    REDACTED_VAULT_VALUE, clear_vault_redaction_values, redact_registered_vault_values, register_vault_redaction_value,
    vault_scope, vault_values,
)
from hermes_core.redact import (
    REDACT_WALK_DEPTH_MARKER, REDACT_WALK_MAX_DEPTH, SENSITIVE_QUERY_PARAMS, VENDOR_LITERALS, VENDOR_PATTERNS, Mode,
    RedactPolicy, Redactor, Source, canonical_url_param_name, is_secret_field_name, key_has_secret_keyword,
    mask_secret,
)
from hermes_core.redact.vocab import literal_prefix, pattern_structure

__all__ = [
    "REDACTION_UNAVAILABLE", "REDACT_WALK_DEPTH_MARKER", "REDACT_WALK_MAX_DEPTH", "RedactingFormatter",
    "clear_vault_redaction_values", "fix_launch_policy", "is_env_dump_command", "is_secret_field_name", "mask_secret",
    "note_config_policy", "note_env_policy", "redact_approval_display", "redact_code_output", "redact_derived_text",
    "redact_for_egress", "redact_registered_vault_values", "redact_sensitive_text", "redact_terminal_output",
    "register_redaction_patterns", "register_vault_redaction_value", "resolve_profile_policy",
    "sanitize_command_for_display",
]

logger = logging.getLogger(__name__)

REDACTION_UNAVAILABLE = "[redaction-unavailable]"
_SENSITIVE_QUERY_PARAMS = SENSITIVE_QUERY_PARAMS
_canonical_url_param_name = canonical_url_param_name
_key_has_secret_keyword = key_has_secret_keyword
_PREFIX_SUBSTRINGS = VENDOR_LITERALS
# The vendor grammars a URL guard refuses on (``agent.redaction.url``); JWTs are masked, not refused.
_PREFIX_PATTERNS = [p for p in VENDOR_PATTERNS if not p.startswith("eyJ")]
_extract_literal_prefix = literal_prefix
_TRUTHY = {"1", "true", "yes", "on"}

# --- policy ----------------------------------------------------------------------------------------

# The launch profile's switch, read once: ``fix_launch_policy`` at boot, else the first redaction.
_REDACT_ENABLED: bool | None = None
_ENV_POLICY_BY_HOME: dict[str, str | None] = {}     # home key -> raw HERMES_REDACT_SECRETS from its .env
_CONFIG_POLICY_BY_HOME: dict[str, str | None] = {}  # home key -> raw security.redact_secrets from its config


def fix_launch_policy() -> None:
    """Read the launch profile's switch now: boot calls it once config is bridged into the environment."""
    _launch_enabled()


def _launch_enabled() -> bool:
    global _REDACT_ENABLED
    if _REDACT_ENABLED is None:
        _REDACT_ENABLED = os.getenv("HERMES_REDACT_SECRETS", "true").lower() in _TRUTHY
    return _REDACT_ENABLED


def note_env_policy(home_key: str, raw: object) -> None:
    _ENV_POLICY_BY_HOME[home_key] = None if raw is None else str(raw)


def note_config_policy(home_key: str, raw: object) -> None:
    _CONFIG_POLICY_BY_HOME[home_key] = None if raw is None else str(raw)


def resolve_profile_policy(home: str | os.PathLike[str]) -> None:
    """Record ``home``'s redaction policy now (log-routing setup), so its records never wait for it."""
    from agent.runtime_scope import bind_profile_scope
    from hermes_constants import hermes_home_key
    try:
        with bind_profile_scope(os.fspath(home), hydrate_secrets=False):
            key = hermes_home_key()
            from hermes_cli.config import load_config_readonly, load_env
            note_env_policy(key, load_env().get("HERMES_REDACT_SECRETS"))
            note_config_policy(key, (load_config_readonly().get("security") or {}).get("redact_secrets"))
    except (Exception, SystemExit) as exc:  # health: allow BLE001 -- unreadable now: stays unknown, which redacts
        logger.debug("redaction policy for %s not read: %s", home, exc)


def _redact_enabled() -> bool:
    """The active profile's switch: the launch policy, or a routed profile's recorded setting. Reads
    only in-memory state (the log formatter calls it under the handler lock)."""
    from hermes_constants import get_hermes_home_override, hermes_home_key
    if get_hermes_home_override() is None:
        return _launch_enabled()
    home_key = hermes_home_key()
    from agent.secret_scope import current_secret_scope
    scope = current_secret_scope()
    raw = scope.get("HERMES_REDACT_SECRETS") if scope else None
    if raw is None and scope is None:
        if home_key not in _ENV_POLICY_BY_HOME:
            return True
        raw = _ENV_POLICY_BY_HOME[home_key]
    if raw is None:
        raw = _CONFIG_POLICY_BY_HOME.get(home_key)
    return raw is None or str(raw).strip().lower() in _TRUTHY


# --- the redactor for the active profile ------------------------------------------------------------

_PLUGIN_PATTERNS: dict[str, list[str]] = {}
_registry_lock = threading.Lock()
_plugin_tuple: tuple[str, ...] = ()
_REDACTORS: dict[tuple, Redactor] = {}


def _registered_exact() -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = []
    if redact_vault_values._VAULT_REDACTION_VALUES:
        pairs += ((v, REDACTED_VAULT_VALUE) for v in vault_values(vault_scope()))
    if redact_secret_sources._VALUES_BY_HOME:
        from hermes_constants import hermes_home_key
        pairs += ((v, REDACTED_SECRET_SOURCE_VALUE) for v in secret_source_values(hermes_home_key()))
    return tuple(pairs)


def _redactor(enabled: bool) -> Redactor:
    patterns = (*_PREFIX_PATTERNS, *_plugin_tuple)
    key = (enabled, _registered_exact(), patterns)
    r = _REDACTORS.get(key)
    if r is None:
        if len(_REDACTORS) > 32:
            _REDACTORS.clear()
        r = _REDACTORS[key] = Redactor(RedactPolicy(enabled=enabled), key[1], patterns=patterns)
    return r


@functools.lru_cache(maxsize=256)
def _mode(source: Source, force: bool, sentinel: bool, urls: bool, phones: bool, egress: bool = False) -> Mode:
    return Mode(source=source, force=force, sentinel=sentinel, urls=urls, phones=phones, egress=egress)


def redact_sensitive_text(text, *, force: bool = False, code_file: bool = False, file_read: bool = False,
                          secret_file: bool = False, redact_url_credentials: bool = False,
                          keep_phone_numbers: bool = False):
    """Mask every credential shape in ``text``; ``None`` passes through.

    ``force``: a safety boundary that masks even when the profile opted out. ``code_file``: source
    code, so ``KEY=value``/field rules are skipped. ``file_read`` (implies ``code_file`` unless
    ``secret_file``): file content the agent may write back, masked with non-reusable sentinels.
    ``secret_file``: a source already known to hold credentials (``.env``, ``.netrc``): field rules
    and store grammars run. ``redact_url_credentials``: credential-named query params and userinfo
    too, for sinks where nobody follows the URL. ``keep_phone_numbers`` skips the E.164 rule."""
    if text is None:
        return None
    text = text if isinstance(text, str) else str(text)
    if not text:
        return text
    code = (code_file or file_read) and not secret_file
    source = Source.SECRET_FILE if secret_file else Source.CODE if code else Source.TEXT
    mode = _mode(source, force, file_read, redact_url_credentials, not keep_phone_numbers)
    return str(_redactor(_redact_enabled()).redact(text, mode))


def redact_derived_text(text: object) -> str:
    """Model-visible text derived from stored conversation data: the opt-out does not apply."""
    return redact_sensitive_text("" if text is None else str(text), force=True, redact_url_credentials=True)


def redact_approval_display(text: str | None, *, force: bool = False, prose: bool = False) -> str:
    """Secret redaction plus ``sanitize_command_for_display``, for every approval surface."""
    return sanitize_command_for_display(redact_sensitive_text(str(text or ""), force=force), prose=prose)


def redact_for_egress(text: str, *, urls: bool = False, keep_phone_numbers: bool = False) -> str:
    """Text leaving the process for a remote reader (chat, A2A peers, telemetry): forced, plus a
    ``Bearer <opaque>`` sweep. Fails closed: a redactor fault returns ``REDACTION_UNAVAILABLE``."""
    text = str(text or "")
    try:
        mode = _mode(Source.TEXT, True, False, urls, not keep_phone_numbers, True)
        return str(_redactor(_redact_enabled()).redact(text, mode))
    except Exception:  # health: allow BLE001 -- fail closed: never return raw text on a redactor fault
        return REDACTION_UNAVAILABLE


def redact_terminal_output(output: str, command: str | None = None, *, force: bool = False) -> str:
    """The one policy for terminal output: field rules run only when ``command`` dumps the
    environment or reads a secret-bearing file; otherwise the output is treated as source."""
    if not output:
        return output
    secret_file = _command_reads_secret_file(command)
    source = (Source.SECRET_FILE if secret_file else Source.TEXT if is_env_dump_command(command)
              else Source.TERMINAL)
    return str(_redactor(_redact_enabled()).redact(output, _mode(source, force, False, False, True)))


def redact_code_output(output: str, *, force: bool = False) -> str:
    """execute_code stdout/stderr: source rules plus whole-line ``NAME=value`` env dumps."""
    if not output:
        return output
    return str(_redactor(_redact_enabled()).redact(output, _mode(Source.CODE_OUTPUT, force, False, False, True)))


def _mask_token(token: str) -> str:
    """Head/tail display mask with an 18-character floor (``sk-pro...wxyz``); empty -> ``***``."""
    return mask_secret(token, head=6, tail=4, floor=18) if token else "***"


def _mask_token_nonreusable(token: str) -> str:
    """A mask that cannot be mistaken for a truncated key and written back: the vendor label only."""
    literals = (*VENDOR_LITERALS, *(literal_prefix(p) for p in _plugin_tuple))
    label = max((lit for lit in literals if token and token.startswith(lit)), key=len, default="")
    return f"«redacted:{label}…»" if label else "«redacted-secret»"


# --- plugin-registered token grammars ----------------------------------------------------------------

_PATTERN_REJECT_RULES = (
    (lambda p: pattern_structure(p)[0],
     "%s: skipping redaction pattern %r — top-level alternation escapes the literal-prefix guarantee (in "
     "'ab|.*' the prefix binds only the first branch); wrap alternation in a group after the prefix, e.g. 'ab(?:x|y)'"),
    (lambda p: pattern_structure(p)[1],
     "%s: skipping redaction pattern %r — nested unbounded quantifiers (e.g. '(a+)+') can backtrack "
     "catastrophically, and registered patterns run on every log line and tool output"),
    (lambda p: len(literal_prefix(p)) < 2,
     "%s: skipping redaction pattern %r — must start with at least 2 literal characters "
     "(needed for the pre-screen substring gate)"),
)


def _plugin_patterns() -> list[str]:
    return list(_plugin_tuple)


def _reset_plugin_redaction_patterns() -> None:
    """Drop every plugin-registered pattern (plugin teardown, tests)."""
    global _plugin_tuple
    with _registry_lock:
        _PLUGIN_PATTERNS.clear()
        _plugin_tuple = ()


def register_redaction_patterns(patterns, source: str = "plugin") -> int:
    """Additively register credential-token regexes; returns the count accepted.

    A plugin can only widen what is masked. Invalid entries (non-compiling, top-level alternation,
    nested unbounded quantifiers, fewer than 2 literal prefix characters) and duplicates are logged
    and skipped, never raised: a broken plugin must not break startup."""
    global _plugin_tuple
    accepted: list[str] = []
    for pattern in patterns or []:
        if not isinstance(pattern, str) or not pattern.strip():
            logger.warning("%s: skipping empty/non-string redaction pattern", source)
            continue
        pattern = pattern.strip()
        try:
            re.compile(pattern)
        except re.error as exc:
            logger.warning("%s: skipping invalid redaction pattern %r (%s)", source, pattern, exc)
            continue
        rejected = next((message for reject, message in _PATTERN_REJECT_RULES if reject(pattern)), None)
        if rejected:
            logger.warning(rejected, source, pattern)
            continue
        if pattern in VENDOR_PATTERNS or pattern in _plugin_tuple or pattern in accepted:
            logger.debug("%s: redaction pattern %r already registered", source, pattern)
            continue
        accepted.append(pattern)
    if accepted:
        with _registry_lock:
            _PLUGIN_PATTERNS.setdefault(source, []).extend(accepted)
            _plugin_tuple = tuple(p for ps in _PLUGIN_PATTERNS.values() for p in ps)
        logger.info("%s: registered %d redaction pattern(s)", source, len(accepted))
    return len(accepted)


# --- terminal command classification ------------------------------------------------------------------

_ENV_DUMP_COMMANDS = frozenset({"env", "printenv", "set", "export", "declare"})
_FILE_READ_COMMANDS = frozenset({
    "cat", "head", "tail", "type", "bat", "less", "more", "nl", "zcat", "tac", "view", "batcat", "grep", "awk",
    "sed", "get-content", "gc"})
_PATTERN_FIRST_COMMANDS = frozenset({"grep", "awk", "sed"})  # first positional is the pattern
_PS_COLON_PARAM = re.compile(r"-[A-Za-z]+:(.+)")  # PowerShell ``Get-Content -Path:~\_netrc``
_SHELL_RC_BASENAMES = frozenset({".bashrc", ".bash_profile", ".bash_login", ".profile", ".zshrc", ".zprofile",
                                 ".zlogin", ".zshenv"})
_HERMES_HOME_PREFIXES = ("$HERMES_HOME/", "${HERMES_HOME}/")
_HOME_PREFIXES = ("$HOME/", "${HOME}/")


def _command_segments(command: str) -> list[str]:
    """Pipeline/sequence segments split on unquoted ``| ; &``; backslash is not an escape (Windows)."""
    segments: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    for ch in command:
        if quote:
            buf.append(ch)
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch in "|;&":
            if seg := "".join(buf).strip():
                segments.append(seg)
            buf = []
        else:
            buf.append(ch)
    if seg := "".join(buf).strip():
        segments.append(seg)
    return segments


def _is_under_hermes_home(path: str) -> bool:
    """An absolute ``config.yaml`` path under a resolved Hermes home (native Windows has no ``.hermes``)."""
    from agent.file_safety import _hermes_dirs
    from terminal_backends.hosted_scope import sandbox_lexical_path
    try:
        target = os.path.normcase(sandbox_lexical_path(path) or os.path.realpath(os.path.expanduser(path)))
    except (OSError, ValueError):
        return False
    for home in _hermes_dirs():
        try:
            base = os.path.normcase(os.path.realpath(str(home)))
        except (OSError, ValueError):
            continue
        if target == base or target.startswith(base + os.sep):
            return True
    return False


def _is_secret_file_arg(arg: str) -> bool:
    """``.env``-style, shell rc or credential-store basename anywhere; ``credentials``/``config`` only
    under ``.aws``; ``config.yaml`` (and its backups) only under a Hermes home."""
    from agent.file_safety import _BLOCKED_PROJECT_ENV_BASENAMES, HOME_CREDENTIAL_FILES
    path = arg.strip("\"'").replace("\\", "/")
    hermes_home = False
    for prefix in _HERMES_HOME_PREFIXES:
        if path.startswith(prefix):
            path, hermes_home = path[len(prefix):], True
            break
    for prefix in _HOME_PREFIXES:
        if path.startswith(prefix):
            path = path[len(prefix):]
            break
    if "$" in path:
        return False
    parts = [part.lower() for part in path.split("/") if part]
    if not parts:
        return False
    if parts[-1] in _BLOCKED_PROJECT_ENV_BASENAMES or parts[-1] in _SHELL_RC_BASENAMES:
        return True
    if parts[-1] in HOME_CREDENTIAL_FILES or parts[-2:] in ([".aws", "credentials"], [".aws", "config"]):
        return True
    if parts[-1] != "config.yaml" and not parts[-1].startswith(("config.yaml.good.", "config.yaml.corrupt.")):
        return False
    return hermes_home or ".hermes" in parts[:-1] or _is_under_hermes_home(path)


def _operand(reader: str, arg: str) -> str | None:
    """A file operand: a positional, or a PowerShell ``-Path:value`` (not for pattern-first filters,
    whose positional count matters)."""
    if not arg.startswith("-"):
        return arg
    m = None if reader in _PATTERN_FIRST_COMMANDS else _PS_COLON_PARAM.fullmatch(arg)
    return m.group(1) if m else None


def _command_reads_secret_file(command: str | None) -> bool:
    """``command`` prints a secret-bearing file. Defense in depth: ``$(cat .env)`` is not detected."""
    if not command or not isinstance(command, str):
        return False
    for seg in _command_segments(command):
        tokens = seg.split()  # not shlex: it mangles Windows paths
        if not tokens or (reader := tokens[0].rsplit("/", 1)[-1].lower()) not in _FILE_READ_COMMANDS:
            continue
        positional = [op for arg in tokens[1:] if (op := _operand(reader, arg)) is not None]
        if reader in _PATTERN_FIRST_COMMANDS:
            positional = positional[1:]
        if any(_is_secret_file_arg(arg) for arg in positional):
            return True
    return False


def is_env_dump_command(command: str | None) -> bool:
    """Any pipeline segment starts with an env-dump command (``env``, ``printenv``, ``export`` ...)."""
    if not command or not isinstance(command, str):
        return False
    for seg in _command_segments(command):
        try:
            tokens = shlex.split(seg)
        except ValueError:
            tokens = seg.split()
        if tokens and tokens[0] in _ENV_DUMP_COMMANDS:
            return True
    return False


# --- log formatter ------------------------------------------------------------------------------------

# Control chars and Unicode line separators: interpolated text must not forge a log line.
_LOG_UNSAFE_CHARS = re.compile(r"[\x00-\x1f\x7f\x85  ]")
_EXC_UNSAFE_CHARS = re.compile(r"[\x00-\x09\x0b-\x1f\x7f\x85  ]")  # traceback keeps its lines
_LOG_LINE_STAMP = re.compile(r"(?<=\d{4}-\d{2}-\d{2})[T ](?=\d{2}:\d{2}:\d{2})")


class RedactingFormatter(logging.Formatter):
    """Redact secrets and prevent message text from forging log records."""

    def format(self, record: logging.LogRecord) -> str:
        safe_record = copy.copy(record)  # other handlers keep the original message and exception cache
        safe_record.msg = _LOG_UNSAFE_CHARS.sub(" ", redact_sensitive_text(record.getMessage()))
        safe_record.args = None
        formatted = super().format(safe_record)
        # A log file is a persistence boundary: credential query params go too. aiohttp's access line
        # carries a relative request target (webhooks that authenticate in the query string).
        access = record.name == "aiohttp.access"
        formatted = redact_sensitive_text(formatted, force=access, redact_url_credentials=access or "://" in formatted)
        first, *rest = _EXC_UNSAFE_CHARS.sub(" ", formatted).split("\n")
        return "\n".join([first, *(_LOG_LINE_STAMP.sub("_", line) for line in rest)])

    def formatMessage(self, record: logging.LogRecord) -> str:
        from hermes_logging import display_record  # lazy: hermes_logging imports this module lazily
        return super().formatMessage(display_record(record))
