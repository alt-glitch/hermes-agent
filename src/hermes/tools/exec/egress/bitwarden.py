"""The egress proxy's `credential_source: bitwarden`: one project's secrets read fresh through `bws`.

`proxy.credential_source: bitwarden` promises that a rotated key reaches the proxy on its next start, so this
read never uses a cache, and a shortfall fails loudly instead of falling back to the host's environment
(unless `proxy.allow_env_fallback`). The `bws` call itself is `hermes.secrets.bitwarden`'s, shared with the
start-up secret source; here its failures are the egress setup's.
"""

from collections.abc import Mapping
from pathlib import Path

from hermes.secrets import bitwarden
from hermes.secrets.bitwarden import ProjectId
from hermes.tools.exec.egress.state import EgressError

__all__ = ["ProjectId", "fetch", "project"]


def project(raw: str) -> ProjectId:
    try:
        return bitwarden.project(raw)
    except bitwarden.SecretsError as error:
        raise EgressError(str(error)) from error


def fetch(home: Path, environ: Mapping[str, str], *, access_token: str, project: ProjectId,
          server_url: str = "") -> dict[str, str]:
    """name -> value for every secret of *project* whose name is a valid variable name."""
    try:
        return bitwarden.fetch(home, environ, access_token=access_token, project=project, server_url=server_url)
    except bitwarden.SecretsError as error:
        raise EgressError(str(error)) from error
