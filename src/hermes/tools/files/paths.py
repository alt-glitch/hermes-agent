"""Where a file-tool path points, what may be read or written there, and the result envelope.

Paths resolve against the conversation's working directory with `~` taken from the child
environment, then through symlinks, so the guards judge the file the tool opens."""

import json
import os
import posixpath
from pathlib import Path
from typing import Any

from hermes.core.home import ProfileState
from hermes.core.paths import expand_user, is_within, user_home
from hermes.core.redact import Mode, Redactor, RedactPolicy, Source
from hermes.core.scalars import parse_bool
from hermes.tools.registry.types import Mutation, ToolContext

_MAX_ERROR_CHARS = 2048
_NT_PREFIXES = ("\\??\\", "\\\\.\\", "\\\\?\\", "//./", "//?/")
_BLOCKED_DEVICES = frozenset({
    "/dev/zero", "/dev/random", "/dev/urandom", "/dev/full", "/dev/stdin", "/dev/tty", "/dev/console",
    "/dev/stdout", "/dev/stderr", "/dev/fd/0", "/dev/fd/1", "/dev/fd/2"})
_BLOCKED_PROC_SUFFIXES = ("/fd/0", "/fd/1", "/fd/2", "/environ", "/cmdline", "/maps", "/smaps", "/smaps_rollup",
                          "/numa_maps", "/mem", "/auxv", "/pagemap")
_PROJECT_ENV_NAMES = frozenset({".env", ".env.local", ".env.development", ".env.production", ".env.test",
                                ".env.staging", ".envrc"})
_SHELL_RC_NAMES = frozenset({".bashrc", ".bash_profile", ".bash_login", ".profile", ".zshrc", ".zprofile",
                             ".zlogin", ".zshenv"})
_HOME_CREDENTIAL_FILES = frozenset({".netrc", "_netrc", ".pgpass", ".npmrc", ".pypirc", ".git-credentials"})
_HOME_CREDENTIAL_DIRS = (".ssh", ".aws", ".gnupg", ".kube", ".docker", ".azure", ".config/gh", ".config/gcloud")
_HERMES_CREDENTIAL_FILES = ("auth.json", "auth.json.corrupt", "auth.lock", ".anthropic_oauth.json", ".env", ".op.env",
                            "webhook_subscriptions.json", "auth/google_oauth.json", "bws_cache.json",
                            "bws_cache.enc.json", "op_cache.json", "photon-sidecar.json", "google_token.json",
                            "google_client_secret.json", "google_oauth_pending.json")
_HERMES_DENIED_DIRS = (
    ("mcp-tokens", "is the Hermes MCP token directory and cannot be read directly.",
     "is a Hermes MCP token file and cannot be read directly."),
    ("browser-profile",
     "is the Hermes real-profile browser snapshot directory (copied cookies/logins) and cannot be read directly.",
     "is inside the Hermes real-profile browser snapshot (copied cookies/logins) and cannot be read directly."),
    ("vault", "is the Hermes credential vault directory and cannot be read directly (secrets are filled "
              "server-side by browser_vault).",
     "is inside the Hermes credential vault (encrypted secrets + local key) and cannot be read directly "
     "(browser_vault resolves them server-side)."),
    ("webapp", "is the Hermes Webapp sign-in directory and cannot be read directly.",
     "is a Hermes Webapp sign-in file (the browser credential or its sign-in records) and cannot be read directly."),
    *((store, "is a Hermes credential store directory and cannot be read directly.",
       "is inside a Hermes credential store and cannot be read directly.")
      for store in ("pairing", "platforms/pairing", "whatsapp/session", "platforms/whatsapp/session", "matrix/store",
                    "platforms/matrix/store", "backend_migration")))
_DID_SUFFIX = " (Defense-in-depth — not a security boundary; the terminal tool can still bypass.)"
_SENSITIVE_PREFIXES = ("/etc/", "/boot/", "/usr/lib/systemd/", "/private/etc/", "/private/var/db/",
                       "/private/var/root/")
_SENSITIVE_EXACT = frozenset({"/var/run/docker.sock", "/run/docker.sock"})
_PSEUDO_FS_ROOTS = ("/dev", "/proc", "/sys")
_PROTECTED_INSTRUCTION_NAMES = frozenset({"agents.md", "claude.md", "soul.md", ".cursorrules"})


def dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def error(message: str, **extra: Any) -> str:
    """The tool error envelope; an interpolated runaway message is cut, never the static text."""
    text = message if len(message) <= _MAX_ERROR_CHARS else message[:_MAX_ERROR_CHARS] + "… [truncated]"
    return dumps({"error": text, **extra})


def expand(raw: str, ctx: ToolContext) -> str:
    return expand_user(raw, ctx.environ)


def resolve(raw: str, ctx: ToolContext) -> Path:
    path = Path(expand(raw, ctx))
    return (path if path.is_absolute() else ctx.cwd / path).resolve()


def before_write(tool: str, raw: object, ctx: ToolContext) -> None:
    """Tell the conversation's watch (checkpoints) that *tool* may write *raw*: before any refusal,
    as `main` snapshots before the call runs. A device-namespace path is never resolved."""
    if ctx.mutations is None or not isinstance(raw, str) or not raw or nt_namespace_error(raw, "Write"):
        return
    try:
        target = resolve(raw, ctx)
    except (OSError, ValueError):
        return
    ctx.mutations.before(Mutation(tool, target))


def wrote(resolved: str, ctx: ToolContext) -> None:
    """A file tool wrote *resolved*: the watch notes its content as the agent's."""
    if ctx.mutations is not None:
        ctx.mutations.landed(Path(resolved))


def nt_namespace_error(raw: str, verb: str) -> str | None:
    """A Windows device-namespace spelling resolves through SMB before any denylist can look at it."""
    if not (raw.startswith(_NT_PREFIXES) or "GLOBALROOT" in raw.upper()):
        return None
    return (f"{verb} denied: '{raw}' uses a Windows NT/device namespace prefix (\\??\\, \\\\.\\, \\\\?\\UNC\\, or "
            "GLOBALROOT). These paths bypass normal path normalization and can trigger outbound SMB authentication "
            "(NTLM credential leak) merely by being resolved. Use a normal absolute path instead.")


def is_blocked_device(path: str) -> bool:
    normalized = os.path.normpath(path)
    return normalized in _BLOCKED_DEVICES or (normalized.startswith("/proc/")
                                              and normalized.endswith(_BLOCKED_PROC_SUFFIXES))


def _stores(ctx: ToolContext) -> tuple[Path, ...]:
    """Credential stores include the default and sibling profiles, even when a named profile is active."""
    store = ctx.home.store
    profiles = store.profiles(frozenset(ProfileState))
    return tuple(dict.fromkeys((ctx.home.path.resolve(), ctx.home.root.resolve(),
                               *(store.home(p).path.resolve() for p in profiles))))


def _store_reason(resolved: Path, homes: tuple[Path, ...]) -> str | None:
    if any(is_within(resolved, (home / "skills" / ".hub").resolve(), resolve=False) for home in homes):
        return ("is an internal Hermes cache file and cannot be read directly to prevent prompt injection. "
                  "Use the skills_list or skill_view tools instead.")
    if any(resolved == (home / name).resolve() for home in homes for name in _HERMES_CREDENTIAL_FILES):
        return ("is a Hermes credential store and cannot be read directly. Provider tools consume these "
                  "credentials through internal channels.")
    return next((dir_msg if resolved == (home / sub).resolve() else file_msg
                 for home in homes for sub, dir_msg, file_msg in _HERMES_DENIED_DIRS
                 if is_within(resolved, (home / sub).resolve(), resolve=False)), None)


def read_block_error(raw: str, resolved: Path, ctx: ToolContext) -> str | None:
    """The read denylist: process files, the home's credential stores, project `.env` files."""
    if is_blocked_device(expand(raw, ctx)) or is_blocked_device(str(resolved)):
        reason = ("is a device or process file: reading it can hang or leak process state "
                  "(environment, command line, memory layout).")
    else:
        reason = _store_reason(resolved, _stores(ctx))
        if reason is None and resolved.name.casefold() in _PROJECT_ENV_NAMES:
            reason = ("is a secret-bearing environment file and cannot be read to prevent credential leakage. "
                      "If you need to check the file structure, read .env.example instead.")
    return f"Access denied: {raw} {reason}{_DID_SUFFIX}" if reason else None


def _is_pseudo_fs(path: str) -> bool:
    if not path.startswith("/"):
        return False
    normalized = "/" + posixpath.normpath(path).lstrip("/")
    return any(normalized == root or normalized.startswith(root + "/") for root in _PSEUDO_FS_ROOTS)


def _protected_instruction(raw: str, resolved: Path, ctx: ToolContext) -> str | None:
    """Files that steer future agents; the home's own state is exempt from the `.hermes/` rule."""
    if not parse_bool(ctx.config.get("security.protected_instruction_files"), True):
        return None
    normalized = os.path.normpath(expand(raw, ctx))
    for candidate in (normalized, str(resolved)):
        if os.path.basename(candidate).casefold() in _PROTECTED_INSTRUCTION_NAMES:
            return os.path.basename(candidate)
    if is_within(resolved, os.fspath(ctx.home), resolve=True):
        return None
    for candidate in (normalized, str(resolved)):
        parts = candidate.replace("\\", "/").rstrip("/").split("/")
        if len(parts) >= 2 and parts[-2] == ".hermes":
            return candidate
    return None


def write_block_error(raw: str, resolved: Path, ctx: ToolContext) -> str | None:
    """The write guards, first refusal wins: namespace, pseudo filesystems, system paths, the
    profile's config file, then agent-instruction files (no approval channel here: refused)."""
    if nt := nt_namespace_error(raw, "Write"):
        return nt
    candidates = (str(resolved), os.path.normpath(expand(raw, ctx)))
    if any(_is_pseudo_fs(c) for c in candidates):
        return (f"Refusing to write to device or kernel pseudo-filesystem path: {raw}\n"
                "Use the terminal tool if you need to write to a device or kernel file.")
    if any(c.startswith(_SENSITIVE_PREFIXES) or c in _SENSITIVE_EXACT for c in candidates):
        return (f"Refusing to write to sensitive system path: {raw}\n"
                "Use the terminal tool with sudo if you need to modify system files.")
    homes = _stores(ctx)
    if any(str((home / "config.yaml").resolve()) in candidates for home in homes):
        return (f"Refusing to write to Hermes config file: {raw}\n"
                "Agent cannot modify security-sensitive configuration with file tools. Change a setting with "
                "'hermes config set <key> <value>' and read it back with 'hermes config get <key>'; "
                "'hermes config path' prints where the file is.")
    roots = [resolve(part, ctx) for part in ctx.environ.get("HERMES_WRITE_SAFE_ROOT", "").split(os.pathsep) if part]
    if roots and not any(resolved.is_relative_to(root) for root in roots):
        return f"Write denied: '{raw}' is outside HERMES_WRITE_SAFE_ROOT."
    if directory := user_home(ctx.environ):
        home = Path(directory)
        if (any(resolved == (home / name).resolve() for name in _HOME_CREDENTIAL_FILES | _SHELL_RC_NAMES)
                or any(resolved.is_relative_to((home / sub).resolve()) for sub in _HOME_CREDENTIAL_DIRS)):
            return f"Write denied: '{raw}' is a protected shell or credential file."
    if _store_reason(resolved, homes):
        return f"Write denied: '{raw}' is a protected credential file."
    if target := _protected_instruction(raw, resolved, ctx):
        return (f"BLOCKED: write to protected agent-instruction file(s) ({target}) requires approval but no "
                "interactive user or gateway is present to approve it. The user has NOT consented to this write. "
                "Do NOT retry it or attempt the same edit via another path (terminal, execute_code, etc.).")
    return None


def is_secret_file(path: str) -> bool:
    """A file whose content is credentials by construction: field rules apply when it is redacted."""
    parts = [part.lower() for part in path.replace("\\", "/").split("/") if part]
    if not parts:
        return False
    name = parts[-1]
    if name in _PROJECT_ENV_NAMES or name in _SHELL_RC_NAMES or name in _HOME_CREDENTIAL_FILES:
        return True
    if parts[-2:] in ([".aws", "credentials"], [".aws", "config"]):
        return True
    return (name == "config.yaml" or name.startswith(("config.yaml.good.", "config.yaml.corrupt."))) \
        and ".hermes" in parts[:-1]


def redact_file_text(text: str, path: str, ctx: ToolContext) -> str:
    """File content the agent may write back: masked with sentinels that cannot round-trip."""
    if not text:
        return text
    enabled = parse_bool(ctx.config.get("security.redact_secrets"), True)
    source = Source.SECRET_FILE if is_secret_file(path) else Source.CODE
    return str(Redactor(RedactPolicy(enabled=enabled)).redact(text, Mode(source=source, sentinel=True)))
