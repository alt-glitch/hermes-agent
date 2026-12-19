"""The room's home talking to a member's gateway on another computer (main's tui_gateway/hosted_room_peer_http.py
`PeerRunsHTTPClient`): every call carries the seat's grant (`Authorization: HermesRoom <grant>`) to the endpoint the
member's catalog advertised, and nowhere else. Redirects are never followed, so the grant cannot leave that origin.

A failure says what the home may do next: `retryable` (the link may come back), `ambiguous` (a POST whose outcome is
unknown: it may have been admitted, so it must never be sent as a new one), and the member gateway's own error code
(`invalid_room_grant`, `room_reauthorization_required`, ...), as main's client classifies them.
"""

import json
from urllib.parse import quote

import httpx

from hermes.core.json import JsonObject
from hermes.core.units import Seconds, seconds
from hermes.gateway.bots import grants
from hermes.store.room_links import RemoteRun

MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_ERROR_BYTES = 16 * 1024
TIMEOUT = seconds(30)
USER_AGENT = "Hermes-RoomLink/1.0"


class PeerError(Exception):
    """A member gateway call that did not give an answer the home can use."""

    def __init__(self, message: str, *, status: int | None = None, code: str | None = None, retryable: bool = False,
                 ambiguous: bool = False) -> None:
        super().__init__(message)
        self.status, self.code, self.retryable, self.ambiguous = status, code, retryable, ambiguous


def _code(body: bytes) -> str | None:
    try:
        payload = json.loads(body)
    except ValueError:
        return None
    error = payload.get("error") if isinstance(payload, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, str) and 0 < len(code) <= 128 else None


class PeerClient:
    """One member gateway's RoomLink API, at the endpoint a pinned catalog advertised."""

    def __init__(self, base_url: str, *, transport: httpx.BaseTransport | None = None,
                 timeout: Seconds = TIMEOUT) -> None:
        self.base_url, self.transport_security = grants.link_url(base_url)
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout, follow_redirects=False,
                                  transport=transport, headers={"User-Agent": USER_AGENT})

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> PeerClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def call(self, method: str, route: str, grant: str, body: JsonObject | None = None, *,
             key: str | None = None) -> JsonObject:
        ambiguous = method == "POST"
        headers = {"Authorization": f"HermesRoom {grant}"} | ({"Idempotency-Key": key} if key else {})
        try:
            with self._http.stream(method, route, json=body, headers=headers) as response:
                limit = MAX_RESPONSE_BYTES if response.is_success else MAX_ERROR_BYTES
                data = bytearray()
                for chunk in response.iter_bytes():
                    data += chunk
                    if len(data) > limit:
                        raise PeerError("peer response exceeded the RoomLink size limit",
                                        retryable=ambiguous, ambiguous=ambiguous)
        except httpx.TimeoutException as error:
            raise PeerError("peer RoomLink endpoint timed out", retryable=True, ambiguous=ambiguous) from error
        except httpx.TransportError as error:
            # Refused before a byte was sent: nothing was admitted.
            sent = not isinstance(error, httpx.ConnectError)
            raise PeerError("peer RoomLink endpoint is unreachable", retryable=True,
                            ambiguous=ambiguous and sent) from error
        except httpx.HTTPError as error:   # a body that cannot be decoded, a protocol error: after the send
            raise PeerError("peer RoomLink answer is unreadable", retryable=ambiguous, ambiguous=ambiguous) from error
        status = response.status_code
        if not response.is_success:
            code = _code(bytes(data))
            conflict = status == 409 and code in (None, "idempotency_key_conflict")
            raise PeerError(f"peer rejected {method} {route} with HTTP {status}", status=status, code=code,
                            retryable=status in (408, 425, 429) or status >= 500,
                            ambiguous=ambiguous and (status >= 500 or conflict))
        try:
            payload = json.loads(bytes(data))
        except ValueError as error:
            raise PeerError("peer returned non-JSON data", retryable=ambiguous,
                            ambiguous=ambiguous) from error
        if not isinstance(payload, dict):
            raise PeerError("peer returned a non-object response", retryable=ambiguous, ambiguous=ambiguous)
        return payload

    def probe(self, grant: str) -> JsonObject:
        """The member gateway's live catalog and the seat this grant names (`GET /v1/room-members/capabilities`)."""
        return self.call("GET", "/v1/room-members/capabilities", grant)

    def revoke(self, grant: str) -> JsonObject:
        """Fence every grant of the seat this one names (`POST /v1/room-members/grants/revoke`)."""
        return self.call("POST", "/v1/room-members/grants/revoke", grant, {})

    def refresh(self, grant: str) -> JsonObject:
        """A fresh dispatch lifetime for the seat, inside its status horizon (`POST .../grants/refresh`)."""
        return self.call("POST", "/v1/room-members/grants/refresh", grant, {})

    def admit(self, grant: str, dispatch: JsonObject, prompt: str) -> JsonObject:
        """Start one attempt of a member turn (`POST /v1/runs` under `room:<task>:<generation>`). An ambiguous answer is
        replayed once under the same key, which can only find the first admission (main `_admit_dispatch`)."""
        body: JsonObject = {"input": prompt, "hosted_room_dispatch": dispatch}
        key = f"room:{dispatch['task_id']}:{dispatch['execution_generation']}"
        try:
            return self.call("POST", "/v1/runs", grant, body, key=key)
        except PeerError as first:
            if not first.ambiguous:
                raise
            try:
                return self.call("POST", "/v1/runs", grant, body, key=key)
            except PeerError as replay:
                raise PeerError(str(replay), status=replay.status, code=replay.code,
                                retryable=first.retryable or replay.retryable, ambiguous=True) from replay

    def run(self, grant: str, receipt: RemoteRun) -> JsonObject:
        return self.call("GET", f"/v1/runs/{quote(receipt.run_id, safe='')}", grant)

    def act(self, grant: str, receipt: RemoteRun, action: str, body: JsonObject) -> JsonObject:
        """`POST /v1/runs/<id>/<action>`: approval, stop or resolve-unknown."""
        return self.call("POST", f"/v1/runs/{quote(receipt.run_id, safe='')}/{action}", grant, body)

    def close_admission(self, grant: str, attempt: RemoteRun) -> JsonObject:
        """Close an attempt's admission key: `{"closed": true}` when nothing runs under it and nothing ever will, else
        the run it started (`POST /v1/room-members/runs/close`, main `close_admission`)."""
        return self.call("POST", "/v1/room-members/runs/close", grant,
                         {"task_id": attempt.task_id, "execution_generation": attempt.execution_generation})
