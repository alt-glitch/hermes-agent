"""RoomLink grants and capability catalogs: what lets an agent on one gateway be a member of a group chat hosted on
another (main's gateway/hosted_room_peer.py, gateway/hosted_room_execution_policy.py).

The MEMBER's gateway mints a grant for one seat of one room (`groups.peer.invite`) and is the only one that can verify
it: the token is the canonical JSON of its claims and an HMAC-SHA256 under a secret that never leaves that install
(`.room-link-grant-secret`, 32 bytes). The room's home keeps the token and presents it on every member call. The
catalog is what the member's gateway advertises about itself (its install id, protocol, the execution policy a
remote turn runs under, the endpoint to reach it), sealed by a digest the home pins when the seat is registered.

Byte-compatible with main on purpose: a grant is signed by the member's install and outlives an upgrade of either
side, so a rewrite gateway must read main's tokens and catalogs and write ones main reads.
"""

import base64
import contextlib
import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import secrets
import stat
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from hermes.core.fs import FileLock, atomic_write
from hermes.core.json import JsonObject, JsonValue
from hermes.tools.approval.policy import parse_mode

PROTOCOL_VERSION = 2
"""main's RoomLink protocol: v2 grants carry the room authority and member lineage."""
POLICY_VERSION = 1
MAX_TOKEN_BYTES = 16 * 1024
MAX_DISPATCH_GRANT_TTL = 24 * 60 * 60
"""Seconds a grant may start member turns."""
MAX_STATUS_GRANT_TTL = 30 * 24 * 60 * 60
"""Seconds a grant (and its renewals) may read status, answer approvals and stop."""
MAX_POLICY_TOOLSETS = 128
MAX_POLICY_ITERATIONS = (1 << 53) - 1
SECRET_FILE = ".room-link-grant-secret"

type Permission = Literal["approve", "dispatch", "status", "stop"]
type ApprovalMode = Literal["manual", "smart", "off"]
type Security = Literal["tls", "loopback"]

PERMISSIONS: tuple[Permission, ...] = ("approve", "dispatch", "status", "stop")
_SCOPE = ("grant_id", "room_id", "home_install_id", "authority_gateway_id", "authority_epoch", "member_id",
          "target_install_id", "target_profile")
_CLAIMS = frozenset({"version", *_SCOPE, "execution_policy_digest", "permissions", "issued_at", "expires_at"})
_RENEWABLE_CLAIMS = _CLAIMS | {"status_expires_at"}
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,255}$")
_POLICY_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
"""main's hosted_rooms_common.IDENTIFIER_RE, which names a policy's profile and toolsets."""
_DIGEST = re.compile(r"^[0-9a-f]{64}$")


class GrantError(ValueError):
    """A grant, catalog or execution policy that is malformed, forged, expired or out of scope."""


class Unprompted(GrantError):
    """A profile whose approvals are off: a turn another install starts must never run unprompted."""


def canonical(value: JsonValue) -> bytes:
    """main's `compact_json`: sorted keys, no spaces, ASCII escapes; what every digest and signature covers."""
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except ValueError as error:
        raise GrantError("room grant encoding is invalid") from error


def _strings(values: Iterable[str]) -> list[JsonValue]:
    return [*values]


def _identifier(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise GrantError(f"{field} must be a string")
    value = value.strip()
    if not _IDENTIFIER.fullmatch(value):
        raise GrantError(f"{field} is invalid")
    return value


def _policy_name(value: object, field: str) -> str:
    text = str(value or "").strip()
    if not _POLICY_NAME.fullmatch(text):
        raise GrantError(f"{field} is invalid")
    return text


def _digest(value: object, field: str) -> str:
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise GrantError(f"{field} must be a sha256 digest")
    return value


def _positive(value: object, field: str, high: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or (high is not None and value > high):
        raise GrantError(f"{field} must be a positive integer")
    return value


@dataclass(frozen=True, slots=True)
class ExecutionPolicy:
    """What a remote member turn may do on the member's gateway, signed into its catalog and every grant: the toolsets
    its API server offers (always with `bot_room`), its approval mode and its turn limit."""

    target_profile: str
    enabled_toolsets: tuple[str, ...]
    approval_mode: ApprovalMode
    max_iterations: int
    policy_digest: str

    @classmethod
    def of(cls, target_profile: str, toolsets: Iterable[str], approval_mode: ApprovalMode,
           max_iterations: int) -> ExecutionPolicy:
        """The policy a profile's own config gives (main's `execution_policy_mapping`)."""
        unsigned: JsonObject = {
            "version": POLICY_VERSION, "target_profile": _policy_name(target_profile, "target_profile"),
            "enabled_toolsets": _strings(sorted({*toolsets, "bot_room"})), "approval_mode": approval_mode,
            "max_iterations": min(max_iterations, MAX_POLICY_ITERATIONS)}
        return cls.parse({**unsigned, "policy_digest": hashlib.sha256(canonical(unsigned)).hexdigest()})

    @classmethod
    def parse(cls, value: object) -> ExecutionPolicy:
        if not isinstance(value, Mapping) or set(value) != {"version", "target_profile", "enabled_toolsets",
                                                            "approval_mode", "max_iterations", "policy_digest"}:
            raise GrantError("execution policy fields are invalid")
        if value["version"] != POLICY_VERSION:
            raise GrantError("execution policy version is unsupported")
        raw = value["enabled_toolsets"]
        if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_POLICY_TOOLSETS:
            raise GrantError("enabled_toolsets are invalid")
        toolsets = tuple(sorted(_policy_name(item, "enabled_toolset") for item in raw))
        if len(set(toolsets)) != len(toolsets) or "bot_room" not in toolsets:
            raise GrantError("enabled_toolsets are invalid")
        mode = str(value["approval_mode"] or "").strip().lower()
        if mode not in ("manual", "smart", "off"):
            raise GrantError("approval_mode is invalid")
        policy = cls(_policy_name(value["target_profile"], "target_profile"), toolsets, mode,
                     _positive(value["max_iterations"], "max_iterations", MAX_POLICY_ITERATIONS), "")
        digest = hashlib.sha256(canonical(policy._unsigned())).hexdigest()
        if str(value["policy_digest"] or "").strip().lower() != digest:
            raise GrantError("policy_digest does not match the execution policy")
        return cls(policy.target_profile, toolsets, policy.approval_mode, policy.max_iterations, digest)

    def _unsigned(self) -> JsonObject:
        return {"version": POLICY_VERSION, "target_profile": self.target_profile,
                "enabled_toolsets": _strings(self.enabled_toolsets), "approval_mode": self.approval_mode,
                "max_iterations": self.max_iterations}

    def mapping(self) -> JsonObject:
        return {**self._unsigned(), "policy_digest": self.policy_digest}


_UNLIMITED = frozenset({"none", "null", "unlimited", "infinite", "infinity", "inf", "∞", "-1", "0"})


def turn_limit(raw: object) -> int:
    """`agent.max_turns` as a remote turn's iteration cap (main's `resolve_turn_limit` capped for JSON): unset, a bool,
    an unknown type, nonsense text, zero or below, or an "unlimited" spelling is no limit. An infinite or NaN number
    is no limit too (main fails to build the catalog for it)."""
    if raw is None or isinstance(raw, bool):
        return MAX_POLICY_ITERATIONS
    if isinstance(raw, int | float):
        number = int(raw) if math.isfinite(raw) else 0
    elif isinstance(raw, str):
        text = raw.strip().lower()
        if not text or text in _UNLIMITED:
            return MAX_POLICY_ITERATIONS
        try:
            number = int(text)
        except ValueError:
            try:
                number = int(float(text))
            except (ValueError, OverflowError):
                return MAX_POLICY_ITERATIONS
    else:
        return MAX_POLICY_ITERATIONS
    return MAX_POLICY_ITERATIONS if number <= 0 else min(number, MAX_POLICY_ITERATIONS)


def policy_for(target_profile: str, toolsets: Iterable[str], *, approvals_mode: object,
               max_turns: object) -> ExecutionPolicy:
    """The policy a profile's own config gives a remote member turn (main's `execution_policy_mapping`): the API
    server platform's *toolsets*, its `approvals.mode` and its `agent.max_turns` (the raw values, as the config's
    `ApprovalsSection` and `AgentSection` read them)."""
    mode = parse_mode("manual" if approvals_mode is None else approvals_mode)
    return ExecutionPolicy.of(target_profile, toolsets, mode.value, turn_limit(max_turns))


def link_url(value: object) -> tuple[str, Security]:
    """A RoomLink endpoint and how it is protected: HTTPS anywhere, plain HTTP only toward this machine (main's
    `validate_room_link_url`)."""
    raw = str(value or "").strip().rstrip("/")
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").rstrip(".").lower()
        _ = parts.port   # a malformed or out-of-range port raises here
    except ValueError as error:
        raise GrantError("target_url is invalid") from error
    if not host or parts.username is not None or parts.password is not None:
        raise GrantError("target_url is invalid")
    if parts.query or parts.fragment:
        raise GrantError("target_url must not include query or fragment")
    if parts.scheme.lower() == "https":
        return raw, "tls"
    if parts.scheme.lower() != "http":
        raise GrantError("target_url must use https")
    try:
        loopback = host == "localhost" or host.endswith(".localhost") or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if loopback:
        return raw, "loopback"
    raise GrantError("target_url must use https outside the local machine")


type Endpoint = JsonObject
"""`{"available": true, "url", "transport_security"}` or `{"available": false, "reason"}`."""

LINK_MODES = ("direct", "overlay", "relay", "pull", "desktop")
_CATALOG = frozenset({"installation_id", "protocol_versions", "link_modes", "persistent_process", "text", "attachments",
                      "execution_policy", "catalog_digest"})


def endpoint(url: str | None) -> Endpoint:
    """What a gateway advertises for its configured RoomLink URL (main's `local_room_link_endpoint`)."""
    if not str(url or "").strip():
        return {"available": False, "reason": "not_configured"}
    try:
        checked, security = link_url(url)
    except GrantError:
        return {"available": False, "reason": "invalid_configuration"}
    return {"available": True, "url": checked, "transport_security": security}


def served_endpoint(profile: str, *, own: str | None, root: str | None, override: str | None,
                    multiplexed: bool) -> Endpoint:
    """The endpoint a catalog for the served *profile* advertises (main's `served_room_link_endpoint`). The default
    profile advertises the configured URL (`HERMES_ROOM_LINK_URL` *override*, else its `gateway.room_link_url`). A
    named profile with its own `gateway.room_link_url` (and no override) advertises that; else it inherits the
    gateway's listener as its `/p/<profile>` mirror, so its grant answers only on its own routes. A single-profile
    gateway never advertises the root's listener: it neither serves that profile nor holds its secret (bb18fc3f10).
    *own*: the profile's setting; *root*: the root profile's."""
    if profile == "default":
        return endpoint(override if override is not None else own)
    if override is None and own and own.strip():
        return endpoint(own)
    inherited = str((override if override is not None else (root if multiplexed else None)) or "").strip()
    if not inherited:
        return {"available": False, "reason": "not_configured"}
    return endpoint(f"{inherited.rstrip('/')}/p/{profile}")


def _parse_endpoint(value: object) -> Endpoint:
    if not isinstance(value, Mapping) or not isinstance(value.get("available"), bool):
        raise GrantError("endpoint capability is invalid")
    if not value["available"]:
        if set(value) != {"available", "reason"}:
            raise GrantError("endpoint capability is invalid")
        return {"available": False, "reason": _identifier(value["reason"], "endpoint.reason")}
    if set(value) != {"available", "url", "transport_security"}:
        raise GrantError("endpoint capability is invalid")
    url, security = link_url(value["url"])
    if value["transport_security"] != security:
        raise GrantError("endpoint transport_security does not match its URL")
    return {"available": True, "url": url, "transport_security": security}


@dataclass(frozen=True, slots=True)
class Catalog:
    """What a gateway says about itself to a room that seats one of its agents (main's `GatewayRoomCatalog`)."""

    installation_id: str
    protocol_versions: tuple[int, ...]
    link_modes: tuple[str, ...]
    persistent_process: bool
    text: bool
    attachments: bool
    policy: ExecutionPolicy
    digest: str
    endpoint: Endpoint | None

    @classmethod
    def of(cls, installation_id: str, policy: ExecutionPolicy, advertised: Endpoint, *,
           persistent_process: bool) -> Catalog:
        """This gateway's catalog for one served profile (main's `catalog_mapping`): direct links only, text only,
        never for a profile whose approvals are off (a remote turn must not run unprompted)."""
        if policy.approval_mode == "off":
            raise Unprompted("remote room execution requires manual or smart approvals")
        value: JsonObject = {
            "installation_id": _identifier(installation_id, "installation_id"), "protocol_versions": [PROTOCOL_VERSION],
            "link_modes": ["direct"], "persistent_process": persistent_process, "text": True, "attachments": False,
            "execution_policy": policy.mapping(), "endpoint": dict(advertised)}
        value["catalog_digest"] = hashlib.sha256(canonical(value)).hexdigest()
        return cls.parse(value)

    @classmethod
    def parse(cls, value: object) -> Catalog:
        if not isinstance(value, Mapping):
            raise GrantError("capability catalog must be an object")
        missing, unknown = _CATALOG - set(value), set(value) - _CATALOG - {"endpoint"}
        if missing:
            raise GrantError(f"capability catalog missing fields: {', '.join(sorted(missing))}")
        if unknown:
            raise GrantError(f"capability catalog unknown fields: {', '.join(sorted(unknown))}")
        versions = value["protocol_versions"]
        modes = value["link_modes"]
        if not isinstance(versions, list) or not versions:
            raise GrantError("protocol_versions must be a non-empty list")
        if not isinstance(modes, list) or not modes:
            raise GrantError("link_modes must be a non-empty list")
        if any(mode not in LINK_MODES for mode in modes):
            raise GrantError("link_modes contains an unsupported mode")
        for field in ("persistent_process", "text", "attachments"):
            if not isinstance(value[field], bool):
                raise GrantError(f"{field} must be a boolean")
        catalog = cls(
            _identifier(value["installation_id"], "installation_id"),
            tuple(sorted({_positive(v, "protocol_version") for v in versions})), tuple(dict.fromkeys(modes)),
            value["persistent_process"], value["text"], value["attachments"],
            ExecutionPolicy.parse(value["execution_policy"]), _digest(value["catalog_digest"], "catalog_digest"),
            _parse_endpoint(value["endpoint"]) if "endpoint" in value else None)
        unsigned = {k: v for k, v in catalog.mapping().items() if k != "catalog_digest"}
        if not hmac.compare_digest(hashlib.sha256(canonical(unsigned)).hexdigest(), catalog.digest):
            raise GrantError("catalog_digest does not match the catalog")
        return catalog

    def mapping(self) -> JsonObject:
        value: JsonObject = {
            "installation_id": self.installation_id, "protocol_versions": [*self.protocol_versions],
            "link_modes": _strings(self.link_modes), "persistent_process": self.persistent_process, "text": self.text,
            "attachments": self.attachments, "execution_policy": self.policy.mapping(), "catalog_digest": self.digest}
        if self.endpoint is not None:
            value["endpoint"] = dict(self.endpoint)
        return value


@dataclass(frozen=True, slots=True, kw_only=True)
class Seat:
    """The one room seat a grant is for: which room (and the authority that hosts it now), which member, and the
    agent on this gateway that sits in it."""

    room_id: str
    home_install_id: str
    authority_gateway_id: str
    authority_epoch: int
    member_id: str
    target_install_id: str
    target_profile: str


def issue(secret: bytes, seat: Seat, *, grant_id: str, policy_digest: str, issued_at: float, ttl: float = 3600,
          status_ttl: float | None = None, status_expires_at: float | None = None,
          permissions: Iterable[Permission] = PERMISSIONS) -> str:
    """A bearer token for *seat* that only this install can verify (main's `issue_room_grant`): it starts member turns
    for *ttl* seconds and reads status, answers approvals and stops until its status horizon."""
    if len(secret) < 32:
        raise GrantError("room grant secret must be at least 32 bytes")
    horizon = issued_at + (ttl if status_ttl is None else status_ttl) if status_expires_at is None \
        else status_expires_at
    if (not math.isfinite(issued_at) or ttl <= 0 or ttl > MAX_DISPATCH_GRANT_TTL or not math.isfinite(horizon)
            or horizon < issued_at + ttl or horizon > issued_at + MAX_STATUS_GRANT_TTL):
        raise GrantError("room grant lifetime is invalid")
    allowed = sorted(set(permissions))
    if not allowed or not set(allowed) <= set(PERMISSIONS):
        raise GrantError("room grant permissions are invalid")
    scope = {"grant_id": grant_id, **asdict(seat)}
    claims: JsonObject = {
        "version": PROTOCOL_VERSION,
        **{name: (_positive(scope[name], name) if name == "authority_epoch" else _identifier(scope[name], name))
           for name in _SCOPE},
        "execution_policy_digest": _digest(policy_digest, "execution_policy_digest"), "permissions": _strings(allowed),
        "issued_at": issued_at, "expires_at": issued_at + ttl, "status_expires_at": horizon}
    encoded = canonical(claims)
    token = f"{_b64(encoded)}.{_b64(hmac.new(secret, encoded, hashlib.sha256).digest())}"
    if len(token.encode("ascii")) > MAX_TOKEN_BYTES:
        raise GrantError("room grant is too large")
    return token


MAX_PROMPT_BYTES = 256 * 1024
_DISPATCH_NAMES = ("protocol_version", "room_id", "home_install_id", "authority_gateway_id", "authority_epoch",
                   "member_id", "target_install_id", "target_profile", "task_id", "execution_generation",
                   "source_event_seq", "cancellation_scope_id", "capability_digest", "execution_policy_digest",
                   "trace_id")


@dataclass(frozen=True, slots=True, kw_only=True)
class Dispatch:
    """One attempt of one member turn, as the room's home sends it with the grant (main's `HostedMemberDispatch`):
    the seat, the task and its generation, the prompt and the digests the home pinned when it seated the member."""

    protocol_version: int
    room_id: str
    home_install_id: str
    authority_gateway_id: str
    authority_epoch: int
    member_id: str
    target_install_id: str
    target_profile: str
    task_id: str
    execution_generation: int
    source_event_seq: int
    cancellation_scope_id: str
    capability_digest: str
    execution_policy_digest: str
    trace_id: str
    prompt: str
    prompt_digest: str

    @classmethod
    def parse(cls, value: object) -> Dispatch:
        """Exactly main's fields, checked as main checks them (its messages too: the API answers them)."""
        if not isinstance(value, Mapping):
            raise GrantError("dispatch must be an object")
        required = {*_DISPATCH_NAMES, "prompt", "prompt_digest"}
        if missing := required - set(value):
            raise GrantError(f"dispatch missing fields: {', '.join(sorted(missing))}")
        if unknown := set(value) - required:
            raise GrantError(f"dispatch unknown fields: {', '.join(sorted(map(str, unknown)))}")
        prompt = value["prompt"]
        if not isinstance(prompt, str) or not prompt.strip():
            raise GrantError("prompt must be a non-empty string")
        if len(prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
            raise GrantError("prompt is too large")
        prompt_digest = _digest(value["prompt_digest"], "prompt_digest")
        if not hmac.compare_digest(hashlib.sha256(prompt.encode("utf-8")).hexdigest(), prompt_digest):
            raise GrantError("prompt_digest does not match prompt")
        def name(field: str) -> str:
            return _identifier(value[field], field)

        def number(field: str) -> int:
            return _positive(value[field], field)

        return cls(protocol_version=number("protocol_version"), room_id=name("room_id"),
                   home_install_id=name("home_install_id"), authority_gateway_id=name("authority_gateway_id"),
                   authority_epoch=number("authority_epoch"), member_id=name("member_id"),
                   target_install_id=name("target_install_id"), target_profile=name("target_profile"),
                   task_id=name("task_id"), execution_generation=number("execution_generation"),
                   source_event_seq=number("source_event_seq"), cancellation_scope_id=name("cancellation_scope_id"),
                   capability_digest=_digest(value["capability_digest"], "capability_digest"),
                   execution_policy_digest=_digest(value["execution_policy_digest"], "execution_policy_digest"),
                   trace_id=name("trace_id"), prompt=prompt, prompt_digest=prompt_digest)

    def mapping(self) -> JsonObject:
        return {**asdict(self)}


def verify(secret: bytes, token: str, dispatch: Dispatch, now: float) -> JsonObject:
    """The claims of a grant that may start exactly this *dispatch* (main's `verify_room_grant`): live for dispatch,
    the same protocol, the same seat and the execution policy it was minted under."""
    claims = decode(secret, token, "dispatch", now)
    if claims["version"] != dispatch.protocol_version:
        raise GrantError("room grant protocol does not match dispatch")
    if any(claims.get(name) != getattr(dispatch, name) for name in (*_SCOPE[1:], "execution_policy_digest")):
        raise GrantError("room grant scope does not match dispatch")
    return claims


def _claims_of(token: str) -> tuple[bytes, bytes]:
    encoded, dot, signature = token.partition(".")
    if not dot:
        raise GrantError("room grant is invalid")
    return _unb64(encoded), _unb64(signature)


def decode(secret: bytes, token: object, permission: Permission, now: float) -> JsonObject:
    """The claims of a grant this install signed, if it is live and allows *permission* (main's `decode_room_grant`).
    Starting a turn needs the dispatch lifetime; status, approvals and stop live until the status horizon."""
    if not isinstance(token, str) or len(token.encode("utf-8")) > MAX_TOKEN_BYTES:
        raise GrantError("room grant is invalid")
    encoded, signature = _claims_of(token)
    if not hmac.compare_digest(hmac.new(secret, encoded, hashlib.sha256).digest(), signature):
        raise GrantError("room grant signature is invalid")
    try:
        claims = json.loads(encoded.decode("ascii"))
    except ValueError as error:
        raise GrantError("room grant payload is invalid") from error
    if not isinstance(claims, dict) or frozenset(claims) not in (_CLAIMS, _RENEWABLE_CLAIMS):
        raise GrantError("room grant fields are invalid")
    if not math.isfinite(now):
        raise GrantError("room grant clock is invalid")
    issued, expires = _seconds(claims["issued_at"]), _seconds(claims["expires_at"])
    horizon = _seconds(claims.get("status_expires_at", claims["expires_at"]))
    if issued is None or expires is None or horizon is None:
        raise GrantError("room grant lifetime is invalid")
    if not (all(map(math.isfinite, (issued, expires, horizon))) and issued < expires <= horizon):
        raise GrantError("room grant lifetime is invalid")
    if now < issued - 30 or now >= (horizon if permission != "dispatch" else expires):
        raise GrantError("room grant is expired or not active")
    allowed = claims.get("permissions")
    if not isinstance(allowed, list) or permission not in allowed:
        raise GrantError("room grant does not allow this operation")
    return claims


def _seconds(value: object) -> float | None:
    """A claim's time as main's `float(...)` reads it: a number (a bool too) or numeric text; None for the rest."""
    if not isinstance(value, int | float | str):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _unverified(token: str) -> JsonObject | None:
    """The claims as written, without checking the signature: only for scheduling and for refusing to act on another
    room's grant, never for trust."""
    try:
        claims = json.loads(_claims_of(token)[0].decode("ascii"))
    except (ValueError, TypeError, AttributeError):
        return None
    return claims if isinstance(claims, dict) else None


def hard_expiry(token: str, now: float) -> float:
    """When the grant and every renewal of it are dead; an unreadable one counts as living the longest horizon."""
    claims = _unverified(token)
    if claims is None or "expires_at" not in claims:
        return now + MAX_STATUS_GRANT_TTL
    found = _seconds(claims.get("status_expires_at", claims["expires_at"]))
    return now + MAX_STATUS_GRANT_TTL if found is None else found


def matches_seat(token: str, *, room_id: str, member_id: str, home_install_id: str, authority_gateway_id: str,
                 authority_epoch: int) -> bool:
    """Whether a grant names this room seat (main's `room_grant_matches_scope`): a refused registration must never
    revoke another group's grant."""
    claims = _unverified(token)
    expected = {"room_id": room_id, "member_id": member_id, "home_install_id": home_install_id,
                "authority_gateway_id": authority_gateway_id, "authority_epoch": authority_epoch}
    return claims is not None and all(claims.get(k) == v for k, v in expected.items())


def dispatch_expiry(token: str) -> float | None:
    """When a grant stops starting member turns (its `expires_at`), read without the secret; None if unreadable."""
    claims = _unverified(token)
    return _seconds(claims.get("expires_at")) if claims is not None else None


def needs_refresh(token: str, now: float, leeway: float = 5 * 60) -> bool:
    """Whether a grant can no longer start a turn within *leeway* seconds (an unreadable one: yes)."""
    claims = _unverified(token)
    expires = _seconds(claims.get("expires_at")) if claims is not None else None
    return expires is None or now + max(0.0, leeway) >= expires


def secret(root: Path, *, create: bool) -> bytes | None:
    """This install's grant-signing key, derived from `<root>/.room-link-grant-secret` (32 random bytes, owner-only;
    main's `gateway_room_grant_secret`). Reading a capability never creates the file (main cf4adea747): only minting
    a grant does, with *create*; two gateways minting at once keep the first one's (no-clobber publish, 307c24e1d6)."""
    path = root / SECRET_FILE
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        if not create:
            return None
        root.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileExistsError):
            atomic_write(path, secrets.token_bytes(32), mode=0o600, create_only=True)
        data = path.read_bytes()
    if len(data) != 32:
        raise GrantError("gateway RoomLink secret is invalid")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        path.chmod(0o600)
    return hmac.new(data, b"hermes-hosted-room-installation-grant-v1", hashlib.sha256).digest()


def secret_available(root: Path) -> bool:
    """Whether this install has, or could mint, its grant secret, without minting it."""
    try:
        return len((root / SECRET_FILE).read_bytes()) == 32
    except FileNotFoundError:
        parent = root if root.exists() else next((p for p in root.parents if p.exists()), root)
        return os.access(parent, os.W_OK | os.X_OK)
    except OSError:
        return False


INSTALL_ID_FILE = "install_id"
_INSTALL_ID = re.compile(r"^[0-9a-f]{32}$")


def install_identity(root: Path) -> str | None:
    """The install's stable identity as room authorities name it, `install:<id>` (main's
    `hosted_rooms.local_authority_gateway_id` over `hermes_cli.install_identity`): `<root>/install_id` holds 32 hex
    characters, minted once on a missing or malformed file and never on a read failure. None when it can be neither
    read nor written: an id that changed with every start would orphan every grant this install minted."""
    path = root / INSTALL_ID_FILE

    def existing() -> tuple[str | None, bool]:
        try:
            text = path.read_text(encoding="utf-8-sig").strip().lower()
        except FileNotFoundError:
            return None, True
        except (OSError, UnicodeDecodeError):
            return None, False
        return (text, False) if _INSTALL_ID.fullmatch(text) else (None, True)

    found, mint = existing()
    if found is None and mint:
        try:
            root.mkdir(parents=True, exist_ok=True)
            with FileLock(root / ".install_id.lock"):
                found, mint = existing()
                if found is None and mint:
                    atomic_write(path, uuid.uuid4().hex + "\n", mode=0o600)
                    found, _ = existing()
        except OSError:
            return None
    return f"install:{found}" if found else None
