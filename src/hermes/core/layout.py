"""Paths inside a Hermes home, as their own type, and the home's layout written down once.

`HomePath` is a `pathlib.Path` known to lie inside a home (a `NewType`: free, and accepted wherever
a `Path` is). It is made only by `home_path(home, *parts)`, which takes relative parts and refuses
`..`, an absolute part, an empty part or a NUL, or by the named functions below. A function that
writes Hermes' own files takes a `HomePath`; a path a user typed stays a `Path` and cannot be
passed there without going through `home_path`, which is where an escape would be caught.

The names are the user's on-disk contract (the `HERMES_HOME` layout `main` defined); this module is
the one place they are spelled.
"""

import os
from pathlib import Path
from typing import Final, NewType

HomePath = NewType("HomePath", Path)


class OutsideHome(ValueError):
    """A path part that would leave the home (or name nothing)."""


def home_path(home: os.PathLike[str] | str, *parts: str) -> HomePath:
    """*parts* below *home*. Each part may hold `/` separators; none may be empty, `.`, `..`,
    absolute, or hold a NUL or a backslash (a Windows separator would escape on Windows only)."""
    base = Path(os.fspath(home))
    pieces: list[str] = []
    for part in parts:
        if not isinstance(part, str) or not part or part.startswith("/") or "\x00" in part or "\\" in part:
            raise OutsideHome(f"{part!r} is not a relative path inside the home")
        for piece in part.split("/"):
            if piece in ("", ".", "..") or (len(piece) >= 2 and piece[1] == ":"):
                raise OutsideHome(f"{part!r} is not a relative path inside the home")
            pieces.append(piece)
    return HomePath(base.joinpath(*pieces))


# --- the layout of one profile home (`HERMES_HOME`, or `<root>/profiles/<name>`) -----------------

CONFIG_YAML: Final = "config.yaml"
ENV_FILE: Final = ".env"
AUTH_JSON: Final = "auth.json"
STATE_DB: Final = "state.db"
SOUL_MD: Final = "SOUL.md"

# File readers, remote terminal workers and delivery apply the same list to every profile.
PROJECT_ENV_NAMES: Final = frozenset({".env", ".env.local", ".env.development", ".env.production", ".env.test",
                                     ".env.staging", ".envrc"})
HOME_CREDENTIAL_FILES: Final = frozenset({".netrc", "_netrc", ".pgpass", ".npmrc", ".pypirc", ".git-credentials"})
CREDENTIAL_FILES: Final = (
    AUTH_JSON, "auth.json.corrupt", "auth.lock", ".anthropic_oauth.json", ENV_FILE, ".op.env",
    "webhook_subscriptions.json", "auth/google_oauth.json", "bws_cache.json", "bws_cache.enc.json", "op_cache.json",
    "photon-sidecar.json", "google_token.json", "google_client_secret.json", "google_oauth_pending.json",
    "cache/bws_cache.json", "cache/bws_cache.enc.json", "cache/op_cache.json", "runtime/photon-sidecar.json",
)
CREDENTIAL_DIRS: Final = (
    "mcp-tokens", "vault", "pairing", "platforms/pairing", "whatsapp/session", "platforms/whatsapp/session",
    "matrix/store", "platforms/matrix/store", "backend_migration",
)
CONNECTOR_DOWNLOADS: Final = "downloads/connectors"

# What the user or a tool hands the agent as a file: a sandboxed terminal (docker) sees these directories of the
# profile home, read-only, at the same place under `SANDBOX_HOME`, so a path the agent is given opens there too
# (`main` terminal_backends/credential_files.py `_CACHE_DIRS`: #69575 images, #76577 attachments, #110174
# composer pastes; and `cache/terminal-output`, where a long command's whole output is saved).
SANDBOX_STAGING: Final = (
    "attachments", "images", "composer-pastes", "cache/documents", "cache/images", "cache/audio", "cache/videos",
    "cache/screenshots", "cache/web", "cache/delegation", "cache/spillover", "cache/pruned", "cache/generated",
    "cache/terminal-output",
)
SANDBOX_HOME: Final = "/root/.hermes"


def config_yaml(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, CONFIG_YAML)


def env_file(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, ENV_FILE)


def auth_json(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, AUTH_JSON)


def state_db(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, STATE_DB)


def soul_md(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, SOUL_MD)


def backups(home: os.PathLike[str] | str) -> HomePath:
    """`backups/`: copies Hermes takes before changing a user's file (left out of full backups)."""
    return home_path(home, "backups")


def config_backups(home: os.PathLike[str] | str) -> HomePath:
    """`backups/config/`: bounded copies of `config.yaml` (`config.yaml.<reason>.<stamp>`)."""
    return home_path(home, "backups", "config")


def state_backups(home: os.PathLike[str] | str) -> HomePath:
    """`backups/state/`: the copy of `state.db` taken before an upgrade changes it."""
    return home_path(home, "backups", "state")


def logs(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "logs")


def sessions(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "sessions")


def memories(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "memories")


def skills(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "skills")


def cache(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "cache")


def cron(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "cron")


def cron_jobs(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "cron", "jobs.json")


def cron_executions(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "cron", "executions.db")


def cron_deliveries(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "cron", "deliveries.db")


def cron_output(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "cron", "output")


def projects_db(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "projects.db")


def plugins(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "plugins")


def gateway_state(home: os.PathLike[str] | str) -> HomePath:
    return home_path(home, "gateway_state.json")


# --- the root (shared by every profile of one installation) --------------------------------------


def profiles(root: os.PathLike[str] | str) -> HomePath:
    return home_path(root, "profiles")


def kanban_db(root: os.PathLike[str] | str) -> HomePath:
    """The default board (`<root>/kanban.db`); other boards are `kanban_board_db(root, slug)`."""
    return home_path(root, "kanban.db")


def kanban_board_db(root: os.PathLike[str] | str, slug: str) -> HomePath:
    return home_path(root, "kanban", "boards", slug, "kanban.db")
