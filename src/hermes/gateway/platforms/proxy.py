"""The proxy an adapter dials through, as `main`'s gateway chose it (`gateway/platforms/base.py`
`resolve_proxy_url`): the platform's own variable (`TELEGRAM_PROXY`, `DISCORD_PROXY`, ...) from the profile's
environment, then the adapter's own setting (Telegram's `proxy_url`), then, only while `gateway.trust_env` is on
(the default), the generic `HTTPS_PROXY` / `HTTP_PROXY` / `ALL_PROXY`; none when `NO_PROXY` exempts one of the
hosts the adapter dials (`hermes.core.proxy`). `trust_env: false` is for a gateway that inherits a proxy it must
not use (a scheduled task picking up a desktop VPN's `HTTP_PROXY`).
"""

from collections.abc import Iterable

from hermes.core import proxy
from hermes.gateway.config import PlatformSettings


def resolve(settings: PlatformSettings, variable: str | None = None, *, configured: object = None,
            hosts: Iterable[str] = ()) -> str | None:
    """The proxy URL for *settings*' platform, normalized (`socks://` -> `socks5://`, `host:port` -> `http://`),
    or None to dial directly."""
    value = ((settings.env(variable) or "") if variable else "").strip() or str(configured or "").strip()
    if not value:
        if not settings.trust_env:
            return None
        value = proxy.first(settings.secrets)
    url = proxy.normalize(value)
    return None if url and proxy.bypassed(hosts, settings.secrets) else url
