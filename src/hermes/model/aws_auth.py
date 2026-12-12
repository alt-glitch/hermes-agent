"""AWS authorization for Bedrock requests, through botocore (boto3's core, as `main` signs and finds credentials).

`sign` is botocore's Signature Version 4 over the exact bytes and URL a request sends. `credentials` is a Bedrock
API key (`AWS_BEARER_TOKEN_BEDROCK`, sent as a Bearer token), else the key pair in the given environment, else
botocore's credential chain for the profile it names: the shared files, SSO, `credential_process`, assume-role,
web identity, the container and instance metadata endpoints. The process's own `AWS_ACCESS_KEY_ID` is never used
in place of the given environment's (a profile's scope): botocore's environment provider is left out.
This module is imported only for a Bedrock host (botocore is the `bedrock` extra, `main`'s).
"""

import datetime
import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import botocore.session
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials, ReadOnlyCredentials
from botocore.exceptions import BotoCoreError

from hermes.core.endpoint import Endpoint
from hermes.core.paths import expand_user
from hermes.model.errors import ModelError, classify

__all__ = ["Bearer", "Credentials", "authorize", "credentials", "region", "runtime_url", "sign", "signs"]

DEFAULT_REGION = "us-east-1"
SERVICE = "bedrock"  # bedrock-runtime's signing name
_RUNTIME_HOST = re.compile(r"^bedrock-runtime(?:-fips)?\.([a-z0-9-]+)\.amazonaws\.com$")
_STAMP = "%Y%m%dT%H%M%SZ"


@dataclass(frozen=True, slots=True)
class Bearer:
    """A Bedrock API key (`AWS_BEARER_TOKEN_BEDROCK`): sent as-is, outranks any IAM credential."""

    token: str = field(repr=False)


def signs(endpoint: Endpoint) -> bool:
    """Bedrock's runtime host: every request to it carries AWS authorization."""
    return endpoint.host.startswith(("bedrock-runtime.", "bedrock-runtime-fips.")) and endpoint.host.endswith(
        ".amazonaws.com")


class _SignedAt(SigV4Auth):
    """botocore's SigV4 at a given instant (botocore reads the clock itself; the instant is ours to pass)."""

    def __init__(self, credentials: Credentials | ReadOnlyCredentials, service: str, region: str,
                 now: datetime.datetime) -> None:
        super().__init__(credentials, service, region)
        self.now = now

    def add_auth(self, request: AWSRequest) -> None:
        request.context["timestamp"] = self.now.astimezone(datetime.UTC).strftime(_STAMP)
        self._modify_request_before_signing(request)
        canonical = self.canonical_request(request)
        self._inject_signature_to_request(request, self.signature(self.string_to_sign(request, canonical), request))


def sign(method: str, url: str, headers: Mapping[str, str], body: bytes,
         credentials: Credentials | ReadOnlyCredentials, region: str, service: str,
         now: datetime.datetime) -> dict[str, str]:
    """*headers* plus `X-Amz-Date`, the session token and `Authorization` for this request."""
    request = AWSRequest(method=method.upper(), url=url, data=body, headers={
        name: value for name, value in headers.items()
        if name.lower() not in ("authorization", "x-amz-date", "x-amz-security-token")})
    _SignedAt(credentials, service, region, now).add_auth(request)
    return dict(request.headers.items())


def authorize(method: str, url: str, headers: Mapping[str, str], body: bytes, environ: Mapping[str, str],
              now: datetime.datetime) -> dict[str, str]:
    """*headers* with the authorization a Bedrock request needs, from *environ* and the profile it names."""
    found = credentials(environ)
    if isinstance(found, Bearer):
        return {**{k: v for k, v in headers.items() if k.lower() != "authorization"},
                "Authorization": f"Bearer {found.token}"}
    match = _RUNTIME_HOST.match(urllib.parse.urlsplit(url).hostname or "")
    region_name = match.group(1) if match else region(environ)
    return sign(method, url, headers, body, found, region_name, SERVICE, now)


def credentials(environ: Mapping[str, str], home: Path | None = None) -> ReadOnlyCredentials | Credentials | Bearer:
    """The Bedrock API key, else the key pair in the environment, else botocore's chain for the profile.
    Raises an auth `ModelError` when none is usable."""
    if token := environ.get("AWS_BEARER_TOKEN_BEDROCK", "").strip():
        return Bearer(token)
    key, secret = environ.get("AWS_ACCESS_KEY_ID", "").strip(), environ.get("AWS_SECRET_ACCESS_KEY", "").strip()
    if key and secret:
        token = environ.get("AWS_SESSION_TOKEN", "").strip() or environ.get("AWS_SECURITY_TOKEN", "").strip()
        return Credentials(key, secret, token or None)
    profile = _profile(environ)
    try:
        found = _session(profile, *_files(environ, home)).get_credentials()
        frozen = found.get_frozen_credentials() if found is not None else None
    except BotoCoreError as error:
        raise _refused(f"AWS profile {profile or 'default'!r}: {error}") from error
    if frozen is None or not frozen.access_key:
        raise _refused("no AWS credentials: set AWS_BEARER_TOKEN_BEDROCK, or AWS_ACCESS_KEY_ID and "
                       "AWS_SECRET_ACCESS_KEY, or AWS_PROFILE naming a profile botocore can sign with "
                       "(keys, SSO, credential_process, a role)")
    return frozen


def region(environ: Mapping[str, str], config: Mapping[str, object] | None = None, home: Path | None = None) -> str:
    """Config `bedrock.region`, else AWS_REGION, AWS_DEFAULT_REGION, the profile's `region`, else us-east-1."""
    bedrock = (config or {}).get("bedrock")
    if isinstance(bedrock, Mapping) and str(bedrock.get("region") or "").strip():
        return str(bedrock["region"]).strip()
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION"):
        if value := environ.get(name, "").strip():
            return value
    try:
        scoped = _session(_profile(environ), *_files(environ, home)).get_scoped_config()
    except BotoCoreError:
        return DEFAULT_REGION
    return str(scoped.get("region") or DEFAULT_REGION)


def runtime_url(region_name: str) -> str:
    return f"https://bedrock-runtime.{region_name}.amazonaws.com"


def _profile(environ: Mapping[str, str]) -> str | None:
    return environ.get("AWS_PROFILE", "").strip() or environ.get("AWS_DEFAULT_PROFILE", "").strip() or None


def _files(environ: Mapping[str, str], home: Path | None) -> tuple[Path, Path]:
    """Resolve both files in the supplied environment before looking up a cached session."""
    base = home or Path(environ.get("HOME") or environ.get("USERPROFILE") or Path.home())

    def shared(name: str, default: str) -> Path:
        filename = environ.get(name, "").strip()
        if not filename:
            return (base / ".aws" / default).absolute()
        expanded = expand_user(filename, {"HOME": str(base), "USERPROFILE": str(base)})
        return Path(expanded).absolute()

    return shared("AWS_CONFIG_FILE", "config"), shared("AWS_SHARED_CREDENTIALS_FILE", "credentials")


@cache
def _session(profile: str | None, config_file: Path, credentials_file: Path) -> botocore.session.Session:
    """One botocore session per profile and files, kept so refreshable credentials (SSO, roles) refresh."""
    session = botocore.session.Session()
    session.set_config_variable("config_file", str(config_file))
    session.set_config_variable("credentials_file", str(credentials_file))
    if profile:
        session.set_config_variable("profile", profile)
    else:
        # An unset instance variable falls through to the host's AWS_PROFILE. A store
        # override keeps botocore's implicit default even when no [default] section exists.
        session.get_component("config_store").set_config_variable("profile", None)
    session.get_component("credential_provider").remove("env")
    return session


def _refused(message: str) -> ModelError:
    return ModelError(classify(401, message))
