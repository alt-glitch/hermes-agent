"""Runtime ownership and shared logins stay out of clones and portable profiles."""

import re
from collections.abc import Iterable
from pathlib import Path

# HERMES_SHARED_AUTH_DIR may place this store anywhere in a home. Include
# lock files, writer backups and partial writes under the same name.
_SHARED = re.compile(r"\.?(?:nous_auth|guest_handoff)\.(?:json|lock)(?:\..+)?", re.IGNORECASE)

# A clone must never inherit a running process's leases, endpoint tokens or browser identity.
_RUNTIME = {
    ".": {"gateway.pid", "gateway_state.json", "gateway.lock", "gateway.lock.lock", "gateway.lock.lease",
          "gateway.parked", "gateway.restart", "processes.json"},
    "shared": set(),
    "rpc": {"endpoint.json", "endpoint.json.lock", "busy"},
    "gateway": {"loopback.json", "loopback.json.lock"},
    "bot-desktop": {"launcher.pid", "env", "rfb.sock", "lease.json", "lease.lock"},
    "bot-desktop/browser-profile": {"devtoolsactiveport", "singletonlock", "singletoncookie", "singletonsocket"},
    "runtime": {"provider-plugins"},
}


OS_CREDENTIALS = (".ssh", ".aws", ".gnupg", ".kube", ".docker", ".azure", ".config/gh", ".config/gcloud", ".envrc")
# A named profile's credential stores and recovery copies, relative to its home, matched case-folded
# as the path or any ancestor of it.
_PRIVATE = tuple(tuple(store.casefold().split("/")) for store in (
    "auth.json", "auth/google_oauth.json", ".env", ".op.env", "npmrc", ".anthropic_oauth.json", "google_token.json",
    "google_oauth_pending.json", "google_client_secret.json", "google_chat_user_tokens",
    "google_chat_user_client_secret.json", "google_chat_user_oauth_pending.json", "google_chat_user_token.json",
    "google_chat_user_oauth_pending", "slack_tokens.json", "honcho.json", "mem0.json", "webhook_subscriptions.json",
    "teams_pipeline_store.json", "mcp-tokens", "vault", "pairing", "platforms/pairing", "whatsapp/session",
    "platforms/whatsapp/session", "matrix/store", "platforms/matrix/store", "backend_migration", "browser-profile",
    "browser_auth", "bot-desktop", "webapp", "browser-profiles", "browser_profiles", "feishu_comment_pairing.json",
    "bws_cache.json", "bws_cache.enc.json", "op_cache.json", "photon-sidecar.json", "cache/bws_cache.json",
    "cache/bws_cache.enc.json", "cache/op_cache.json", "runtime/photon-sidecar.json",
    "workspace/meetings/node_token.json", "weixin/accounts", ".copilot_jwt.json", "proxy", "chrome-debug", "home",
    "backups", "state-snapshots", "backend_migration.json", "gateway-connections.json",
    "gateway-connection-tokens.json", *OS_CREDENTIALS,
))
# Copies writers leave beside a store at the home's top. A hand-named `config.yaml.<note>` is the
# user's and ships (scrubbed); only the writers' own backup names are left out.
_STORE_COPY = re.compile(
    r"auth\.json\..+|\.env\.bak.*|gateway-connections?(?:-tokens)?\.json\..+"
    r"|config\.yaml\.(?:bak-\d{8}t\d{6}z(?:\.\d+)?|bak\.\d+|corrupt\..*|bak-pre-migrate-.*)")


def credential_store(parts: tuple[str, ...]) -> bool:
    folded = tuple(part.casefold() for part in parts)
    if len(folded) == 1 and _STORE_COPY.fullmatch(folded[0]):
        return True
    return any(folded[:len(store)] == store for store in _PRIVATE)


def holds_credential_store(parts: tuple[str, ...]) -> bool:
    """A strict ancestor of a credential store (`platforms` holds `platforms/pairing`), matched case-folded."""
    folded = tuple(part.casefold() for part in parts)
    return any(len(store) > len(folded) and store[:len(folded)] == folded for store in _PRIVATE)


def reserved_memory_path(name: str) -> bool:
    """A provider can use its own private JSON store, never another profile store or runtime."""
    flat = f"{name}.json"
    return (name in _RUNTIME or name in _RUNTIME["."] or flat in _RUNTIME["."]
            or any(store[0] == name for store in _PRIVATE)
            or shared_login(name) or shared_login(flat)
            or (flat not in {"honcho.json", "mem0.json"} and credential_store((flat,))))


def shared_login(name: str) -> bool:
    return _SHARED.fullmatch(name) is not None


def runtime(home: Path, directory: Path, entries: Iterable[str]) -> set[str]:
    """Match known locations relative to the home. Never follow a linked
    runtime directory to remove files that belong to another agent."""
    folder = directory.relative_to(home).as_posix().casefold()
    if folder not in _RUNTIME:
        return set()
    skipped = set()
    for entry in entries:
        name = entry.casefold()
        if name in _RUNTIME[folder] or ((Path(folder) / name).as_posix() in _RUNTIME
                                        and (directory / entry).is_symlink()):
            skipped.add(entry)
    return skipped
