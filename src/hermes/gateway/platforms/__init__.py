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
    PlatformSpec(name="loopback", label="Loopback", factory="hermes.gateway.platforms.loopback:create",
                 env_prefix="LOOPBACK"),
    PlatformSpec(name="discord", label="Discord", factory="hermes.gateway.platforms.discord:create",
                 env_prefix="DISCORD", env=("DISCORD_BOT_TOKEN",), allowlist_silences_pairing=True,
                 display={"reasoning_style": "subtext"}),
    PlatformSpec(name="mattermost", label="Mattermost", factory="hermes.gateway.platforms.mattermost:create",
                 env_prefix="MATTERMOST", env=("MATTERMOST_TOKEN",), allowlist_silences_pairing=True, tier="medium"),
)

BY_NAME = {spec.name: spec for spec in SPECS}

__all__ = ["BY_NAME", "SPECS"]
