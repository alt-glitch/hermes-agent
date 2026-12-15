"""The member side of RoomLink on the gateway's API (main's gateway/platforms/api_server_room_grants.py): a room hosted
on another gateway asks this one for a grant that seats one of its agents, reads what this gateway offers, renews the
grant and gives it back.

- `POST /v1/room-members/invitations` (the API key): mint a grant for the served profile and reserve its seat for the
  room authority that asked; 201 with the grant, the catalog and both horizons.
- `GET /v1/room-members/capabilities` (`Authorization: HermesRoom <grant>`, status): the live catalog.
- `POST /v1/room-members/grants/refresh` (dispatch): a fresh dispatch lifetime inside the grant's status horizon, only
  while this profile's execution policy is the one the grant was minted under.
- `POST /v1/room-members/grants/revoke` (status, idempotent): fence every grant of the seat issued so far.

A grant answers only on its own profile's routes (`/p/<target_profile>/`), and only while its seat's reservation is live
and unrevoked. Answers, codes and statuses are main's, so a home gateway of either version reads them.
"""

import asyncio
import json
import sqlite3
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from hermes.core.config.store import ConfigStore
from hermes.core.json import JsonObject
from hermes.core.units import EpochSeconds, epoch_seconds
from hermes.gateway.bots import grants
from hermes.gateway.bots.grants import GrantError, Permission
from hermes.gateway.listener.server import Request, Response
from hermes.store.room_grants import Outranked, RoomGrants, Scope
from hermes.tools.toolsets import Facts, Table, platform_toolsets

if TYPE_CHECKING:
    from hermes.gateway.process.runtime import Runtime

PREFIX = "/v1/room-members/"
_IDENTITY = ("room_id", "home_install_id", "authority_gateway_id", "authority_epoch", "member_id")
_SEAT = (*_IDENTITY, "target_install_id", "target_profile")
_STORE_FAILURES = (sqlite3.Error, OSError)


class Renew(ValueError):
    """A validly signed grant that was revoked or superseded: the home must ask for a new one (main's
    `RoomGrantReauthorizationRequired`)."""


class _BadBody(Exception):
    def __init__(self, response: Response) -> None:
        self.response = response


@dataclass(frozen=True, slots=True)
class _Local:
    profile: str
    install_id: str


class RoomMembers:
    """The four grant routes of one served profile's API."""

    def __init__(self, runtime: Runtime, answer: Callable[[int, Any], Response]) -> None:
        self.runtime = runtime
        self._json = answer
        self.grants = RoomGrants(runtime.home.root)

    async def handle(self, request: Request, path: str, *, keyed: bool) -> Response | None:
        """The answer for a room-member route, or None for a path that is not one. *keyed*: the request carries the
        API key (only an invitation needs it; the rest authenticate with their grant)."""
        match request.method, path.removeprefix(PREFIX):
            case "POST", "invitations":
                return await self._invitation(request, keyed=keyed)
            case "GET", "capabilities":
                return await asyncio.to_thread(self._capabilities, request)
            case "POST", "grants/refresh":
                return await asyncio.to_thread(self._refresh, request)
            case "POST", "grants/revoke":
                return await asyncio.to_thread(self._revoke, request)
            case _:
                return None

    # -- routes ------------------------------------------------------------------------------------------------------

    async def _invitation(self, request: Request, *, keyed: bool) -> Response:
        if not keyed:
            return self._json(401, {"error": {"message": "Invalid gateway API key (API_SERVER_KEY)",
                                              "type": "gateway_auth_error", "code": "gateway_auth_failed"}})
        try:
            body = self._body(request)
        except _BadBody as bad:
            return bad.response
        if set(body) - {*_IDENTITY, "grant_id", "ttl_seconds", "status_ttl_seconds"} or not set(_IDENTITY) <= set(body):
            return self._error(400, "Invitation is missing required room authority fields.", "invalid_request_error",
                               "invalid_room_invitation")
        try:
            invitation = await asyncio.to_thread(self.invite, body)
        except (*_STORE_FAILURES, RuntimeError, TypeError, ValueError, Outranked) as error:
            return self._error(400, str(error), "invalid_request_error", "invalid_room_invitation")
        return self._json(201, {"object": "hermes.room_member.invitation", **invitation})

    def invite(self, body: Mapping[str, Any]) -> JsonObject:
        """Mint and reserve one grant for this profile (main's `_issue_invitation`; also `groups.peer.invite`)."""
        local = self._local(None)
        ttl = float(body.get("ttl_seconds", 3600))
        if not 60 <= ttl <= 24 * 60 * 60:
            raise ValueError("ttl_seconds must be between 60 and 86400")
        status_ttl = float(body.get("status_ttl_seconds", ttl))
        if not ttl <= status_ttl <= 30 * 24 * 60 * 60:
            raise ValueError("status_ttl_seconds must be at least ttl_seconds and no more than 2592000")
        catalog = self._catalog(local)
        key = self._secret(create=True)
        seat = grants.Seat(room_id=str(body["room_id"]), home_install_id=str(body["home_install_id"]),
                           authority_gateway_id=str(body["authority_gateway_id"]),
                           authority_epoch=int(body["authority_epoch"]), member_id=str(body["member_id"]),
                           target_install_id=local.install_id, target_profile=local.profile)
        token = grants.issue(key, seat, grant_id=str(body.get("grant_id") or f"grant-{uuid.uuid4().hex}"),
                             policy_digest=catalog.policy.policy_digest, issued_at=time.time(), ttl=ttl,
                             status_ttl=status_ttl)
        claims = grants.decode(key, token, "status", time.time())
        self.grants.reserve(_scope(claims), _hard_expiry(claims), time.time())
        return {"grant": token, "target_profile": local.profile, "catalog": catalog.mapping(),
                "expires_at": _time(claims, "expires_at"), "status_expires_at": _time(claims, "status_expires_at")}

    def _capabilities(self, request: Request) -> Response:
        try:
            claims = self._claims(request, "status")
            local = self._local(claims)
            catalog = self._catalog(local)
        except Exception as error:  # every failure of a grant check is the grant's answer, as main's route gives it
            return self._refused(error)
        return self._json(200, {"object": "hermes.room_member.capabilities", **{k: claims[k] for k in _IDENTITY},
                                "target_profile": local.profile, "catalog": catalog.mapping()})

    def _refresh(self, request: Request) -> Response:
        try:
            body = self._body(request)
        except _BadBody as bad:
            return bad.response
        if set(body) - {"ttl_seconds"}:
            return self._error(400, "Grant refresh accepts only ttl_seconds.", "invalid_request_error",
                               "invalid_room_grant_refresh")
        try:
            claims = self._claims(request, "dispatch")   # a status-only bearer never mints dispatch authority
            local = self._local(claims)
            now = time.time()
            horizon = _hard_expiry(claims)
            requested = float(body.get("ttl_seconds", grants.MAX_DISPATCH_GRANT_TTL))
            if horizon - now <= 0 or requested <= 0:
                raise ValueError("room grant renewal horizon expired")
            ttl = min(requested, grants.MAX_DISPATCH_GRANT_TTL, horizon - now)
            policy = self._policy(local.profile)
            if policy.policy_digest != str(claims.get("execution_policy_digest") or ""):
                raise Renew("room execution policy changed")
            token = grants.issue(self._secret(create=False), _seat(claims, local),
                                 grant_id=f"grant-refresh-{uuid.uuid4().hex}", policy_digest=policy.policy_digest,
                                 issued_at=now, ttl=ttl, status_expires_at=horizon,
                                 permissions=_permissions(claims))
        except Exception as error:  # as above: the grant's own answer
            return self._refused(error)
        return self._json(200, {"object": "hermes.room_member.grant", "grant": token, "expires_at": now + ttl,
                                "status_expires_at": horizon, "execution_policy": policy.mapping()})

    def _revoke(self, request: Request) -> Response:
        try:
            body = self._body(request)
        except _BadBody as bad:
            return bad.response
        if body:
            return self._error(400, "Grant revoke accepts no fields.", "invalid_request_error",
                               "invalid_room_grant_revoke")
        try:
            # Idempotent: a retry after a lost answer presents the grant just fenced, so only the signature, scope
            # and horizon are checked here, never the fence itself.
            claims = self._decode(request, "status")
            self._local(claims)
            self.grants.revoke(_scope(claims), _hard_expiry(claims), time.time())
        except _STORE_FAILURES:
            # Nothing was revoked and nothing is known about the grant: "invalid" would tell the home it owes nothing.
            return self._error(503, "Room grant store is unavailable.", "server_error", "room_grant_store_unavailable")
        except (ValueError, KeyError, TypeError):
            return self._refused(None)
        return self._json(200, {"object": "hermes.room_member.grant.revocation", "revoked": True})

    # -- checks ------------------------------------------------------------------------------------------------------

    def _secret(self, *, create: bool) -> bytes:
        key = grants.secret(self.runtime.home.root, create=create)
        if key is None:   # a capability read never mints the secret (main cf4adea747): no secret, no grant of ours
            raise GrantError("room grant secret is not available")
        return key

    def _decode(self, request: Request, permission: Permission) -> JsonObject:
        scheme, separator, token = str(request.headers.get("authorization") or "").partition(" ")
        if not separator or scheme.lower() != "hermesroom" or not token.strip():
            raise GrantError("room grant is missing")
        return grants.decode(self._secret(create=False), token.strip(), permission, time.time())

    def _claims(self, request: Request, permission: Permission) -> JsonObject:
        claims = self._decode(request, permission)
        scope, now = _scope(claims), time.time()
        if self.grants.revoked(scope, now):
            raise Renew("room grant is revoked")
        if not self.grants.current(scope, now):
            raise Renew("room grant is no longer current")
        return claims

    def _local(self, claims: Mapping[str, Any] | None) -> _Local:
        """The served profile and this install's identity; a grant must name both."""
        install = grants.install_identity(self.runtime.home.root)
        if install is None:
            raise RuntimeError("this install has no identity")
        local = _Local(self.runtime.home.profile.name, install)
        if claims is not None and (claims["target_profile"], claims["target_install_id"]) != (local.profile, install):
            raise ValueError("room grant target does not match this profile")
        return local

    def _config(self) -> Mapping[str, Any]:
        return ConfigStore(self.runtime.home.path).load(lookup=self.runtime.environ.get).data

    def _policy(self, profile: str) -> grants.ExecutionPolicy:
        """The profile's execution policy for a remote turn, from its own config (main's `execution_policy_mapping`)."""
        config = self._config()
        toolsets = platform_toolsets(Table.load(), config, "api_server",
                                     Facts.read(self.runtime.home.path, self.runtime.environ))
        return grants.policy_for(profile, toolsets, approvals_mode=_section(config, "approvals").get("mode"),
                                 max_turns=_section(config, "agent").get("max_turns"))

    def _catalog(self, local: _Local) -> grants.Catalog:
        """What this gateway offers a room for the served profile (main's `_local_room_catalog`). A gateway the desktop
        manages exits with the app, so it never claims a persistent process."""
        root = None
        if self.runtime.peer_runtime is not None and local.profile != "default":
            root_home = self.runtime.home.root
            root = _link_url(ConfigStore(root_home).load(lookup=self.runtime.environ.get).data)
        advertised = grants.served_endpoint(local.profile, own=_link_url(self._config()), root=root,
                                            override=self.runtime.environ.get("HERMES_ROOM_LINK_URL"),
                                            multiplexed=self.runtime.peer_runtime is not None)
        return grants.Catalog.of(local.install_id, self._policy(local.profile), advertised,
                                 persistent_process=self.runtime.environ.get("HERMES_DESKTOP") != "1")

    # -- answers -----------------------------------------------------------------------------------------------------

    def _body(self, request: Request) -> Mapping[str, Any]:
        try:
            body = json.loads(request.body)
        except (ValueError, UnicodeDecodeError):
            raise _BadBody(self._error(400, "Invalid JSON in request body", "invalid_request_error", None)) from None
        if not isinstance(body, dict):
            raise _BadBody(self._error(400, "Request body must be a JSON object", "invalid_request_error", None))
        return body

    def _error(self, status: int, message: str, kind: str, code: str | None) -> Response:
        return self._json(status, {"error": {"message": message, "type": kind, "param": None, "code": code}})

    def _refused(self, error: Exception | None) -> Response:
        """401 for a grant that cannot pass here, 403 for one that was revoked or superseded (main's
        `_room_grant_error_response`)."""
        if isinstance(error, Renew):
            return self._error(403, "Room authorization needs to be renewed.", "gateway_auth_error",
                               "room_reauthorization_required")
        return self._error(401, "Room authorization is invalid or expired.", "gateway_auth_error", "invalid_room_grant")


def _section(config: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    value = config.get(name)
    return value if isinstance(value, Mapping) else {}


def _link_url(config: Mapping[str, Any]) -> str | None:
    """`gateway.room_link_url` as main's gateway config reads it: text only, blank is unset."""
    value = _section(config, "gateway").get("room_link_url")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _time(claims: Mapping[str, Any], name: str) -> float:
    """A lifetime claim of a grant `grants.decode` accepted (so a number, or numeric text, as main writes it)."""
    value = claims[name]
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise GrantError("room grant lifetime is invalid")
    return float(value)


def _hard_expiry(claims: Mapping[str, Any]) -> EpochSeconds:
    return epoch_seconds(_time(claims, "status_expires_at" if "status_expires_at" in claims else "expires_at"))


def _permissions(claims: Mapping[str, Any]) -> tuple[Permission, ...]:
    """The grant's permissions, kept by a renewal (only this install signs them, so every one is known)."""
    allowed = claims.get("permissions")
    return tuple(p for p in grants.PERMISSIONS if isinstance(allowed, list) and p in allowed)


def _scope(claims: Mapping[str, Any]) -> Scope:
    return Scope(**{name: claims[name] for name in _SEAT}, issued_at=_time(claims, "issued_at"))


def _seat(claims: Mapping[str, Any], local: _Local) -> grants.Seat:
    return grants.Seat(room_id=claims["room_id"], home_install_id=claims["home_install_id"],
                       authority_gateway_id=claims["authority_gateway_id"],
                       authority_epoch=int(claims["authority_epoch"]), member_id=claims["member_id"],
                       target_install_id=local.install_id, target_profile=local.profile)
