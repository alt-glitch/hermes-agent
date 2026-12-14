"""The user's own computer as a second place tools act on (`device="user"`).

A Hermes Desktop app connected to this backend from another machine can declare the computer it runs on. A
conversation with such a device offers an optional `device` parameter on its device-capable tools and a "User's
computer" system-prompt block; a `device="user"` call runs on that computer through `device.*` requests to the one
declaring connection, with the user's consent per action (`device.authorize`). The host side (the sticky route per
conversation, the requests on the wire) is the RPC server's; this package is what the tools need.

- `descriptor`: `UserDevice` (the declared facts), its fingerprint, the tools it is offered on.
- `schema`: the `device` property on copies of the wire definitions. `prompt`: the system-prompt block.
- `route`: the `DeviceRoute` protocol, its grants, the request error, a call's grant.
- `backend`: the `device` terminal backend (`device.exec`). `dispatch`: the seam around a handler.
"""

__all__ = ["backend", "descriptor", "dispatch", "prompt", "route", "schema"]
