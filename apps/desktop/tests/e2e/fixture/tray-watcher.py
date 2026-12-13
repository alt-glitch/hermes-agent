"""Stands in for a desktop panel's tray host on a private session bus.

Usage: python -I tray-watcher.py   (DBUS_SESSION_BUS_ADDRESS names the bus)
Owns org.kde.StatusNotifierWatcher, as KDE, XFCE or a GNOME tray extension does, says a host is
registered, and accepts every item that registers. Prints "ready" once the name is owned, then
"call <member>" for each method called on it, until killed. It needs jeepney (in the repository's virtualenv).
"""

import sys

from jeepney import HeaderFields, MessageType, new_method_return
from jeepney.bus_messages import message_bus
from jeepney.io.blocking import open_dbus_connection

NAME = "org.kde.StatusNotifierWatcher"
PROPERTIES = "org.freedesktop.DBus.Properties"

connection = open_dbus_connection(bus="SESSION")
reply = connection.send_and_get_reply(message_bus.RequestName(NAME, 4))
if reply.body[0] != 1:
    sys.exit(f"could not own {NAME}: {reply.body[0]}")
print("ready", flush=True)

while True:
    message = connection.receive()
    if message.header.message_type != MessageType.method_call:
        continue
    fields = message.header.fields
    member = fields.get(HeaderFields.member)
    interface = fields.get(HeaderFields.interface)
    print("call", member, flush=True)
    if interface == PROPERTIES and member == "Get":
        prop = message.body[1]
        value = ("b", True) if prop == "IsStatusNotifierHostRegistered" else ("i", 0)
        connection.send(new_method_return(message, "v", (value,)))
    elif interface == PROPERTIES and member == "GetAll":
        connection.send(new_method_return(message, "a{sv}", ({"IsStatusNotifierHostRegistered": ("b", True)},)))
    else:
        connection.send(new_method_return(message))
