"""The user's own computer behind a conversation: what a Desktop connection declared, and each conversation's sticky
route to it. `main`'s `gateway/user_device_bridge.py`.

A Desktop that reaches this backend from another machine may declare the computer it runs on (`device.declare`,
kept on its `Connection`). A conversation then has a **sticky device**: the descriptor and connection of the most
recent device-declaring connection that sent a turn in it (`DeviceRoutes.note`). It changes only when that
connection declares again or another device's connection sends a turn. A disconnect does not drop it: the tools and
prompt stay, and a `device="user"` call answers the not-connected sentence until the app is back. Off (the setting,
or this agent in `off_profiles`) **withdraws** it: same facts, every call refused with the turned-off sentence; the
same device declaring again restores it with no grants. A conversation that had no device while the setting was
Off never gets one. Every `device.*` request goes to the declaring connection alone and names the owning profile.
"""

import re
import threading
from collections.abc import Callable
from dataclasses import replace

from hermes.core.json import JsonMapping
from hermes.core.units import Seconds
from hermes.rpc.desktop import DesktopError
from hermes.rpc.methods import DeviceOff
from hermes.rpc.server import Connection, Fail, ParamPath
from hermes.rpc.types import SessionId
from hermes.tools.device.descriptor import UserDevice
from hermes.tools.device.route import DeviceRequestError, GrantBook


class SessionDeviceRoute:
    """One conversation's user device: the `DeviceRoute` its tools talk to."""

    def __init__(self, profile: str, session: SessionId, device: UserDevice, connection: Connection) -> None:
        self.profile, self.session = profile, session
        self._device, self.connection = device, connection
        self._grants = GrantBook()
        self._withdrawn = False
        self.device_off = False  # withdrawn because the whole computer went Off, not just this agent

    @property
    def device(self) -> UserDevice:
        return self._device

    @property
    def grants(self) -> GrantBook:
        return self._grants

    @property
    def withdrawn(self) -> bool:
        return self._withdrawn

    def withdraw(self, *, device_off: bool = False) -> None:
        self._withdrawn, self.device_off = True, device_off
        self._grants.drop()

    def redeclare(self, device: UserDevice, connection: Connection) -> None:
        """The same device declared again (a mode change, a reconnect, or On after Off). A route that names its
        agent keeps its grants across a mode change: the app refuses a revoked one (4403) and it is asked again."""
        if self._withdrawn:
            self._withdrawn = False
            self._grants.drop()
        self.connection, self._device = connection, device

    def move_to(self, declared: UserDevice | DeviceOff) -> None:
        """The saved connection that *declared* the device (none for an Off declaration) judges this route now:
        its per-agent setting decides whether a later declaration hands the device back."""
        owner = declared.connection_id if isinstance(declared, UserDevice) else ""
        self._device = replace(self._device, connection_id=owner)

    def connected(self) -> bool:
        declared = self.connection.device
        return (not self._withdrawn and not self.connection.closed and self.connection.desktop is not None
                and declared is not None and declared.device_id == self._device.device_id)

    def request(self, method: str, params: JsonMapping, *, timeout: Seconds,
                cancelled: Callable[[], bool]) -> JsonMapping:
        if self._withdrawn:
            raise DeviceRequestError(0, "the user turned off Execution on this computer")
        desktop = self.connection.desktop
        if desktop is None or not self.connected():
            raise DeviceRequestError(0, "the Hermes Desktop app is not connected")
        # The owning profile rides every request: the app judges that agent's setting, never the one on screen.
        owned = {**params, "profile": self.profile}
        try:
            return desktop.request(self.session, method, owned, timeout=timeout, cancelled=cancelled)
        except DesktopError as error:
            raise DeviceRequestError(error.code, error.message) from None


class DeviceRoutes:
    """Every conversation's sticky route on this server (one profile)."""

    def __init__(self, profile: str) -> None:
        self.profile = profile
        self._lock = threading.Lock()
        self._routes: dict[SessionId, SessionDeviceRoute] = {}

    def _off(self, device: UserDevice | DeviceOff) -> bool:
        """The declaration is Off for this server's agent: the whole computer, or this profile in `off_profiles`."""
        return isinstance(device, DeviceOff) or self.profile in device.off_profiles

    def declare(self, connection: Connection, device: UserDevice | DeviceOff | None) -> None:
        """`device.declare`: record it on *connection* and move every route this concerns to it."""
        connection.device = device
        device_id = device.device_id if device is not None else None
        connection_id = device.connection_id if isinstance(device, UserDevice) else None
        with self._lock:
            for key, route in list(self._routes.items()):
                mine = route.connection is connection
                same = device_id is not None and route.device.device_id == device_id
                # One agent's setting is per saved connection: it reaches the routes that connection declared and
                # never another saved connection's to this backend (same device id).
                own = same and route.device.connection_id == connection_id
                if not isinstance(device, UserDevice):
                    if mine or same:
                        route.withdraw(device_off=True)
                    continue
                if self._off(device):
                    if own:
                        route.withdraw()
                    continue
                # Only a withdrawn route moves to the declaring socket: a live one stays on the socket serving it.
                if not (mine or (route.withdrawn and (own or (same and route.device_off)))):
                    continue
                if same:
                    route.redeclare(device, connection)
                else:
                    self._routes[key] = SessionDeviceRoute(self.profile, key, device, connection)

    def note(self, session: SessionId, connection: Connection) -> None:
        """*connection* sent a turn in *session*: a device-declaring one becomes its sticky device."""
        device = connection.device
        if device is None:
            return
        with self._lock:
            route = self._routes.get(session)
            if route is not None and route.device.device_id == device.device_id:
                if isinstance(device, UserDevice) and not self._off(device):
                    route.redeclare(device, connection)   # a reconnect keeps the chat's grants
                else:  # reconnected with the setting Off: the chat keeps the device, withdrawn
                    # Its owner moves with it (the attaching connection's setting judges it now, main 7cc6e76ec7);
                    # the facts stay, an Off declaration carries none.
                    route.connection = connection
                    route.move_to(device)
                    route.withdraw(device_off=isinstance(device, DeviceOff))
                return
            if isinstance(device, UserDevice) and not self._off(device):
                self._routes[session] = SessionDeviceRoute(self.profile, session, device, connection)

    def route(self, session: SessionId) -> SessionDeviceRoute | None:
        with self._lock:
            return self._routes.get(session)

    def release(self, session: SessionId) -> None:
        """A deleted conversation lets go of its route (and the connection it holds) (`main` 295d4d1aaa)."""
        with self._lock:
            route = self._routes.pop(session, None)
        if route is not None:
            route.withdraw()


_DEVICE_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
_TEXT_MAX = 512
_TEXT = ("os_version", "hostname", "username", "home", "shell", "cwd", "temp_dir")


def check(device: UserDevice | DeviceOff) -> None:
    """`main`'s contract limits (`UserDeviceDescriptor`): refused as invalid params, naming the field."""
    if not _DEVICE_ID.fullmatch(device.device_id):
        raise Fail("invalid_params", "device_id is 8-64 letters, digits, _ or -", path=ParamPath("$.device.device_id"))
    if isinstance(device, DeviceOff):
        return
    for name in _TEXT:
        if len(getattr(device, name)) > _TEXT_MAX:
            raise Fail("invalid_params", f"{name} is at most {_TEXT_MAX} characters",
                       path=ParamPath(f"$.device.{name}"))
    if len(device.arch) > 32 or len(device.app_version) > 64 or len(device.connection_id) > 128:
        raise Fail("invalid_params", "arch, app_version or connection_id is too long", path=ParamPath("$.device"))
    if len(device.off_profiles) > 512 or any(len(name) > 128 for name in device.off_profiles):
        raise Fail("invalid_params", "off_profiles is at most 512 names of 128 characters",
                   path=ParamPath("$.device.off_profiles"))
