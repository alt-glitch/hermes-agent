"""The platforms the gateway can serve, as data (`PlatformSpec`), and their adapters.

Each adapter lives in its own module and is imported only when its platform is configured
(`PlatformSpec.load`). `loopback` is an in-process platform for tests and local tools; `telegram`
speaks the Bot API over HTTPS with the standard library.
"""

from hermes.gateway.adapter import PlatformSpec

SPECS: tuple[PlatformSpec, ...] = (
    PlatformSpec(name="telegram", label="Telegram", factory="hermes.gateway.platforms.telegram:create",
                 env_prefix="TELEGRAM", env=("TELEGRAM_BOT_TOKEN",), allowlist_silences_pairing=True,
                 display={"tool_progress": "off", "busy_ack_detail": False}),
    PlatformSpec(name="slack", label="Slack", factory="hermes.gateway.platforms.slack:create", env_prefix="SLACK",
                 env=("SLACK_BOT_TOKEN",), allowlist_silences_pairing=True, tier="medium",
                 display={"tool_progress": "off", "long_running_notifications": False, "busy_ack_detail": False}),
    PlatformSpec(name="loopback", label="Loopback", factory="hermes.gateway.platforms.loopback:create",
                 env_prefix="LOOPBACK"),
    PlatformSpec(name="email", label="Email", factory="hermes.gateway.platforms.email:create", env_prefix="EMAIL",
                 env=("EMAIL_ADDRESS",), tier="minimal", home_env="EMAIL_HOME_ADDRESS",
                 allowlist_silences_pairing=True),
    PlatformSpec(name="sms", label="SMS (Twilio)", factory="hermes.gateway.platforms.sms:create", env_prefix="SMS",
                 env=("TWILIO_ACCOUNT_SID",), tier="minimal", allowlist_silences_pairing=True),
    PlatformSpec(name="ntfy", label="ntfy", factory="hermes.gateway.platforms.ntfy:create", env_prefix="NTFY",
                 env=("NTFY_TOPIC",), tier=""),
    PlatformSpec(name="irc", label="IRC", factory="hermes.gateway.platforms.irc:create", env_prefix="IRC",
                 env=("IRC_SERVER",), tier=""),
    PlatformSpec(name="discord", label="Discord", factory="hermes.gateway.platforms.discord:create",
                 env_prefix="DISCORD", env=("DISCORD_BOT_TOKEN",), allowlist_silences_pairing=True,
                 display={"reasoning_style": "subtext"}),
    PlatformSpec(name="whatsapp", label="WhatsApp", factory="hermes.gateway.platforms.whatsapp:create",
                 env_prefix="WHATSAPP", env=("WHATSAPP_ENABLED",), tier="medium", allowlist_silences_pairing=True),
    PlatformSpec(name="whatsapp_cloud", label="WhatsApp Business (Cloud)",
                 factory="hermes.gateway.platforms.whatsapp_cloud:create", env_prefix="WHATSAPP_CLOUD",
                 env=("WHATSAPP_CLOUD_PHONE_NUMBER_ID", "WHATSAPP_CLOUD_ACCESS_TOKEN"), tier="low",
                 allowlist_silences_pairing=True),
    PlatformSpec(name="mattermost", label="Mattermost", factory="hermes.gateway.platforms.mattermost:create",
                 env_prefix="MATTERMOST", env=("MATTERMOST_TOKEN",), allowlist_silences_pairing=True, tier="medium"),
    PlatformSpec(name="signal", label="Signal", factory="hermes.gateway.platforms.signal:create", env_prefix="SIGNAL",
                 env=("SIGNAL_HTTP_URL",), tier="low", allowlist_silences_pairing=True),
    PlatformSpec(name="bluebubbles", label="BlueBubbles (iMessage)",
                 factory="hermes.gateway.platforms.bluebubbles:create", env_prefix="BLUEBUBBLES",
                 env=("BLUEBUBBLES_SERVER_URL", "BLUEBUBBLES_PASSWORD"), tier="low", allowlist_silences_pairing=True),
    PlatformSpec(name="line", label="LINE", factory="hermes.gateway.platforms.line:create", env_prefix="LINE",
                 env=("LINE_CHANNEL_ACCESS_TOKEN", "LINE_CHANNEL_SECRET"), tier=""),
    PlatformSpec(name="matrix", label="Matrix", factory="hermes.gateway.platforms.matrix:create",
                 env_prefix="MATRIX", env=("MATRIX_ACCESS_TOKEN", "MATRIX_PASSWORD"), tier="medium",
                 home_env="MATRIX_HOME_ROOM", allowlist_silences_pairing=True),
    PlatformSpec(name="teams", label="Microsoft Teams", factory="hermes.gateway.platforms.teams:create",
                 env_prefix="TEAMS", env=("TEAMS_CLIENT_ID",), extra="teams", tier=""),
    PlatformSpec(name="webhook", label="Webhook", factory="hermes.gateway.platforms.webhook:create",
                 env_prefix="WEBHOOK", env=("WEBHOOK_ENABLED",), tier="minimal"),
    PlatformSpec(name="msgraph_webhook", label="Microsoft Graph Webhook",
                 factory="hermes.gateway.platforms.msgraph_webhook:create", env_prefix="MSGRAPH_WEBHOOK",
                 env=("MSGRAPH_WEBHOOK_ENABLED", "MSGRAPH_WEBHOOK_CLIENT_STATE", "MSGRAPH_WEBHOOK_PORT",
                      "MSGRAPH_WEBHOOK_ACCEPTED_RESOURCES", "MSGRAPH_WEBHOOK_ALLOWED_SOURCE_CIDRS"), tier=""),
    PlatformSpec(name="google_chat", label="Google Chat", factory="hermes.gateway.platforms.google_chat:create",
                 env_prefix="GOOGLE_CHAT", env=("GOOGLE_CHAT_SUBSCRIPTION_NAME", "GOOGLE_CHAT_SUBSCRIPTION",
                                                "GOOGLE_CHAT_HTTP_EVENTS_URL"), extra="google-chat", tier=""),
    PlatformSpec(name="simplex", label="SimpleX Chat", factory="hermes.gateway.platforms.simplex:create",
                 env_prefix="SIMPLEX", env=("SIMPLEX_WS_URL",), tier=""),
    PlatformSpec(name="photon", label="iMessage via Photon", factory="hermes.gateway.platforms.photon:create",
                 env_prefix="PHOTON", env=("PHOTON_PROJECT_ID", "PHOTON_PROJECT_SECRET"), tier="low"),
    PlatformSpec(name="buzz", label="Buzz", factory="hermes.gateway.platforms.buzz:create", env_prefix="BUZZ",
                 env=("BUZZ_RELAY_URL",), tier="medium"),
    PlatformSpec(name="a2a", label="A2A", factory="hermes.gateway.platforms.a2a:create", env_prefix="A2A",
                 env=("A2A_PORT",), tier="",
                 display={"tool_progress": "off", "interim_assistant_messages": False,
                          "long_running_notifications": False, "busy_ack_detail": False}),
    PlatformSpec(name="raft", label="Raft", factory="hermes.gateway.platforms.raft:create", env_prefix="RAFT",
                 env=("RAFT_PROFILE",), tier=""),
)

BY_NAME = {spec.name: spec for spec in SPECS}

__all__ = ["BY_NAME", "SPECS"]
