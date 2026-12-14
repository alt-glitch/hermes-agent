"""Bot Mode, as the gateway hosts it: the cron targets that are not chats (a profile's Bot Chat, the
Inbox, a group chat).

The gateway serves every profile in one process, so what `main` did across processes (a delivery door
dialled over the target profile's socket, receipts in `runtime/bot_live_delivery/`) is a call on the
target profile's live rpc registry here, made idempotent by the request id the registry stores.

Modules:
- ``botchat``: a profile's canonical Bot Chat (the session titled `Bot Chat`): found, created when
  missing, and a message admitted into it once per `DeliveryId`.
- ``inbox``: a finished cron run's own session filed into its profile's Inbox (`cron_inbox` marker,
  unread through `last_read_at`), as `main`'s `cron/inbox.py`.
- ``rooms``: one cron result posted into a group chat's log, as `main`'s
  `cron/scheduler_delivery_room.py` (the post only; the room driver is not here).
- ``lanes``: the three as `hermes.gateway.cron_host.Lane`s over the profiles this gateway serves.
- ``door``: `message_agent`'s door into the Bot Chats served here, and the wait that wakes the sender.
- ``waits``: a sender's open requests as its "Waiting on teammates" strip reads them (`bots.deliveries`).
"""
from hermes.gateway.bots.botchat import Admitted, DeliveryId, admit, cron_message, delivery_id, ensure, find
from hermes.gateway.bots.discussion import drive
from hermes.gateway.bots.door import GatewayDoor, watch
from hermes.gateway.bots.inbox import file_run
from hermes.gateway.bots.lanes import Peers, lanes
from hermes.gateway.bots.rooms import Address, LocalGroups, Post, Refused, RoomId, gateway_id, post
from hermes.gateway.bots.waits import Waits

__all__ = [
    "Address", "Admitted", "DeliveryId", "GatewayDoor", "LocalGroups", "Peers", "Post", "Refused", "RoomId", "Waits",
    "admit", "cron_message", "delivery_id", "drive", "ensure", "file_run", "find", "gateway_id", "lanes", "post",
    "watch",
]
