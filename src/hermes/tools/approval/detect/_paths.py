"""Path classes the rules ask about, each a test on one word (lowercased, home spelled `~`).

`$HOME` reads as `~` and `$HERMES_HOME` as `~/.hermes` (the lexer does that), and an absolute
home is folded to them before parsing, so one spelling per place is enough here.
"""

from __future__ import annotations

import re

from hermes.tools.approval.detect._rx import lazy

_SHELL_RC = (".bashrc", ".zshrc", ".profile", ".bash_profile", ".zprofile")
_CREDENTIALS = (".netrc", ".pgpass", ".npmrc", ".pypirc")
_HOME_SECRETS = (".aws/credentials", ".git-credentials", ".config/gh/hosts.yml", ".docker/config.json",
                 ".kube/config")
_STORE_FILES = ("state.db",)
_STORE_DIRS = ("sessions", "browser-profile", "webapp", "mcp-tokens", "vault", "pairing", "platforms/pairing",
               "whatsapp/session", "platforms/whatsapp/session", "matrix/store", "platforms/matrix/store",
               "backend_migration")
_HERMES_DIR_RE = lazy(r"~/\.hermes/(?:profiles/[^/]+/)?")
_WORD = lazy(r"[a-z0-9_]")
SYSTEM_DIRS = ("home", "root", "etc", "usr", "var", "bin", "sbin", "boot", "lib")


def _bounded(rest: str) -> bool:
    """Whether a name ends at `rest` the way `\\b` ends it."""
    return not rest or not _WORD.match(rest[0])


def ssh(p: str) -> bool:
    return p == "~/.ssh" or p.startswith("~/.ssh/")


def shell_rc(p: str, exact: bool = False) -> bool:
    for rc in _SHELL_RC:
        if p.startswith("~/" + rc):
            rest = p[len(rc) + 2:]
            if (not rest) if exact else _bounded(rest):
                return True
    return False


def credential_file(p: str, exact: bool = False) -> bool:
    for name in _CREDENTIALS:
        if p.startswith("~/" + name):
            rest = p[len(name) + 2:]
            if (not rest) if exact else _bounded(rest):
                return True
    return False


def hermes_file(p: str, name: str, exact: bool = False) -> bool:
    """`~/.hermes/<name>` or a profile's own, `name` being `.env`, `.op.env` or `config.yaml`."""
    m = _HERMES_DIR_RE.match(p)
    if m is None:
        return False
    rest = p[m.end():]
    names = (".env", ".op.env") if name == ".env" else (name,)
    return any(rest.startswith(n) and ((not rest[len(n):]) if exact else _bounded(rest[len(n):])) for n in names)


def system_config(p: str) -> bool:
    return p.startswith("/etc/") or bool(re.match(r"/private/(?:etc|var|tmp|home)/", p))


def project_env(p: str) -> bool:
    base = p.rsplit("/", 1)[-1]
    return base == ".env" or (base.startswith(".env.") and len(base) > 5)


def project_config(p: str) -> bool:
    return p.rsplit("/", 1)[-1] == "config.yaml"


def sensitive_target(p: str) -> bool:
    """main's write targets for tee / `>` / cp: system config, a disk, ssh, Hermes env/config, rc, credentials."""
    return (system_config(p) or p.startswith("/dev/sd") or ssh(p) or hermes_file(p, ".env")
            or hermes_file(p, "config.yaml") or shell_rc(p) or credential_file(p))


_RC = r"~/\.(?:bashrc|zshrc|profile|bash_profile|zprofile|netrc|pgpass|npmrc|pypirc)(?![a-z0-9_])"
USER_IN = lazy(r"~/\.ssh(?:/|$)|" + _RC)
HERMES_IN = lazy(r"~/\.hermes/(?:profiles/[^/]+/)?(?:\.op\.env|\.env|config\.yaml)(?![a-z0-9_])")
# `sensitive_target` anywhere in a word (`main` reads `tee x/etc/hosts` and `tee "~/.ssh/k"` alike).
SENSITIVE_IN = lazy(r"/etc/|/private/(?:etc|var|tmp|home)/|/dev/sd|~/\.ssh(?:/|$)"
                    r"|~/\.hermes/(?:profiles/[^/]+/)?(?:\.op\.env|\.env|config\.yaml)(?![a-z0-9_])|" + _RC)


def user_sensitive(p: str) -> bool:
    return ssh(p) or shell_rc(p) or credential_file(p)


def home_create_target(p: str) -> bool:
    """touch / mkdir / ln targets: the named file must end the word (`~/.bashrc.bak` is a sibling)."""
    return (p.startswith("~/.ssh/") or p == "~/.ssh" or shell_rc(p, exact=True) or credential_file(p, exact=True)
            or hermes_file(p, ".env", exact=True) or hermes_file(p, "config.yaml", exact=True))


def secret_file(p: str) -> bool:
    if ssh(p) or hermes_file(p, ".env") or credential_file(p) or project_env(p.rstrip("\"'")):
        return True
    if any(p.startswith("~/" + s) and _bounded(p[len(s) + 2:]) for s in _HOME_SECRETS):
        return True
    if p.startswith(("/etc/shadow", "/etc/passwd")) and _bounded(p[11:]):
        return True
    return bool(re.search(r"(?<![a-z0-9_])id_(?:rsa|ed25519|ecdsa|dsa)(?![a-z0-9_])", p))


def hermes_home_bare(p: str) -> bool:
    return p.rstrip("*").rstrip("/") in ("~/.hermes",)


def _store_rest(p: str) -> str | None:
    if not p.startswith("~/.hermes/"):
        return None
    return p[len("~/.hermes/"):]


def hermes_store_file(p: str) -> bool:
    """A protected store or a path inside one (state.db and its sidecars, sessions/x, vault/...)."""
    rest = _store_rest(p)
    if rest is None:
        return False
    if rest in ("state.db", "state.db-wal", "state.db-shm", "state.db-journal"):
        return True
    return any(rest == d or rest.startswith(d + "/") for d in _STORE_DIRS)


def hermes_store_root(p: str) -> bool:
    """An overwrite target: a store file, a credential directory or anything in it, or `sessions/` itself."""
    rest = _store_rest(p)
    if rest is None:
        return False
    if rest in ("state.db", "state.db-wal", "state.db-shm", "state.db-journal", "sessions", "sessions/"):
        return True
    return any(rest == d or rest.startswith(d + "/") for d in _STORE_DIRS if d != "sessions")


def root_collapse(p: str) -> bool:
    """`/`, `//`, `/.`, `/./..`, `/*`: after the root, only components of dots and globs (`/...`
    is a directory named `...`)."""
    return p.startswith("/") and _collapses(p)


def _collapses(rest: str) -> bool:
    return not rest.strip("/.*") and "..." not in rest.replace("*", "/")


def drive_root(p: str) -> bool:
    """`c:/`, `c:\\`, `c:/*`, `c:/*.*`, `c:/./..`: the root of a drive."""
    p = p.replace("\\", "/")
    if not re.match(r"[a-z]:/", p):
        return False
    return not p[2:].strip("/.*")  # Windows drops trailing dots, so `C:/....` is the root too


def system_dir(p: str) -> bool:
    """A protected system root (`/etc`, `/usr/`, `/var/*`, `/etc/../`) or the root itself."""
    m = re.match(r"/+(" + "|".join(SYSTEM_DIRS) + r")(?=[/*.]|$)", p)
    if m is None:
        return False
    rest = p[m.end():]
    return _collapses(rest)


def home_dir(p: str) -> bool:
    return p.startswith("~") and _collapses(p[1:])


def raw_device(p: str) -> bool:
    return re.match(r"/dev/(?:sd|nvme|hd|mmcblk|vd|xvd)[a-z0-9]*$", p) is not None
