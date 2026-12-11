"""A local stand-in for Google's side of a Google Chat app: OAuth, Cloud Pub/Sub and the Chat API.

One HTTP server plays OAuth and Chat as their public REST references and `main`'s adapter define
them, and one gRPC server plays Pub/Sub's `google.pubsub.v1.Subscriber` service, as the client library
speaks it (on gRPC's local credentials, so the bot's token still arrives and is checked):

- OAuth 2.0 (`POST /token`): the service-account JWT bearer grant, its RS256 assertion verified with
  the stand-in's key and its `iss`/`aud` (Google's token endpoint)/`scope` checked (a key it does not
  know is `invalid_grant`, as Google answers a deleted key), and the refresh-token grant of users' tokens.
- Pub/Sub (`pubsub_url`): `GetSubscription`, `StreamingPull` (each message leased with a fresh ack id,
  no more outstanding than the stream's `max_outstanding_messages`), `Acknowledge` and
  `ModifyAckDeadline` (0 is a nack: delivered again at once). A leased message not acknowledged or
  extended within `deadline` seconds is delivered again, as Pub/Sub does.
- Chat: `POST /v1/spaces/<s>/messages` (a new thread unless `thread.name` is given with
  `messageReplyOption`; `refuse` queues failures), `PATCH`/`DELETE /v1/spaces/<s>/messages/<m>`,
  `GET /v1/media/<resource>?alt=media` (the bot's token), and
  `POST /upload/v1/spaces/<s>/attachments:upload` (a user's token only, as Chat refuses service accounts).
- Google's token-signing certificates (`GET /oauth2/v1/certs`: `{kid: PEM X.509}`, each fetch counted),
  and `id_token`, which mints the OpenID Connect ID token Chat signs each HTTP push with (`iss`
  accounts.google.com, `aud` the app's URL, `email` the add-on service account) with the stand-in's
  signing key, or with any other key, claims and times a test needs.

`chat_event` builds a native Chat MESSAGE event; `publish` queues it as Pub/Sub does.
"""

import base64
import datetime
import email.parser
import email.policy
import itertools
import json
import threading
import time
import urllib.parse
import uuid
from collections import deque
from collections.abc import Iterator
from concurrent import futures
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import grpc
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from google.protobuf import empty_pb2
from google.pubsub_v1 import types as pubsub

SUBSCRIPTION = "projects/hermes-test/subscriptions/chat-events"
SA_EMAIL = "hermes-chat-bot@hermes-test.iam.gserviceaccount.com"
SCOPES = "https://www.googleapis.com/auth/chat.bot https://www.googleapis.com/auth/pubsub"
BOT_TOKEN = "ya29.bot-token"
SIGNING_KID = "chat-signing-1"
PUSHER = "service-123@gcp-sa-gsuiteaddons.iam.gserviceaccount.com"   # who Chat's push tokens name
# The audience of a service account's assertion: Google's token endpoint whatever the key's `token_uri`
# (google-auth's `_GOOGLE_OAUTH2_TOKEN_ENDPOINT`), as Google requires it.
TOKEN_AUDIENCE = "https://oauth2.googleapis.com/token"


@dataclass
class Leased:
    data: dict[str, Any]
    message_id: str
    attributes: dict[str, str]
    published: datetime.datetime
    ack_id: str = ""
    until: float = 0.0


@dataclass
class Posted:
    """A message as Chat holds it, with the token that wrote it."""

    name: str
    space: str
    thread: str
    body: dict[str, Any]
    token: str
    reply_option: str | None
    edits: list[str] = field(default_factory=list)
    deleted: bool = False


class StandIn:
    def __init__(self, *, deadline: float = 10.0) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.signer = rsa.generate_private_key(public_exponent=65537, key_size=2048)   # Google's ID tokens
        self.published_certs = {SIGNING_KID: certificate(self.signer)}
        self.cert_fetches = 0
        self.deadline = deadline
        self.lock = threading.Condition()
        self.queue: deque[Leased] = deque()
        self.leased: dict[str, Leased] = {}
        self.acked: list[str] = []             # Pub/Sub message ids, in ack order
        self.messages: list[Posted] = []
        self.refusals: deque[tuple[int, dict[str, Any], str | None]] = deque()
        self.creates = 0
        self.subscription_status = 200
        self.users: dict[str, str] = {}        # refresh token -> access token it refreshes to
        self.media: dict[str, bytes] = {}
        self.uploads: list[tuple[str, str, bytes]] = []   # (token, content type of the file part, data)
        self.ids = itertools.count(1)
        self.gate = threading.Event()          # cleared: token requests wait (a test is still writing the home)
        self.gate.set()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.grpc = grpc.server(futures.ThreadPoolExecutor(max_workers=16))
        self.grpc.add_generic_rpc_handlers((grpc.method_handlers_generic_handler("google.pubsub.v1.Subscriber", {
            "GetSubscription": grpc.unary_unary_rpc_method_handler(
                self._get_subscription, pubsub.GetSubscriptionRequest.deserialize, pubsub.Subscription.serialize),
            "StreamingPull": grpc.stream_stream_rpc_method_handler(
                self._streaming_pull, pubsub.StreamingPullRequest.deserialize, pubsub.StreamingPullResponse.serialize),
            "Acknowledge": grpc.unary_unary_rpc_method_handler(
                self._acknowledge, pubsub.AcknowledgeRequest.deserialize, empty_pb2.Empty.SerializeToString),
            "ModifyAckDeadline": grpc.unary_unary_rpc_method_handler(
                self._modify_ack_deadline, pubsub.ModifyAckDeadlineRequest.deserialize,
                empty_pb2.Empty.SerializeToString)}),))
        self.grpc_port = self.grpc.add_secure_port("127.0.0.1:0", grpc.local_server_credentials())
        self.grpc.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def pubsub_url(self) -> str:
        return f"http://127.0.0.1:{self.grpc_port}"

    def close(self) -> None:
        self.grpc.stop(grace=None)
        self.server.shutdown()
        self.server.server_close()

    def service_account(self, *, key: rsa.RSAPrivateKey | None = None) -> dict[str, Any]:
        pem = (key or self.key).private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()).decode()
        return {"type": "service_account", "project_id": "hermes-test", "private_key_id": "k1", "private_key": pem,
                "client_email": SA_EMAIL, "client_id": "1", "token_uri": f"{self.url}/token"}

    def id_token(self, audience: object, *, email: object = PUSHER, issuer: object = "https://accounts.google.com",
                 expires_in: float = 3600, issued: float | None = None, key: rsa.RSAPrivateKey | None = None,
                 kid: object = SIGNING_KID, alg: str = "RS256", drop: tuple[str, ...] = ()) -> str:
        """An ID token as Google signs Chat's pushes, by default valid for an hour from now."""
        now = int(time.time()) if issued is None else issued
        claims = {"iss": issuer, "aud": audience, "email": email, "email_verified": True, "iat": now,
                  "exp": now + expires_in, "sub": "1234567890"}
        header = {"alg": alg, "typ": "JWT", "kid": kid}
        return sign({k: v for k, v in header.items() if k not in drop},
                    {k: v for k, v in claims.items() if k not in drop}, key or self.signer)

    def publish(self, event: dict[str, Any], *, ce_type: str = "", message_id: str | None = None) -> str:
        ident = message_id or str(next(self.ids) + 9000)
        with self.lock:
            self.queue.append(Leased(event, ident, {"ce-type": ce_type} if ce_type else {},
                                     datetime.datetime.now(datetime.UTC)))
            self.lock.notify_all()
        return ident

    def refuse(self, status: int, message: str, *, retry_after: str | None = None) -> None:
        with self.lock:
            self.refusals.append((status, {"error": {"code": status, "message": message,
                                                     "status": "RESOURCE_EXHAUSTED"}}, retry_after))

    def posted(self) -> list[Posted]:
        with self.lock:
            return [m for m in self.messages if not m.deleted]

    def wait(self, probe: Any, timeout: float = 30.0) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if found := probe():
                return found
            time.sleep(0.05)
        raise AssertionError("the stand-in never saw what the test waited for")

    # --- the server ------------------------------------------------------------------------------

    def _token(self, form: dict[str, str]) -> tuple[int, dict[str, Any]]:
        self.gate.wait(30)
        if form.get("grant_type") == "refresh_token":
            token = self.users.get(form.get("refresh_token", ""))
            if token is None:
                return 400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."}
            return 200, {"access_token": token, "expires_in": 3599, "token_type": "Bearer"}
        try:
            head, claims, signature = form["assertion"].split(".")
            self.key.public_key().verify(_unb64(signature), f"{head}.{claims}".encode(), padding.PKCS1v15(),
                                         hashes.SHA256())
            body = json.loads(_unb64(claims))
        except (KeyError, ValueError, InvalidSignature):
            return 400, {"error": "invalid_grant", "error_description": "Invalid JWT Signature."}
        if body.get("iss") != SA_EMAIL or body.get("aud") != TOKEN_AUDIENCE or body.get("scope") != SCOPES:
            return 400, {"error": "invalid_grant", "error_description": "Invalid JWT claims."}
        return 200, {"access_token": BOT_TOKEN, "expires_in": 3599, "token_type": "Bearer"}

    # --- Pub/Sub over gRPC ----------------------------------------------------------------------------

    def _bot(self, context: grpc.ServicerContext) -> None:
        if dict(context.invocation_metadata()).get("authorization") != f"Bearer {BOT_TOKEN}":
            context.abort(grpc.StatusCode.UNAUTHENTICATED, "Request had invalid authentication credentials.")

    def _get_subscription(self, request: pubsub.GetSubscriptionRequest,
                          context: grpc.ServicerContext) -> pubsub.Subscription:
        self._bot(context)
        if request.subscription != SUBSCRIPTION or self.subscription_status == 404:
            context.abort(grpc.StatusCode.NOT_FOUND, "Resource not found (resource=chat-events).")
        if self.subscription_status == 403:
            context.abort(grpc.StatusCode.PERMISSION_DENIED, "User not authorized to perform this action.")
        return pubsub.Subscription(name=SUBSCRIPTION, topic="projects/hermes-test/topics/chat-events")

    def _streaming_pull(self, requests: Iterator[pubsub.StreamingPullRequest],
                        context: grpc.ServicerContext) -> Iterator[pubsub.StreamingPullResponse]:
        self._bot(context)
        first = next(requests)
        if first.subscription != SUBSCRIPTION:
            context.abort(grpc.StatusCode.NOT_FOUND, "Resource not found (resource=chat-events).")
        limit = first.max_outstanding_messages or 1000
        threading.Thread(target=self._drain, args=(requests,), daemon=True).start()
        while context.is_active():
            with self.lock:
                self._expire()
                out = []
                while self.queue and len(self.leased) + len(out) < limit:
                    held = self.queue.popleft()
                    held.ack_id, held.until = uuid.uuid4().hex, time.monotonic() + self.deadline
                    out.append(held)
                for held in out:
                    self.leased[held.ack_id] = held
                if not out:
                    self.lock.wait(0.1)
            if out:
                yield pubsub.StreamingPullResponse(received_messages=[pubsub.ReceivedMessage(
                    ack_id=held.ack_id, message=pubsub.PubsubMessage(
                        data=json.dumps(held.data).encode(), attributes=held.attributes,
                        message_id=held.message_id, publish_time=held.published)) for held in out])

    def _drain(self, requests: Iterator[pubsub.StreamingPullRequest]) -> None:
        """The stream's later requests: heartbeats, and acks or deadline changes sent on the stream."""
        try:
            for request in requests:
                self._settle(list(request.ack_ids))
                self._extend(list(request.modify_deadline_ack_ids), list(request.modify_deadline_seconds))
        except grpc.RpcError:
            pass

    def _acknowledge(self, request: pubsub.AcknowledgeRequest, context: grpc.ServicerContext) -> empty_pb2.Empty:
        self._bot(context)
        self._settle(list(request.ack_ids))
        return empty_pb2.Empty()

    def _modify_ack_deadline(self, request: pubsub.ModifyAckDeadlineRequest,
                             context: grpc.ServicerContext) -> empty_pb2.Empty:
        self._bot(context)
        self._extend(list(request.ack_ids), [request.ack_deadline_seconds] * len(request.ack_ids))
        return empty_pb2.Empty()

    def _settle(self, acks: list[str]) -> None:
        with self.lock:
            for ack in acks:
                if (held := self.leased.pop(ack, None)) is not None:
                    self.acked.append(held.message_id)
            self.lock.notify_all()

    def _extend(self, acks: list[str], seconds: list[int]) -> None:
        with self.lock:
            for ack, wait in zip(acks, seconds, strict=True):
                if (held := self.leased.get(ack)) is None:
                    continue
                if wait == 0:   # a nack: delivered again at once
                    del self.leased[ack]
                    self.queue.appendleft(held)
                else:
                    held.until = time.monotonic() + wait
            self.lock.notify_all()

    def _expire(self) -> None:
        """Leases past their deadline go back to the front of the queue (the lock is held)."""
        now = time.monotonic()
        for ack, held in list(self.leased.items()):
            if held.until <= now:
                del self.leased[ack]
                self.queue.appendleft(held)

    # --- Chat over REST ------------------------------------------------------------------------------

    def _create(self, space: str, query: dict[str, str], body: dict[str, Any], token: str
                ) -> tuple[int, dict[str, Any], str | None]:
        with self.lock:
            self.creates += 1
            if self.refusals:
                return self.refusals.popleft()
            option = query.get("messageReplyOption")
            wanted = (body.get("thread") or {}).get("name")
            thread = wanted if wanted and option else f"{space}/threads/t{next(self.ids)}"
            posted = Posted(f"{space}/messages/m{next(self.ids)}", space, thread, body, token, option)
            self.messages.append(posted)
        return 200, {"name": posted.name, "text": body.get("text", ""), "thread": {"name": thread}}, None

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def route(self) -> tuple[str, dict[str, str], bytes, str]:
                parts = urllib.parse.urlsplit(self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                return urllib.parse.unquote(parts.path), dict(urllib.parse.parse_qsl(parts.query)), body, token

            def do_GET(self) -> None:
                path, _query, _body, token = self.route()
                if path == "/oauth2/v1/certs":
                    with standin.lock:
                        standin.cert_fetches += 1
                    self.answer(200, standin.published_certs)
                elif path.startswith("/v1/media/") and token == BOT_TOKEN and path[10:] in standin.media:
                    self.answer_bytes(standin.media[path[10:]])
                else:
                    self.answer(404, {"error": {"code": 404, "message": "not found", "status": "NOT_FOUND"}})

            def do_POST(self) -> None:
                path, query, body, token = self.route()
                if path == "/token":
                    self.answer(*standin._token({k: v[0] for k, v in urllib.parse.parse_qs(body.decode()).items()}))
                elif path.startswith("/upload/v1/spaces/") and path.endswith("/attachments:upload"):
                    self.upload(path, body, token)
                elif path.startswith("/v1/spaces/") and path.endswith("/messages"):
                    self.answer(*standin._create(path[4:-9], query, json.loads(body), token))
                else:
                    self.answer(404 if token else 401, {"error": {"code": 404, "message": "no route"}})

            def upload(self, path: str, body: bytes, token: str) -> None:
                if token == BOT_TOKEN or token not in standin.users.values():
                    self.answer(403, {"error": {"code": 403, "status": "PERMISSION_DENIED", "message":
                                                "This method doesn't support app authentication with a service "
                                                "account."}})
                    return
                kind = self.headers.get("Content-Type", "")
                message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
                    f"Content-Type: {kind}\r\n\r\n".encode() + body)
                _meta, part = message.iter_parts()
                with standin.lock:
                    standin.uploads.append((token, part.get_content_type(), part.get_payload(decode=True)))
                self.answer(200, {"attachmentDataRef": {"resourceName": f"{path[11:-19]}/attachments/a1",
                                                        "attachmentUploadToken": "upload-1"}})

            def do_PATCH(self) -> None:
                path, query, body, _token = self.route()
                with standin.lock:
                    found = next((m for m in standin.messages if f"/v1/{m.name}" == path and not m.deleted), None)
                    if found is not None and query.get("updateMask") == "text":
                        found.edits.append(json.loads(body).get("text", ""))
                if found is None:
                    self.answer(404, {"error": {"code": 404, "message": "not found", "status": "NOT_FOUND"}})
                else:
                    self.answer(200, {"name": found.name, "thread": {"name": found.thread}})

            def do_DELETE(self) -> None:
                path, _query, _body, _token = self.route()
                with standin.lock:
                    found = next((m for m in standin.messages if f"/v1/{m.name}" == path), None)
                    if found is not None:
                        found.deleted = True
                self.answer(200 if found else 404, {})

            def answer(self, status: int, payload: dict[str, Any], retry_after: str | None = None) -> None:
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                if retry_after is not None:
                    self.send_header("Retry-After", retry_after)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def answer_bytes(self, data: bytes) -> None:
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler


def chat_event(text: str, *, space: str = "spaces/DM1", space_type: str = "DIRECT_MESSAGE", thread: str | None = None,
               name: str | None = None, email: str = "ada@example.com", user: str = "users/111",
               sender_type: str = "HUMAN", **message: Any) -> dict[str, Any]:
    """A native Chat MESSAGE event as Chat publishes it to an app's topic."""
    space_name = space
    msg: dict[str, Any] = {
        "name": name or f"{space_name}/messages/u{time.time_ns()}",
        "sender": {"name": user, "displayName": "Ada", "email": email, "type": sender_type},
        "createTime": "2026-12-11T10:00:00.123456789Z", "text": text, "argumentText": text,
        "thread": {"name": thread or f"{space_name}/threads/u{time.time_ns()}"}} | message
    return {"type": "MESSAGE", "eventTime": "2026-12-11T10:00:00.2Z", "message": msg,
            "space": {"name": space_name, "spaceType": space_type,
                      "displayName": "Team" if space_type == "SPACE" else ""},
            "user": msg["sender"]}


def certificate(key: rsa.RSAPrivateKey) -> str:
    """A self-signed PEM X.509 certificate of *key*'s public half, as Google publishes its keys."""
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "federated-signon.system.gserviceaccount.com")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=14)).sign(key, hashes.SHA256()))
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def sign(header: dict[str, Any], claims: dict[str, Any], key: rsa.RSAPrivateKey) -> str:
    """A compact JWS of *claims*, RS256-signed with *key* whatever *header* says."""
    signing = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(claims).encode())}"
    return f"{signing}.{_b64(key.sign(signing.encode(), padding.PKCS1v15(), hashes.SHA256()))}"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
