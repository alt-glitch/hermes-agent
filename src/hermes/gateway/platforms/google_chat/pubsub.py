"""Cloud Pub/Sub, as `main` received Chat's events: google-cloud-pubsub's streaming pull.

`Subscription.check` is `main`'s `get_subscription` at connect (a missing subscription or a service
account without `roles/pubsub.subscriber` keeps the platform down). `Subscription.run` is its
`SubscriberClient.subscribe` with `FlowControl(max_messages=...)` (one message at a time by default):
the library leases each message, extends its deadline while it is handled, and keeps the stream up.
Each message is handed to the event loop and acknowledged only after it was admitted; one that was not
is nacked, so Pub/Sub redelivers it and the ledger drops a repeat. A stream that dies is a lost
connection (the gateway reconnects); a refused credential or subscription is `Fatal`.

The endpoint is Google's, or the block's `pubsub_url`: an `http://host:port` stand-in on this machine is
reached over gRPC's local credentials, which carry the bot's token as Google's TLS channel does.
"""

import asyncio
import contextlib
import datetime as dt
import logging
import urllib.parse
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass
from typing import Any

import google.api_core.exceptions
import google.auth.credentials
import google.auth.transport.grpc
import google.auth.transport.requests
import grpc
from google.cloud import pubsub_v1
from google.cloud.pubsub_v1.subscriber.message import Message as PubsubMessage
from google.pubsub_v1.services.subscriber.transports.grpc import SubscriberGrpcTransport

from hermes.gateway.adapter import Fatal

log = logging.getLogger("hermes.gateway.platforms.google_chat")

PUBSUB = "https://pubsub.googleapis.com"
NOT_FOUND = "Pub/Sub subscription not found at configured path"
DENIED = "Service Account lacks roles/pubsub.subscriber on the subscription"


@dataclass(frozen=True, slots=True)
class Delivery:
    """One Pub/Sub message: its bytes, attributes, id and publish time (epoch seconds)."""

    data: bytes
    attributes: Mapping[str, str]
    message_id: str
    published: float | None


type Handler = Callable[[Delivery], Coroutine[Any, Any, None]]


def client(credentials: google.auth.credentials.Credentials, url: str = PUBSUB) -> pubsub_v1.SubscriberClient:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "http":
        plugin = google.auth.transport.grpc.AuthMetadataPlugin(credentials, google.auth.transport.requests.Request())
        channel = grpc.secure_channel(parts.netloc, grpc.composite_channel_credentials(
            grpc.local_channel_credentials(), grpc.metadata_call_credentials(plugin)))
        return pubsub_v1.SubscriberClient(transport=SubscriberGrpcTransport(channel=channel))
    options = {"api_endpoint": parts.netloc} if parts.netloc and url.rstrip("/") != PUBSUB else None
    return pubsub_v1.SubscriberClient(credentials=credentials, client_options=options)


class Subscription:
    def __init__(self, subscriber: pubsub_v1.SubscriberClient, path: str, max_messages: int) -> None:
        self.subscriber, self.path, self.max_messages = subscriber, path, max_messages

    async def check(self) -> None:
        """`main`'s check at connect: `Fatal` when the subscription is missing or not ours to read."""
        try:
            await asyncio.to_thread(self.subscriber.get_subscription, request={"subscription": self.path},
                                    timeout=20.0)
        except google.api_core.exceptions.NotFound:
            raise Fatal(NOT_FOUND) from None
        except google.api_core.exceptions.PermissionDenied:
            raise Fatal(DENIED) from None
        except google.api_core.exceptions.GoogleAPIError as error:
            raise OSError(f"subscription check failed: {error}") from None

    async def run(self, handle: Handler, closed: asyncio.Event) -> None:
        """Receive until *closed* is set (return) or the stream dies (`OSError`, or `Fatal`)."""
        loop = asyncio.get_running_loop()

        def deliver(message: PubsubMessage) -> None:   # a worker thread of the library's scheduler
            if closed.is_set():
                message.nack()
                return
            stamp = message.publish_time
            delivery = Delivery(bytes(message.data), dict(message.attributes or {}), str(message.message_id),
                                stamp.timestamp() if isinstance(stamp, dt.datetime) else None)
            try:
                asyncio.run_coroutine_threadsafe(handle(delivery), loop).result()
            except BaseException as error:   # not admitted (or the loop is going away): Pub/Sub redelivers it
                log.warning("google_chat: a Pub/Sub message was not admitted (%s); it will be redelivered", error)
                message.nack()
                return
            message.ack()

        future = self.subscriber.subscribe(self.path, callback=deliver,
                                           flow_control=pubsub_v1.types.FlowControl(max_messages=self.max_messages))
        stream, stop = asyncio.wrap_future(future), asyncio.ensure_future(closed.wait())
        try:
            await asyncio.wait({stream, stop}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop.cancel()
            if not future.done():
                future.cancel()
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(future.result, 10.0)
        if closed.is_set():
            return
        error = None if stream.cancelled() else stream.exception()
        if isinstance(error, google.api_core.exceptions.Unauthenticated):
            raise Fatal("Pub/Sub authentication failed; check service-account credentials and gateway logs")
        if isinstance(error, google.api_core.exceptions.PermissionDenied):
            raise Fatal(DENIED)
        if isinstance(error, google.api_core.exceptions.NotFound):
            raise Fatal(NOT_FOUND)
        raise OSError(f"the Pub/Sub stream ended: {error or 'closed by the server'}")

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            await asyncio.to_thread(self.subscriber.close)
