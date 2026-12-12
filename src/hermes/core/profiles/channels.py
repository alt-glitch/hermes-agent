"""Which settings make a home a messaging channel (a bot token, an allowlist, a home channel, a
platform section, a bot's runtime state), so a new profile can take keys and config without them.

The table is data from the old platform registry (the bundled platforms; plugin platforms are not
consulted): each platform owns the `.env` keys under its prefixes, longest prefix first, and the
gateway-wide policy keys are channel settings too. A prefix a platform shares with a tool
(`EMAIL_` mail scripts, `TWILIO_` telephony, `HASS_` the Home Assistant tools) is a channel key only
while the source home runs that platform, or when the key is a policy key; a fresh profile, with no
source to ask, treats every such key as a channel key.
"""

import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.core.config.env import EnvFile

_OWNERS = (
    ("MSGRAPH_WEBHOOK_", "msgraph_webhook"), ("WECOM_CALLBACK_", "wecom_callback"),
    ("WHATSAPP_CLOUD_", "whatsapp_cloud"), ("HOMEASSISTANT_", "homeassistant"), ("GATEWAY_RELAY_", "relay"),
    ("BLUEBUBBLES_", "bluebubbles"), ("GOOGLE_CHAT_", "google_chat"), ("API_SERVER_", "api_server"),
    ("MATTERMOST_", "mattermost"), ("DINGTALK_", "dingtalk"), ("TELEGRAM_", "telegram"), ("WHATSAPP_", "whatsapp"),
    ("DISCORD_", "discord"), ("SIMPLEX_", "simplex"), ("WEBHOOK_", "webhook"), ("YUANBAO_", "yuanbao"),
    ("FEISHU_", "feishu"), ("MATRIX_", "matrix"), ("PHOTON_", "photon"), ("SIGNAL_", "signal"), ("TWILIO_", "sms"),
    ("WEIXIN_", "weixin"), ("EMAIL_", "email"), ("QQBOT_", "qqbot"), ("RELAY_", "relay"), ("SLACK_", "slack"),
    ("TEAMS_", "teams"), ("WECOM_", "wecom"), ("BUZZ_", "buzz"), ("HASS_", "homeassistant"), ("LINE_", "line"),
    ("NTFY_", "ntfy"), ("RAFT_", "raft"), ("A2A_", "a2a"), ("IRC_", "irc"), ("SMS_", "sms"), ("QQ_", "qqbot"),
)
PLATFORMS = frozenset(pid for _, pid in _OWNERS)
GATEWAY = "gateway"  # the gateway-wide policy, not an adapter
_POLICY = frozenset({"GATEWAY_ALLOWED_USERS", "GATEWAY_ALLOW_ALL_USERS"})
_POLICY_MARKERS = ("_ALLOWED_USERS", "_ALLOW_ALL_USERS", "_ALLOWED_CHATS", "_HOME_CHANNEL", "_HOME_ADDRESS")
# A shared prefix, and the keys whose values all set make the platform run without an explicit switch.
_SHARED = {"email": ("EMAIL_", frozenset({"EMAIL_ADDRESS", "EMAIL_IMAP_HOST", "EMAIL_PASSWORD", "EMAIL_SMTP_HOST"})),
           "homeassistant": ("HASS_", frozenset({"HASS_TOKEN"})), "sms": ("TWILIO_", frozenset({"TWILIO_ACCOUNT_SID"}))}
_OWNER_KEYS = ("multiplex_profiles", "profile_routes")  # the multiplexer's own settings
_STATE = frozenset({"platforms", "pairing", "whatsapp", "gateway", "channel_directory.json", "channel_aliases.json"})
_ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")

type Tree = Mapping[str, object]
"""A parsed config.yaml (`hermes.core.config.yaml.parse`)."""


def platform_of(key: str, running: frozenset[str] | None = None) -> str | None:
    """The platform owning `.env` key *key* (`gateway` for the gateway-wide policy), or None.
    *running* is the shared-prefix platforms the source runs; None counts them all as running."""
    if key in _POLICY:
        return GATEWAY
    pid = next((pid for prefix, pid in _OWNERS if key.startswith(prefix)), None)
    shared = _SHARED.get(pid or "")
    if (pid is not None and shared and running is not None and key.startswith(shared[0]) and pid not in running
            and not any(marker in key for marker in _POLICY_MARKERS)):
        return None  # a tool's key the source never used as a bot
    return pid


def is_channel_key(name: str) -> bool:
    return platform_of(name) is not None


def _records(doc: EnvFile) -> Iterator[tuple[str | None, str]]:
    """Walk complete assignments, including quoted names and multiline values.

    The parser skips comments, whitespace and malformed lines. Keep them too,
    except for unparseable lines starting with a channel assignment.
    """
    def normalized(text: str) -> str:
        # splitlines() also splits a vertical tab or U+2028 inside a value,
        # turning inert text after it into a new assignment.
        return text.replace("\r\n", "\n").replace("\r", "\n").removesuffix("\n")

    def gap(text: str) -> Iterator[tuple[str | None, str]]:
        if not text:
            return
        for line in normalized(text).split("\n"):
            match = _ASSIGNMENT.match(line)
            yield (match.group(1) if match else None), line

    start = 0
    for entry in doc.assignments:
        before = doc.text[start:entry.start].rstrip(" \t")
        yield from gap(before)
        block = doc.text[start + len(before):entry.end]
        yield (entry.name if entry.value is not None else None), normalized(block)
        start = entry.end
    yield from gap(doc.text[start:])


def strip_env(raw: bytes, running: frozenset[str] | None = None) -> bytes:
    """Keep the original bytes when no channels are present. Rewritten files use LF as in main."""
    from hermes.core.config.env import EnvFile

    doc = EnvFile.parse(raw)
    kept, dropped = [], False
    for key, text in _records(doc):
        if key is not None and platform_of(key, running) is not None:
            dropped = True
        else:
            kept.append(text)
    if not dropped:
        return raw
    ending = "\n" if doc.text.endswith(("\n", "\r")) or kept else ""
    return ("\n".join(kept) + ending).encode("utf-8")


def env_keys(raw: bytes) -> Iterator[str]:
    from hermes.core.config.env import EnvFile

    for key, _ in _records(EnvFile.parse(raw)):
        if key is not None:
            yield key


# Non-secret deployment settings consulted by main's profile_env.is_global_env.
# All other process values belong only to the profile running this command.
_GLOBAL = frozenset({
    "HERMES_PROFILE", "HERMES_GATEWAY_LOCK_DIR", "HERMES_MAX_ITERATIONS", "HERMES_API_TIMEOUT",
    "HERMES_REDACT_SECRETS", "HERMES_NOUS_TIMEOUT_SECONDS", "_HERMES_GATEWAY", "HERMES_MANAGED_DIR",
    "PATH", "HOME", "USER", "LANG", "LC_ALL", "TZ", "PWD", "SHELL", "TMPDIR", "VIRTUAL_ENV",
    "PYTHONPATH", "SSL_CERT_FILE", "API_SERVER_ENABLED", "API_SERVER_HOST", "API_SERVER_PORT",
    "API_SERVER_CORS_ORIGINS", "GATEWAY_RELAY_URL", "GATEWAY_RELAY_ENDPOINT",
    "GATEWAY_RELAY_ALLOW_DIRECT_PLATFORMS", "GATEWAY_RELAY_PLATFORMS", "GATEWAY_RELAY_BOT_IDS",
    "GATEWAY_RELAY_ROUTE_KEYS", "GATEWAY_RELAY_INSTANCE_ID", "GATEWAY_RELAY_WAKE_URL",
    "GATEWAY_RELAY_DISPLAY_NAME",
})
_GLOBAL_PREFIXES = ("HERMES_KANBAN_", "HERMES_TELEGRAM_", "TERMINAL_")


def values(raw: bytes, home: Path, launch: Path, environ: Mapping[str, str]) -> dict[str, str]:
    """Resolve the home's own assignments for bot detection, without changing the file being copied."""
    from hermes.core.config.env import EnvFile
    from hermes.core.home import home_key

    if home_key(str(home)) != home_key(str(launch)):
        environ = {k: v for k, v in environ.items() if k in _GLOBAL or k.startswith(_GLOBAL_PREFIXES)}
        environ["HERMES_HOME"] = str(home)
    resolved = EnvFile.parse(raw).resolve(environ)
    return {k: v.strip() for k, v in resolved.items() if v.strip()}


def running(tree: Tree, env: Mapping[str, str]) -> frozenset[str]:
    """The shared-prefix platforms a home runs: switched on in its config.yaml (either nesting), or,
    with no switch there, every enabling key set (non-blank) in its `.env`."""
    found = set()
    gateway = _section(tree, "gateway")
    for pid, (_, enabling) in _SHARED.items():
        switch = None
        for section in (tree.get("platforms"), gateway.get("platforms")):
            block = section.get(pid) if isinstance(section, dict) else None
            if isinstance(block, dict) and "enabled" in block:
                switch = bool(block["enabled"])
                break
        if switch if switch is not None else all((env.get(k) or "").strip() for k in enabling):
            found.add(pid)
    return frozenset(found)


def config_paths(tree: Tree) -> list[tuple[str, ...]]:
    """Where a config.yaml holds platform identity: `platforms`, each platform's own block and the
    multiplexer's settings, at the top and under `gateway`, in the old order."""
    gateway = _section(tree, "gateway")
    paths: list[tuple[str, ...]] = [("platforms",)] if "platforms" in tree else []
    paths += [("gateway", "platforms")] if "platforms" in gateway else []
    for key in _OWNER_KEYS:
        paths += [(key,)] if key in tree else []
        paths += [("gateway", key)] if key in gateway else []
    for pid in sorted(PLATFORMS):
        paths += [(pid,)] if pid in tree else []
        paths += [("gateway", pid)] if pid in gateway else []
    return paths


def configured(tree: Tree, env_raw: bytes, active: frozenset[str]) -> list[str]:
    """The platforms a home has any channel setting for (what a channel-less clone leaves behind)."""
    found = {p for k in env_keys(env_raw) if (p := platform_of(k, active)) not in (None, GATEWAY)}
    for path in config_paths(tree):
        node = tree.get(path[0]) if len(path) == 1 else _section(tree, path[0]).get(path[1])
        if path[-1] == "platforms" and isinstance(node, dict):
            found.update(str(k) for k in node)
        elif path[-1] in PLATFORMS:
            found.add(path[-1])
    return sorted(str(p) for p in found)


def state_entries(home: Path) -> list[Path]:
    """Root entries holding a bot's runtime identity: pairing approvals, device sessions, the
    gateway's ledgers, channel directories, and every `<platform>_*` file or folder."""
    prefixes = tuple(f"{pid}_" for pid in PLATFORMS)
    try:
        return sorted(e for e in home.iterdir() if e.name in _STATE or e.name.startswith(prefixes))
    except OSError:
        return []


def _section(tree: Tree, key: str) -> Tree:
    """The mapping under *key*, or an empty one when it is absent or not a mapping."""
    node = tree.get(key)
    return node if isinstance(node, dict) else {}
