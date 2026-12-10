"""Which `.env` lines configure a messaging channel (a bot token, an allowlist, a home channel), so
a new profile can take the launch profile's provider keys without its bots.

The table is data from the old platform registry (the bundled platforms; plugin platforms are not
consulted): a key is a channel key when a platform owns its prefix, or it is a gateway-wide policy.
"""

from __future__ import annotations

import re

_PREFIXES = (
    "A2A_", "API_SERVER_", "BLUEBUBBLES_", "BUZZ_", "DINGTALK_", "DISCORD_", "EMAIL_", "FEISHU_", "GATEWAY_RELAY_",
    "GOOGLE_CHAT_", "HASS_", "HOMEASSISTANT_", "IRC_", "LINE_", "MATRIX_", "MATTERMOST_", "MSGRAPH_WEBHOOK_", "NTFY_",
    "PHOTON_", "QQBOT_", "QQ_", "RAFT_", "RELAY_", "SIGNAL_", "SIMPLEX_", "SLACK_", "SMS_", "TEAMS_", "TELEGRAM_",
    "TWILIO_", "WEBHOOK_", "WECOM_", "WEIXIN_", "WHATSAPP_", "YUANBAO_",
)
_POLICY = frozenset({"GATEWAY_ALLOWED_USERS", "GATEWAY_ALLOW_ALL_USERS"})
_ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def is_channel_key(name: str) -> bool:
    return name in _POLICY or name.startswith(_PREFIXES)


def strip_env(raw: bytes) -> bytes:
    """*raw* without the lines assigning a channel key; unchanged bytes when there is none. A
    rewritten file is the kept lines joined by LF, ending with one when the input did."""
    text = raw.decode("utf-8-sig", errors="replace")
    kept, dropped = [], False
    for line in text.splitlines():
        match = _ASSIGNMENT.match(line)
        if match and is_channel_key(match.group(1)):
            dropped = True
        else:
            kept.append(line)
    if not dropped:
        return raw
    return ("\n".join(kept) + ("\n" if text.endswith("\n") or kept else "")).encode("utf-8")
