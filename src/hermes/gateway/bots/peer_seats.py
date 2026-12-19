"""The room's home seats a member another computer's gateway serves (main's gateway/session_group_peers.register).

The operator's desktop asks the member's gateway for a grant (`groups.peer.invite` there) and hands it to the home
(`groups.peer.register` here). The home binds it only to the member the group pinned when it was made, only for the
catalog and endpoint of that pin, and only after the member's gateway answered for it live with the same catalog and
the same seat. A grant handed in for a group that ended is owed back to its gateway, so no grant outlives its group.
"""

import json
import logging
import time
from collections.abc import Callable

from hermes.gateway.bots import grants
from hermes.gateway.bots.grants import GrantError
from hermes.gateway.bots.peer_client import PeerClient, PeerError
from hermes.rpc.group_types import PeerRefused, RegisterRoomMember, RoomMemberRegistered
from hermes.store.room_links import LinksFull, RoomLinkRow
from hermes.store.rooms import Refused, RoomBook

log = logging.getLogger("hermes.gateway.groups")

type Connect = Callable[[str], PeerClient]


def _catalog(raw: str) -> grants.Catalog:
    try:
        return grants.Catalog.parse(json.loads(raw))
    except (ValueError, GrantError) as error:
        raise PeerRefused("invalid_params", "The member's catalog is not one its gateway sealed.") from error


def _owe(book: RoomBook, params: RegisterRoomMember, url: str, connect: Connect) -> None:
    """Record the revoke this home owes for *params.grant*; with no room left to record it, pay it now."""
    try:
        book.owe_revoke(params.room_id, params.member_id, url, params.grant,
                        grants.hard_expiry(params.grant, time.time()))
    except LinksFull:
        try:
            with connect(url) as client:
                client.revoke(params.grant)
        except PeerError as error:
            log.warning("Could not give back a group grant for %s: %s", params.member_id, error)


def _probe(client: PeerClient, grant: str, catalog: grants.Catalog, scope: dict[str, object]) -> None:
    """The member's gateway answers for this grant now, with the same catalog and the same seat (main `_probe`)."""
    try:
        answer = client.probe(grant)
        live = grants.Catalog.parse(answer.get("catalog"))
    except PeerError as error:
        if error.code == "invalid_room_grant":
            raise PeerRefused("invalid_room_grant", "The member's gateway does not accept this grant.") from error
        if error.code == "room_reauthorization_required":
            raise PeerRefused("room_reauthorization_required", "The member's gateway asks for a new grant.") from error
        raise PeerRefused("peer_unreachable", "The member's gateway did not answer.") from error
    except GrantError as error:
        raise PeerRefused("peer_target_mismatch", "The member's gateway answered with another catalog.") from error
    if live != catalog or any(answer.get(name) != value for name, value in scope.items()):
        raise PeerRefused("peer_target_mismatch", "The member's gateway answered for another seat or catalog.")


def register(book: RoomBook, params: RegisterRoomMember, connect: Connect) -> RoomMemberRegistered:
    """Bind a member gateway's grant to the group's pinned peer member, after a live probe of it."""
    if not all((params.room_id, params.member_id, params.target_profile, params.grant)):
        raise PeerRefused("invalid_params", "Registering a member names the group, the member, its profile and grant.")
    try:
        url, security = grants.link_url(params.target_url)
    except GrantError as error:
        raise PeerRefused("invalid_params", str(error)) from error
    catalog = _catalog(params.catalog)
    try:
        group, member, ended = book.seat(params.room_id, params.member_id)
    except Refused as error:
        raise PeerRefused("room_not_found", str(error)) from error
    endpoint = catalog.endpoint or {}
    if (member is None or member.peer is None or member.peer.installation_id != catalog.installation_id
            or member.peer.capability_digest != catalog.digest or member.profile != params.target_profile
            or params.target_profile != catalog.policy.target_profile
            # The pin covers the endpoint the member's gateway advertises: the grant goes there and nowhere else.
            or endpoint.get("available") is not True or endpoint.get("url") != url):
        raise PeerRefused("peer_target_mismatch", "This grant is not for the member this group pinned.")
    if ended:
        # An invitation still in flight when the group was disbanded: its gateway minted the grant for this group,
        # so this home owes its revoke, unprobed.
        if grants.matches_seat(params.grant, room_id=params.room_id, member_id=params.member_id,
                               home_install_id=book.authority, authority_gateway_id=book.authority,
                               authority_epoch=group.epoch):
            _owe(book, params, url, connect)
        raise PeerRefused("room_not_found", "This group has ended.")
    if not catalog.text or catalog.attachments or grants.PROTOCOL_VERSION not in catalog.protocol_versions \
            or "direct" not in catalog.link_modes:
        raise PeerRefused("peer_target_unsupported", "The member's gateway cannot take part in this group.")
    scope: dict[str, object] = {"room_id": params.room_id, "home_install_id": book.authority,
                                "authority_gateway_id": book.authority, "authority_epoch": group.epoch,
                                "member_id": params.member_id, "target_profile": params.target_profile}
    with connect(url) as client:
        # No lock is held across the network: Stop and Disband never wait behind a slow peer.
        _probe(client, params.grant, catalog, scope)
    sealed = grants.canonical(catalog.mapping()).decode("ascii")

    def route(cancellation_scope_id: str, trace_id: str) -> RoomLinkRow:
        return RoomLinkRow(room_id=params.room_id, member_id=params.member_id, target_url=url,
                           target_profile=params.target_profile, grant=params.grant, catalog_json=sealed,
                           cancellation_scope_id=cancellation_scope_id, trace_id=trace_id,
                           transport_security=security)

    try:
        linked = book.link(params.room_id, group.epoch, params.member_id, route,
                           lambda grant: grants.hard_expiry(grant, time.time()))
    except LinksFull as error:
        _owe(book, params, url, connect)
        raise PeerRefused("room_link_storage_full", str(error)) from error
    if not linked:
        # The group ended or moved while the member's gateway was asked: that gateway has seen this grant for it.
        _owe(book, params, url, connect)
        raise PeerRefused("room_not_found", "This group ended or moved while its member was checked.")
    return RoomMemberRegistered(transport_security=security, target_install_id=catalog.installation_id,
                                target_profile=params.target_profile)
