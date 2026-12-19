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
import hashlib
import hmac
import json
import sqlite3
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from hermes.core.config.store import ConfigStore
from hermes.core.ids import SessionId
from hermes.core.json import JsonObject
from hermes.core.units import EpochSeconds, epoch_seconds
from hermes.gateway.bots import grants
from hermes.gateway.bots.grants import GrantError, Permission
from hermes.gateway.inbound.ledger import ROOM_RUN_PREFIX
from hermes.gateway.listener.server import Request, Response
from hermes.rpc.group_types import InviteRoomMember, NotThisSeat, RoomLink, RoomLinkOff, RoomLinkOn, RoomMemberGrant
from hermes.store.room_grants import Outranked, RoomGrants, Scope
from hermes.store.room_sessions import HostedSeat, remote_member_session
from hermes.store.rooms import InstallId, MemberId, RoomId
from hermes.tools.toolsets import Facts, Table, platform_toolsets

if TYPE_CHECKING:
    from hermes.gateway.process.runtime import Runtime

PREFIX = "/v1/room-members/"
_IDENTITY = ("room_id", "home_install_id", "authority_gateway_id", "authority_epoch", "member_id")
_SEAT = (*_IDENTITY, "target_install_id", "target_profile")
_STORE_FAILURES = (sqlite3.Error, OSError)
_GRANT_FAILURES = (ValueError, KeyError, TypeError, RuntimeError, *_STORE_FAILURES)
"""Every way a grant check fails (forged, expired, fenced, another seat's, a store or secret that cannot be read): the
grant's own answer, as main's routes give it."""


class Renew(ValueError):
    """A validly signed grant that was revoked or superseded: the home must ask for a new one (main's
    `RoomGrantReauthorizationRequired`)."""


class PolicyChanged(ValueError):
    """The execution policy a dispatch was seated under is no longer this profile's."""


class CatalogChanged(ValueError):
    """The catalog a dispatch was seated under is no longer what this gateway offers."""


class Refused(Exception):
    """A request the room-member door answers itself (*response*): a grant that cannot pass, or a dispatch that is
    malformed or no longer matches what this gateway offers."""

    def __init__(self, response: Response) -> None:
        self.response = response


@dataclass(frozen=True, slots=True)
class MemberTurn:
    """A member turn a room on another install asked this gateway to run, checked against its grant and catalog."""

    scope: str               # the seat's run namespace: only grants of this seat see the run
    key: str                 # main's idempotency key, `room:<task>:<generation>`
    fingerprint: str         # what a replay under the key must repeat
    dispatch: grants.Dispatch
    policy: grants.ExecutionPolicy
    session: SessionId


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

    async def handle(self, request: Request, route: str, *, keyed: bool) -> Response | None:
        """The answer for a room-member route, or None for a path that is not one. *keyed*: the request carries the
        API key (only an invitation needs it; the rest authenticate with their grant)."""
        match request.method, route.removeprefix(PREFIX):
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

    # -- the operator's side (groups.roomLink / groups.peer.invite / groups.peer.revoke) -----------------------------

    def link(self) -> RoomLink:
        """Whether a room hosted elsewhere can seat this profile's agent now (main's `room_link`)."""
        if not grants.secret_available(self.runtime.home.root):
            return RoomLinkOff(reason="gateway_roomlink_secret_unavailable")
        try:
            catalog = self._catalog(self._local(None))
        except (OSError, RuntimeError, sqlite3.Error, TypeError, ValueError):   # approvals off, among others
            return RoomLinkOff(reason="execution_policy_unsupported")
        endpoint = catalog.endpoint or {}
        url = endpoint.get("url")
        if endpoint.get("available") is not True or not isinstance(url, str):
            return RoomLinkOff(reason="endpoint_required")
        return RoomLinkOn(profile=self.runtime.home.profile.name,
                          catalog=grants.canonical(catalog.mapping()).decode("ascii"), endpoint_url=url,
                          installation_id=catalog.installation_id, catalog_digest=catalog.digest)

    def invite(self, params: InviteRoomMember) -> RoomMemberGrant:
        """`groups.peer.invite`: the same grant and seat an invitation over HTTP mints."""
        body: dict[str, Any] = {"room_id": params.room_id, "home_install_id": params.home_install_id,
                                "authority_gateway_id": params.authority_gateway_id,
                                "authority_epoch": params.authority_epoch, "member_id": params.member_id,
                                "ttl_seconds": params.ttl_seconds}
        if params.status_ttl_seconds is not None:
            body["status_ttl_seconds"] = params.status_ttl_seconds
        minted = self.mint(body)
        catalog = grants.Catalog.parse(minted["catalog"])
        url = (catalog.endpoint or {}).get("url")
        return RoomMemberGrant(grant=str(minted["grant"]), target_profile=str(minted["target_profile"]),
                               catalog=grants.canonical(catalog.mapping()).decode("ascii"),
                               endpoint_url=url if isinstance(url, str) else "",
                               installation_id=catalog.installation_id, catalog_digest=catalog.digest,
                               expires_at=_time(minted, "expires_at"),
                               status_expires_at=_time(minted, "status_expires_at"))

    def revoke(self, grant: str) -> None:
        """`groups.peer.revoke`: fence the seat a grant of this profile names (main's `session_group_peers._revoke`)."""
        claims = grants.decode(self._secret(create=False), grant, "status", time.time())
        try:
            self._local(claims)
        except ValueError as error:
            raise NotThisSeat(str(error)) from error
        self.grants.revoke(_scope(claims), _hard_expiry(claims), time.time())

    # -- member turns (the run routes under a grant) ------------------------------------------------------------------

    @staticmethod
    def token(request: Request) -> str | None:
        """The grant a request presents (`Authorization: HermesRoom <grant>`), or None: it uses the API key."""
        scheme, separator, token = str(request.headers.get("authorization") or "").partition(" ")
        return token.strip() if separator and scheme.lower() == "hermesroom" else None

    def run_scope(self, request: Request, permission: Permission) -> str:
        """The run namespace of the seat whose live grant allows *permission* here (main's `room_run_scope`), so its
        runs, stops and approvals are its own; raises `Refused` with the grant's answer."""
        try:
            claims = self._claims(request, permission)
            self._local(claims)
        except _GRANT_FAILURES as error:
            raise Refused(self._refused(error)) from error
        return _run_scope(claims)

    def admit(self, request: Request, scope: str) -> MemberTurn:
        """Check a member turn's dispatch against the grant, this profile's catalog and the idempotency key (main's
        `_normalize_room_dispatch`), and reserve the seat's hidden conversation; raises `Refused`."""
        try:
            body = self._body(request)
        except _BadBody as bad:
            raise Refused(bad.response) from None
        if set(body) - {"input", "hosted_room_dispatch"}:
            raise Refused(self._error(400, "Room dispatch accepts only input and hosted_room_dispatch.",
                                      "invalid_request_error", "invalid_room_dispatch"))
        try:
            dispatch = grants.Dispatch.parse(body.get("hosted_room_dispatch"))
            token = self.token(request) or ""
            grants.verify(self._secret(create=False), token, dispatch, time.time())
            local = self._local(None)
            if (dispatch.target_profile, dispatch.target_install_id) != (local.profile, local.install_id):
                raise ValueError("room dispatch target does not match this profile")
            catalog = self._catalog(local)
            if not hmac.compare_digest(catalog.policy.policy_digest, dispatch.execution_policy_digest):
                raise PolicyChanged("room execution policy changed")
            if not hmac.compare_digest(catalog.digest, dispatch.capability_digest):
                raise CatalogChanged("room capability catalog changed")
            if body.get("input") not in (None, dispatch.prompt):
                raise ValueError("room dispatch input does not match its prompt")
            key = f"room:{dispatch.task_id}:{dispatch.execution_generation}"
            if request.headers.get("idempotency-key", "").strip() != key:
                raise ValueError("room dispatch idempotency key is invalid")
            session = remote_member_session(self.runtime.app.services.catalog.db, HostedSeat(
                home_install_id=InstallId(dispatch.home_install_id), room_id=RoomId(dispatch.room_id),
                member_id=MemberId(dispatch.member_id),
                profile=local.profile))
        except _GRANT_FAILURES as error:  # main answers each with its own text, as a 403
            raise Refused(self._dispatch_refused(error)) from error
        fingerprint = hashlib.sha256(grants.canonical(
            {"input": dispatch.prompt, "hosted_room_dispatch": dispatch.mapping(),
             "_room_execution_policy": catalog.policy.mapping()})).hexdigest()
        return MemberTurn(scope=scope, key=key, fingerprint=fingerprint, dispatch=dispatch, policy=catalog.policy,
                          session=session)

    def close_key(self, request: Request, find_or_close: Callable[[str], str | None]) -> Response:
        """`POST /v1/room-members/runs/close` (main's `_handle_room_member_run_close`, the grant's stop permission):
        the run one attempt's key started, else the key closed so that attempt never starts. *find_or_close* is the
        run store's, keyed by the seat's namespace and the attempt's key."""
        try:
            scope = self.run_scope(request, "stop")
        except Refused as refused:
            return refused.response
        try:
            body = self._body(request)
        except _BadBody as bad:
            return bad.response
        task, generation = body.get("task_id"), body.get("execution_generation")
        if (set(body) != {"task_id", "execution_generation"} or not isinstance(task, str) or not task
                or type(generation) is not int or generation < 1):
            return self._error(400, "Run close takes task_id and execution_generation.", "invalid_request_error",
                               "invalid_room_run_close")
        try:
            found = find_or_close(run_key(scope, f"room:{task}:{generation}"))
        except _STORE_FAILURES:
            return self._error(503, "Run store is unavailable.", "server_error", "run_store_unavailable")
        if found is None:
            return self._json(200, {"object": "hermes.room_member.run_close", "closed": True})
        return self._json(200, {"object": "hermes.room_member.run_close", "closed": False,
                                "run_id": json.loads(found)["run_id"]})

    def _dispatch_refused(self, error: Exception) -> Response:
        """main's `_room_dispatch_error`: a changed policy or catalog asks the home to seat the member again."""
        match error:
            case PolicyChanged() | grants.Unprompted():
                message, code = "Room execution policy changed; reauthorization is required.", \
                    "room_execution_policy_changed"
            case CatalogChanged():
                message, code = "Room capability catalog changed; reauthorization is required.", \
                    "room_capability_catalog_changed"
            case _:
                message, code = str(error), "invalid_room_dispatch"
        return self._error(403, message, "invalid_request_error", code)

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
            invitation = await asyncio.to_thread(self.mint, body)
        except (*_STORE_FAILURES, RuntimeError, TypeError, ValueError, Outranked) as error:
            return self._error(400, str(error), "invalid_request_error", "invalid_room_invitation")
        return self._json(201, {"object": "hermes.room_member.invitation", **invitation})

    def mint(self, body: Mapping[str, Any]) -> JsonObject:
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
                             policy_digest=catalog.policy.policy_digest, issued_at=self._issue_time(seat), ttl=ttl,
                             status_ttl=status_ttl)
        claims = grants.decode(key, token, "status", time.time())
        self.grants.reserve(_scope(claims), _hard_expiry(claims), time.time())
        return {"grant": token, "target_profile": local.profile, "catalog": catalog.mapping(),
                "expires_at": _time(claims, "expires_at"), "status_expires_at": _time(claims, "status_expires_at")}

    def _issue_time(self, seat: grants.Seat) -> float:
        """Now, or just after the seat's revocation fence when the wall clock stepped back behind it."""
        return self.grants.issue_time(Scope(**{name: getattr(seat, name) for name in _SEAT}), time.time())

    def _capabilities(self, request: Request) -> Response:
        try:
            claims = self._claims(request, "status")
            local = self._local(claims)
            catalog = self._catalog(local)
        except _GRANT_FAILURES as error:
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
            now = self._issue_time(_seat(claims, local))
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
        except _GRANT_FAILURES as error:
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


def run_key(scope: str, key: str) -> str:
    """The run store key of one seat's idempotency key."""
    return f"{ROOM_RUN_PREFIX}{scope}:{key}"


def _run_scope(claims: Mapping[str, Any]) -> str:
    """main's `room_run_scope`: one seat's runs, whichever of its grants authenticated."""
    parts = (claims[name] for name in ("room_id", "home_install_id", "authority_gateway_id", "authority_epoch",
                                       "member_id", "target_install_id", "target_profile"))
    return hashlib.sha256("\0".join(map(str, parts)).encode()).hexdigest()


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
