"""Gateway and per-platform settings, parsed once from a profile's effective config and secrets.

A platform is switched on by an `enabled: true` the user wrote, or, with no `enabled` written, by
its credential variables in the profile's `.env`/environment (`platform_settings`). Its settings
come from a block under any of the spellings users have (`<name>:`, `platforms.<name>`,
`gateway.<name>`, `gateway.platforms.<name>`; later ones win key by key). Keys of a block the
user wrote that are not typed fields are the adapter's own (`extra`), as `main` promotes them; a
default the profile only inherits from the config table is not, so the user's variable wins over it.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from hermes.core.config.views import TerminalSection
from hermes.core.home import account_home
from hermes.core.media_delivery import Policy as MediaPolicy
from hermes.core.paths import CWD_PLACEHOLDERS
from hermes.core.scalars import parse_bool
from hermes.core.secret import Secret
from hermes.gateway.inbound.burst import Busy
from hermes.gateway.slash_access import Approvals
from hermes.gateway.types import ChatId, ThreadId, ids

if TYPE_CHECKING:
    from hermes.gateway.adapter import JobTrigger, Listener

type ReplyMode = Literal["off", "first", "all"]
# What makes a variable a credential, by `main`'s naming (`TELEGRAM_BOT_TOKEN`, `WEBHOOK_SECRET`,
# `EMAIL_PASSWORD`, `BUZZ_PRIVATE_KEY`). A narrow copy of the redactor's rule: importing the redactor
# costs a boot 18 ms.
_CREDENTIAL_SUFFIXES = ("_TOKEN", "_SECRET", "_PASSWORD", "_KEY")
_TYPED = frozenset({"enabled", "token", "api_key", "home_channel", "reply_to_mode", "extra",
                    "gateway_restart_notification", "typing_indicator", "typing_status_text", "channel_overrides"})


@dataclass(frozen=True, slots=True)
class HomeChannel:
    """Where notices for a platform go when no chat asked (restart notices, cron deliveries)."""

    chat_id: ChatId
    thread_id: ThreadId | None = None
    name: str | None = None


@dataclass(frozen=True, slots=True)
class PlatformSettings:
    """One platform's settings for one profile. `secrets` is the profile's environment (its
    `.env` over the process environment), so an adapter reads its own variables from a value,
    never from `os.environ`.

    Credentials stay `Secret` until the line that puts them on the wire (or into the token lock's
    hash): `token` and `api_key`, and any other through `secret()`. `env()` refuses a variable
    named like a credential, so a token cannot leave as plain text by the convenient path.
    `extra` and `secrets` are left out of the repr: both can hold credentials."""

    name: str
    enabled: bool = True
    token: Secret | None = None
    api_key: Secret | None = None
    home_channel: HomeChannel | None = None
    reply_to_mode: ReplyMode = "first"
    restart_notice: bool = True
    typing: bool = True
    typing_text: str | None = None
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False)
    secrets: Mapping[str, str] = field(default_factory=dict, repr=False)
    listener: Listener | None = None   # run 3: where an HTTP-receiving adapter is served (None: its own port)
    jobs: JobTrigger | None = None     # run 4: runs this profile's cron jobs now (a webhook's `cron_job` route)
    # Why inbound is acknowledged and dropped instead of reaching the agent ("": it reaches it): a consumer
    # `main` had that this version does not (the Teams meeting pipeline for Graph notifications).
    drop_inbound: str = ""
    # False when `token` is only the platform's first variable and that is no credential (SimpleX's URL,
    # email's address): it still keys the token lock, but is not masked as a secret in what is reported.
    token_is_credential: bool = True
    # `gateway.trust_env`: whether the generic proxy variables (HTTPS_PROXY, ...) apply (`platforms/proxy.py`)
    trust_env: bool = True

    def env(self, name: str, default: str | None = None) -> str | None:
        """A setting from the profile's environment; blank counts as unset. A credential is read
        with `secret`: asking for one here raises `ValueError`."""
        if is_credential(name):
            raise ValueError(f"{name} is a credential: read it with PlatformSettings.secret")
        value = self.secrets.get(name)
        return value if value not in (None, "") else default

    def secret(self, variable: str | None, key: str | None = None) -> Secret | None:
        """A credential: *variable* from the profile's environment, else *key* of the platform's
        block when it is text or a number (a `true` there is never a key), stripped; None when
        neither is set and not blank."""
        raw: object = self.secrets.get(variable) if variable else None
        if not (isinstance(raw, str) and raw.strip()) and key is not None:
            raw = self.extra.get(key)
        text = str(raw).strip() if isinstance(raw, str | int | float) and not isinstance(raw, bool) else ""
        return Secret(text) if text else None

    @property
    def credentials(self) -> tuple[Secret, ...]:
        """Every credential this platform could hold: `token` (when it is one), `api_key`, the profile's
        credential-named variables and the block's credential-named keys. What the gateway masks
        in a failure it reports, whatever the server quoted back."""
        token = self.token if self.token_is_credential else None
        found = [token, self.api_key, *(self.secret(name) for name in self.secrets if is_credential(name)),
                 *(self.secret(None, key) for key in self.extra if is_credential(f"_{key}".upper()))]
        return tuple(secret for secret in found if secret is not None)


def is_credential(variable: str) -> bool:
    """Whether an environment variable holds a credential, by its name."""
    return variable.isupper() and variable.endswith(_CREDENTIAL_SUFFIXES)


def _block(tree: Mapping[str, Any], name: str) -> dict[str, Any] | None:
    """The platform's block merged over every spelling, or None when none is present."""
    found: dict[str, Any] | None = None
    gateway = _mapping(tree.get("gateway"))
    for source in (tree, _mapping(tree.get("platforms")), gateway, _mapping(gateway.get("platforms"))):
        block = source.get(name)
        if isinstance(block, Mapping):
            found = {**(found or {}), **block}
        elif block is True:
            found = found or {}
    return found


def _explicit(user: Mapping[str, Any], name: str) -> bool | None:
    """The `enabled` the user wrote for *name*, by `main`'s precedence (`gateway/config_loader.py`
    `merge_platform_sections`, `bridge_platform_shared_keys`): a top-level `<name>:` block, then
    `gateway.<name>`, then `platforms.<name>`, then `gateway.platforms.<name>`. None: never written."""
    gateway = _mapping(user.get("gateway"))
    for source in (user, gateway, _mapping(user.get("platforms")), _mapping(gateway.get("platforms"))):
        block = source.get(name)
        if isinstance(block, Mapping) and "enabled" in block:
            return parse_bool(block["enabled"], default=False)
    return None


def _credentials(secrets: Mapping[str, str], env_names: tuple[str, ...], requires: tuple[str, ...],
                 block: Mapping[str, Any] | None) -> bool:
    """Whether the variables that switch the platform on are set and not blank (`main`'s
    `EnvCred`): every one of *requires*, else any of *env_names*. A platform with no variable at all
    (loopback) has nothing to wait for: its block is its whole setup."""
    if requires:
        return all(_text(secrets.get(variable)) for variable in requires)
    if env_names:
        return any(_text(secrets.get(variable)) for variable in env_names)
    return block is not None


def platform_settings(tree: Mapping[str, Any], user: Mapping[str, Any], secrets: Mapping[str, str], name: str,
                      env_names: tuple[str, ...], env_prefix: str, *, home_env: str | None = None,
                      home_default: str | None = None, requires: tuple[str, ...] = (),
                      switched_on: Callable[[], bool] | None = None,
                      home: str | None = None) -> PlatformSettings | None:
    """The settings of platform *name*, or None when it is off. As on `main`, an `enabled` the user
    wrote decides (`false` wins over credentials in `.env`); without one, the platform runs when its
    credentials are set (`_credentials`). A block without `enabled` only carries settings: a
    `slack:` block of display options, or a `webhook:` block, starts nothing by itself, so a
    platform never connects without what it needs (main 7ff8aae8fb, e140c02d51; the platform-enable
    pass "is_connected MUST gate").

    The home channel is `main`'s: the variable *home_env* (default `<PREFIX>_HOME_CHANNEL`) with
    its `_THREAD_ID` and `_NAME` siblings wins over `home_channel` in config.yaml, and with neither
    the value of *home_default* (IRC's channel, ntfy's topic), then the constant *home*, is the home. A chat id
    is never split: `group:<id>` and `!room:server` are ids. *switched_on* is a plugin platform's own answer when
    its credentials are not in the environment (its pairing)."""
    explicit = _explicit(user, name)
    if explicit is False or (explicit is None and not _credentials(secrets, env_names, requires, _block(user, name))
                             and not (switched_on is not None and switched_on())):
        return None
    block = _block(tree, name) or {}
    if not parse_bool(secrets.get(f"{env_prefix}_ENABLED"), default=True):   # `WHATSAPP_ENABLED=false`, as `main`
        return None
    # Only what the user wrote: a default a profile merely inherits (`slack.require_mention: true`)
    # must not beat the variable the user set (`SLACK_REQUIRE_MENTION=false`), as on `main`, where an
    # explicit variable wins; the adapter's own default equals the table's.
    own = _block(user, name) or {}
    extra = {key: value for key, value in block.items() if key not in _TYPED and key in own}
    if isinstance(block.get("extra"), Mapping):
        extra.update(block["extra"])
    return PlatformSettings(
        name=name,
        token=_secret(_text(block.get("token")) or (secrets.get(env_names[0]) if env_names else None)),
        token_is_credential=bool(_text(block.get("token"))) or bool(env_names and is_credential(env_names[0])),
        api_key=_secret(_text(block.get("api_key"))),
        home_channel=_home(block.get("home_channel"), secrets, home_env or f"{env_prefix}_HOME_CHANNEL", home_default,
                           home),
        reply_to_mode=_reply_mode(secrets.get(f"{env_prefix}_REPLY_TO_MODE") or block.get("reply_to_mode")),
        restart_notice=parse_bool(block.get("gateway_restart_notification"), default=True),
        typing=parse_bool(block.get("typing_indicator"), default=True),
        typing_text=_text(block.get("typing_status_text")),
        extra=extra,
        secrets=secrets,
        trust_env=parse_bool(_mapping(tree.get("gateway")).get("trust_env"), default=True),
    )


def chat_cwd(tree: Mapping[str, Any], environ: Mapping[str, str]) -> str | None:
    """Where a new chat (or API) conversation runs, as `main`'s gateway set `TERMINAL_CWD` at start
    (`run_bootstrap._start_gateway_resolve_terminal_cwd`, `cwd_placeholder.py`): `terminal.cwd` (config.yaml over
    `TERMINAL_CWD`) when it names a directory; for a placeholder (`.`, `auto`, `cwd`, unset) on the local backend
    `MESSAGING_CWD`, else the account's home; on Docker with `docker_mount_cwd_to_workspace` and a
    `MESSAGING_CWD`, that; on any other backend None (the sandbox's own default). Never the profile home, where
    relative writes would land beside the profile's databases."""
    terminal = TerminalSection.of(tree)
    configured = (terminal.cwd or environ.get("TERMINAL_CWD") or "").strip()
    if configured.lower() not in CWD_PLACEHOLDERS:
        return configured
    backend = (terminal.backend or environ.get("TERMINAL_ENV") or "local").strip().lower()
    messaging = (environ.get("MESSAGING_CWD") or "").strip()
    if backend == "local":
        return messaging or str(account_home(environ))
    if backend == "docker" and terminal.docker_mount_cwd_to_workspace and messaging.lower() not in CWD_PLACEHOLDERS:
        return messaging
    return None


def plugin_disabled(tree: Mapping[str, Any], name: str) -> str | None:
    """The `plugins.disabled` entry that turns platform *name* off, or None. `main` ships each
    platform as a bundled plugin and a disabled one never registers; it answers to the key
    `hermes plugins disable` writes, `platforms/<name>`, and to its manifest name `<name>-platform`
    (main 643dea487b: a disable written under either must apply)."""
    listed = _mapping(tree.get("plugins")).get("disabled")
    if not isinstance(listed, list):
        return None
    return next((entry for entry in listed if entry in (f"platforms/{name}", f"{name}-platform")), None)


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: object) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    return text or None


def _secret(text: str | None) -> Secret | None:
    text = (text or "").strip()
    return Secret(text) if text else None


def _reply_mode(value: object) -> ReplyMode:
    text = (_text(value) or "first").lower()
    return "off" if text == "off" else "all" if text == "all" else "first"


def home_of(block: Mapping[str, Any], secrets: Mapping[str, str], variable: str) -> HomeChannel | None:
    """A platform's home channel from *variable* (with its `_THREAD_ID` and `_NAME` siblings), else its block's
    `home_channel`: what a Team Gateway (relay) platform reads, as the platform itself would (`main`'s relay
    egress asks the gateway config's `get_home_channel`)."""
    return _home(block.get("home_channel"), secrets, variable, None)


def _home(value: object, secrets: Mapping[str, str], variable: str, default: str | None,
          constant: str | None = None) -> HomeChannel | None:
    if chat := _text(secrets.get(variable)):
        thread = _text(secrets.get(f"{variable}_THREAD_ID"))
        return HomeChannel(chat_id=ids.chat_id(chat), thread_id=ids.thread_id(thread) if thread else None,
                           name=_text(secrets.get(f"{variable}_NAME")) or "Home")
    if isinstance(value, Mapping) and _text(value.get("chat_id")):
        thread = _text(value.get("thread_id"))
        return HomeChannel(chat_id=ids.chat_id(str(value["chat_id"]).strip()),
                           thread_id=ids.thread_id(thread) if thread else None,
                           name=_text(value.get("name")))
    if chat := _text(value) or (_text(secrets.get(default)) if default else None) or _text(constant):
        return HomeChannel(chat_id=ids.chat_id(chat), name="Home")
    return None


type BusyMode = Literal["interrupt", "queue", "steer"]


@dataclass(frozen=True, slots=True)
class Streaming:
    """`streaming.*`: off by default, so a reply is one final message."""

    enabled: bool = False
    edit_interval: float = 0.8
    buffer_threshold: int = 24
    cursor: str = " ▉"
    transport: Literal["auto", "draft", "edit"] = "auto"   # auto: a draft where the chat shows one, else edits


@dataclass(frozen=True, slots=True)
class GatewaySettings:
    """The gateway's own settings for one profile (`gateway.*`, `display.*`, `streaming.*` and the
    top-level keys `main` read)."""

    group_sessions_per_user: bool = True
    thread_sessions_per_user: bool = False
    busy_mode: BusyMode = "interrupt"
    busy_ack: bool = True
    streaming: Streaming = field(default_factory=Streaming)
    media: MediaPolicy = field(default_factory=MediaPolicy)
    write_sessions_json: bool = True
    busy_window: Busy = field(default_factory=Busy)
    stt: bool = True
    stranger: Stranger | None = None    # `unauthorized_dm_behavior` for every platform, when written
    confirm_new: bool = True            # `approvals.destructive_slash_confirm`: `/new` asks first
    model: str = ""                     # `model.default` (or a bare `model:`), for `/status` and `/new`
    provider: str = ""                  # `model.provider`
    approvals: Approvals = field(default_factory=Approvals)
    followup_grace: float = 3.0         # `HERMES_TELEGRAM_FOLLOWUP_GRACE_SECONDS`: a Telegram follow-up waits (0: off)

    @classmethod
    def parse(cls, tree: Mapping[str, Any], secrets: Mapping[str, str]) -> GatewaySettings:
        gateway = _mapping(tree.get("gateway"))
        display = _mapping(tree.get("display"))
        streaming = _mapping(tree.get("streaming"))

        def top(key: str, default: bool) -> bool:
            return parse_bool(tree.get(key, gateway.get(key)), default=default)

        mode = (secrets.get("HERMES_GATEWAY_BUSY_INPUT_MODE") or _text(display.get("busy_input_mode")) or "").lower()
        busy: BusyMode = "queue" if mode == "queue" else "steer" if mode == "steer" else "interrupt"
        model = tree.get("model")
        chosen = _mapping(model)
        enabled = parse_bool(streaming.get("enabled"), default=False) or bool(_text(streaming.get("mode")))
        return cls(
            group_sessions_per_user=top("group_sessions_per_user", True),
            thread_sessions_per_user=top("thread_sessions_per_user", False),
            busy_mode=busy,
            busy_ack=parse_bool(display.get("busy_ack_enabled"), default=True),
            streaming=Streaming(
                enabled=enabled and _text(streaming.get("transport")) != "off",
                edit_interval=_number(streaming.get("edit_interval"), 0.8, 0.1, 60.0),
                buffer_threshold=int(_number(streaming.get("buffer_threshold"), 24, 1, 10_000)),
                cursor=str(streaming.get("cursor", " ▉")),
                transport=_transport(streaming.get("transport")),
            ),
            media=MediaPolicy.parse(gateway, secrets),
            write_sessions_json=top("write_sessions_json", True),
            stt=parse_bool(_mapping(tree.get("stt")).get("enabled", tree.get("stt_enabled")), default=True),
            busy_window=Busy(_number(display.get("busy_text_debounce_seconds"), 0.35, 0.0, 10.0),
                             _number(display.get("busy_text_hard_cap_seconds"), 1.0, 0.0, 30.0)),
            stranger=stranger(tree.get("unauthorized_dm_behavior")),
            confirm_new=parse_bool(_mapping(tree.get("approvals")).get("destructive_slash_confirm"), default=True),
            approvals=Approvals.parse(_mapping(tree.get("approvals"))),
            model=str(chosen.get("default") or chosen.get("model") or "") if isinstance(model, Mapping)
            else str(model or ""),
            provider=str(chosen.get("provider") or ""),
            followup_grace=_seconds(secrets.get("HERMES_TELEGRAM_FOLLOWUP_GRACE_SECONDS"), 3.0),
        )


def _seconds(raw: str | None, default: float) -> float:
    """`main`'s `_float_env`: a number, else (unset, empty, malformed) *default*; never an error."""
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


type Stranger = Literal["pair", "decline", "ignore"]


def stranger(value: object) -> Stranger | None:
    """An `unauthorized_dm_behavior` value: what a stranger's DM gets; None when unset or unknown."""
    match str(value or "").strip().lower():
        case "pair":
            return "pair"
        case "decline":
            return "decline"
        case "ignore":
            return "ignore"
        case _:
            return None


def _transport(value: object) -> Literal["auto", "draft", "edit"]:
    text = (_text(value) or "auto").lower()
    return "draft" if text == "draft" else "edit" if text == "edit" else "auto"


def _number(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return min(max(number, lo), hi) if number == number else default
