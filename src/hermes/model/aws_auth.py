"""AWS request authorization over plain HTTP: Signature Version 4 and Bedrock API keys.

`sign` is pure (the clock and the credentials are arguments), so AWS's published test vectors and
botocore's output check it byte for byte. `credentials` and `region` read only the environment and the
two shared files they are pointed at, when called. Sources botocore also walks and this module does
not: SSO, `credential_process`, assume-role profiles, web identity, the container and instance
metadata endpoints. A profile that names one of them gets a `ModelError` saying so, never a silent
unsigned request.
"""
from __future__ import annotations

import configparser
import datetime
import hashlib
import hmac
import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.core.endpoint import Endpoint
from hermes.model.errors import ModelError, classify

DEFAULT_REGION = "us-east-1"
SERVICE = "bedrock"  # bedrock-runtime's signing name
ALGORITHM = "AWS4-HMAC-SHA256"
# botocore's list: hop-by-hop and tracing headers a proxy may rewrite, so a signature over them breaks.
UNSIGNED_HEADERS = frozenset({
    "authorization", "baggage", "connection", "expect", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "traceparent", "tracestate", "trailer", "transfer-encoding", "upgrade", "user-agent", "x-amzn-trace-id",
})
UNSUPPORTED_SOURCES = ("sso_session", "sso_start_url", "credential_process", "role_arn", "web_identity_token_file")
_RUNTIME_HOST = re.compile(r"^bedrock-runtime(?:-fips)?\.([a-z0-9-]+)\.amazonaws\.com$")


@dataclass(frozen=True, slots=True)
class Credentials:
    access_key: str
    secret_key: str = field(repr=False)
    token: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True)
class Bearer:
    """A Bedrock API key (`AWS_BEARER_TOKEN_BEDROCK`): sent as-is, outranks any IAM credential."""

    token: str = field(repr=False)


def signs(endpoint: Endpoint) -> bool:
    """Bedrock's runtime host: every request to it carries AWS authorization."""
    return endpoint.host.startswith(("bedrock-runtime.", "bedrock-runtime-fips.")) and endpoint.host.endswith(
        ".amazonaws.com")


# Signing -----------------------------------------------------------------------------------------


def sign(method: str, url: str, headers: Mapping[str, str], body: bytes, credentials: Credentials, region: str,
         service: str, now: datetime.datetime) -> dict[str, str]:
    """*headers* plus `Host`, `X-Amz-Date`, the session token and `Authorization` for this request."""
    stamp = now.astimezone(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    parts = urllib.parse.urlsplit(url)
    out = {name: value for name, value in headers.items() if name.lower() not in ("authorization", "x-amz-date",
                                                                                   "x-amz-security-token")}
    if not any(name.lower() == "host" for name in out):
        out["Host"] = _host(parts)
    out["X-Amz-Date"] = stamp
    if credentials.token:
        out["X-Amz-Security-Token"] = credentials.token
    signed = _canonical_headers(out)
    names = ";".join(signed)
    canonical = "\n".join((
        method.upper(), _canonical_path(parts.path), _canonical_query(parts.query),
        "".join(f"{name}:{value}\n" for name, value in signed.items()), names, hashlib.sha256(body).hexdigest()))
    scope = f"{stamp[:8]}/{region}/{service}/aws4_request"
    to_sign = "\n".join((ALGORITHM, stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()))
    key = _hmac(f"AWS4{credentials.secret_key}".encode(), stamp[:8])
    for part in (region, service, "aws4_request"):
        key = _hmac(key, part)
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    out["Authorization"] = f"{ALGORITHM} Credential={credentials.access_key}/{scope}, SignedHeaders={names}, " \
                           f"Signature={signature}"
    return out


def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


def _host(parts: urllib.parse.SplitResult) -> str:
    host = parts.hostname or ""
    default = {"http": 80, "https": 443}.get(parts.scheme)
    return host if parts.port in (None, default) else f"{host}:{parts.port}"


def _canonical_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Lowercased names in order, repeated names joined by commas, runs of spaces folded to one."""
    merged: dict[str, list[str]] = {}
    for name, value in headers.items():
        lowered = name.lower().strip()
        if lowered not in UNSIGNED_HEADERS:
            merged.setdefault(lowered, []).append(" ".join(str(value).split()))
    return {name: ",".join(merged[name]) for name in sorted(merged)}


def _canonical_path(path: str) -> str:
    """Dot segments and empty segments removed, then every byte but `/` and `~` escaped once more: a
    service other than S3 signs the path as sent, encoded again (`%3A` signs as `%253A`)."""
    if not path:
        return "/"
    segments: list[str] = []
    for segment in path.split("/"):
        if segment == "..":
            if segments:
                segments.pop()
        elif segment and segment != ".":
            segments.append(segment)
    normalized = "/" + "/".join(segments) + ("/" if path.endswith("/") and segments else "")
    return urllib.parse.quote(normalized, safe="/~")


def _canonical_query(query: str) -> str:
    """Pairs as sent, sorted by name then value (the URL already carries their escapes)."""
    if not query:
        return ""
    pairs = sorted(tuple(pair.partition("=")[::2]) for pair in query.split("&"))
    return "&".join(f"{name}={value}" for name, value in pairs)


# Where the credentials come from ---------------------------------------------------------------------


def authorize(method: str, url: str, headers: Mapping[str, str], body: bytes, environ: Mapping[str, str],
              now: datetime.datetime) -> dict[str, str]:
    """*headers* with the authorization a Bedrock request needs, from *environ* and the shared files."""
    found = credentials(environ)
    if isinstance(found, Bearer):
        return {**{k: v for k, v in headers.items() if k.lower() != "authorization"},
                "Authorization": f"Bearer {found.token}"}
    match = _RUNTIME_HOST.match(urllib.parse.urlsplit(url).hostname or "")
    region_name = match.group(1) if match else region(environ)
    return sign(method, url, headers, body, found, region_name, SERVICE, now)


def credentials(environ: Mapping[str, str], home: Path | None = None) -> Credentials | Bearer:
    """The Bedrock API key, else the key pair in the environment, else the profile's keys in the shared
    credentials file, then the config file. Raises an auth `ModelError` when none is usable."""
    if token := environ.get("AWS_BEARER_TOKEN_BEDROCK", "").strip():
        return Bearer(token)
    key, secret = environ.get("AWS_ACCESS_KEY_ID", "").strip(), environ.get("AWS_SECRET_ACCESS_KEY", "").strip()
    if key and secret:
        token = environ.get("AWS_SESSION_TOKEN", "").strip() or environ.get("AWS_SECURITY_TOKEN", "").strip()
        return Credentials(key, secret, token)
    profile = environ.get("AWS_PROFILE", "").strip() or environ.get("AWS_DEFAULT_PROFILE", "").strip() or "default"
    for section in (_section(_shared(environ, home, "credentials"), profile, config=False),
                    _section(_shared(environ, home, "config"), profile, config=True)):
        key, secret = section.get("aws_access_key_id", ""), section.get("aws_secret_access_key", "")
        if key and secret:
            return Credentials(key, secret, section.get("aws_session_token", ""))
        if unsupported := [name for name in UNSUPPORTED_SOURCES if section.get(name)]:
            raise _refused(f"AWS profile {profile!r} uses {unsupported[0]}, which Hermes cannot sign with: "
                           "export AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY (e.g. `aws configure "
                           "export-credentials --format env`) or set AWS_BEARER_TOKEN_BEDROCK")
    raise _refused("no AWS credentials: set AWS_BEARER_TOKEN_BEDROCK, or AWS_ACCESS_KEY_ID and "
                   "AWS_SECRET_ACCESS_KEY, or AWS_PROFILE naming a profile with keys in ~/.aws/credentials")


def region(environ: Mapping[str, str], config: Mapping[str, Any] | None = None, home: Path | None = None) -> str:
    """Config `bedrock.region`, else AWS_REGION, AWS_DEFAULT_REGION, the profile's `region` in the
    shared config file, else us-east-1."""
    bedrock = (config or {}).get("bedrock")
    if isinstance(bedrock, Mapping) and str(bedrock.get("region") or "").strip():
        return str(bedrock["region"]).strip()
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION"):
        if value := environ.get(name, "").strip():
            return value
    profile = environ.get("AWS_PROFILE", "").strip() or environ.get("AWS_DEFAULT_PROFILE", "").strip() or "default"
    return _section(_shared(environ, home, "config"), profile, config=True).get("region") or DEFAULT_REGION


def runtime_url(region_name: str) -> str:
    return f"https://bedrock-runtime.{region_name}.amazonaws.com"


def _shared(environ: Mapping[str, str], home: Path | None, kind: str) -> Path | None:
    variable = "AWS_SHARED_CREDENTIALS_FILE" if kind == "credentials" else "AWS_CONFIG_FILE"
    if named := environ.get(variable, "").strip():
        return Path(named).expanduser()
    base = home or (Path(environ["HOME"]) if environ.get("HOME") else
                    Path(environ["USERPROFILE"]) if environ.get("USERPROFILE") else None)
    return base / ".aws" / kind if base else None


def _section(path: Path | None, profile: str, *, config: bool) -> dict[str, str]:
    """One profile's keys; the config file spells every profile but `default` as `[profile name]`."""
    if path is None:
        return {}
    parser = configparser.RawConfigParser(default_section="\x00")
    try:
        parser.read_string(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, configparser.Error):
        return {}
    names = [profile] if not config or profile == "default" else [f"profile {profile}", profile]
    for name in names:
        if parser.has_section(name):
            return {key.lower(): value.strip() for key, value in parser.items(name)}
    return {}


def _refused(message: str) -> ModelError:
    return ModelError(classify(401, message))
