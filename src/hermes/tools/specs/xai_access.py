"""Whether an xAI bearer is at hand, for the availability of the tools that call xAI (x_search, the video
tools). Named by their spec rows and loaded through the registry's seam when a surface is built: reading
`auth.json` takes the network package, which a family's spec module must not import."""

import os
from collections.abc import Mapping

from hermes.tools.net import logins
from hermes.tools.registry.types import SurfaceContext
from hermes.tools.specs import availability


def present(environ: Mapping[str, str], home: str | os.PathLike[str]) -> bool:
    """`XAI_API_KEY`, or the xAI login (or a pooled one) in `auth.json`. An expired login still counts: the
    call names the 401."""
    if (environ.get("XAI_API_KEY") or "").strip():
        return True
    return bool(logins.access_token(logins.login(home, "xai-oauth"))) or any(
        logins.access_token(row) for row in logins.pool(home, "xai-oauth"))


def x_search_available(ctx: SurfaceContext) -> bool:
    return present(ctx.environ, availability.home_path(ctx))
