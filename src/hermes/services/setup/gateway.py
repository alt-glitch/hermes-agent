"""Configure gateway adapters from their own declarations, without loading them or starting a gateway."""

import sys
from collections.abc import Mapping
from types import SimpleNamespace

from hermes.core.config.store import Unreadable
from hermes.core.home import Home
from hermes.core.scalars import parse_bool
from hermes.gateway import PlatformSpec, commands, platform_fields, platforms
from hermes.gateway.config import plugin_disabled
from hermes.services.setup import platform_plugins, quick
from hermes.services.setup.changes import SetEnv, SetKey, SetValue
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Ctx, Flow, ask
from hermes.services.setup.steps import Checked, Checklist, env_name
from hermes.services.setup.wizard import choice, yes_no

_ICONS = {
    "a2a": "🧩", "bluebubbles": "💬", "buzz": "🐝", "discord": "🎮", "email": "📧", "google_chat": "💬",
    "irc": "💬", "line": "💚", "matrix": "🔐", "mattermost": "💬", "ntfy": "🔔", "photon": "📱",
    "raft": "🔔", "signal": "📡", "simplex": "🔒", "slack": "💼", "sms": "📱", "teams": "💼",
    "telegram": "✈️", "whatsapp": "💬", "whatsapp_cloud": "📱",
}
_SKIP = {"loopback", "webhook", "msgraph_webhook"}


def _values(ctx: Ctx, files: Files) -> dict[str, str]:
    return {**ctx.environ, **files.store.env().resolve(ctx.environ)}


def _ready(spec: PlatformSpec, values: Mapping[str, str], provided: set[str]) -> bool:
    keys = platform_fields.keys(spec)
    present = provided | {key for key in (*keys, *spec.env) if values.get(key, "").strip()}
    return (all(key in present for key in keys if platform_fields.field(spec, key, values, {}).required)
            and (not spec.env or bool(present.intersection(spec.env))
                 or (spec.switched_on is not None and spec.switched_on())))


def _selected(spec: PlatformSpec, user: Mapping[str, object], values: Mapping[str, str]) -> bool:
    return (not plugin_disabled(user, spec.name) and _ready(spec, values, set())
            and platform_fields.enabled(spec, user, values))


def _access(ctx: Ctx, spec: PlatformSpec, values: Mapping[str, str], changes: list[SetKey | SetEnv]
            ) -> Flow[SetValue | None]:
    """Use the selected platform's access controls. Never change the gateway-wide policy."""
    allowed = f"{spec.env_prefix}_ALLOWED_USERS"
    if spec.trusted or values.get(allowed) or any(change.name == allowed for change in changes):
        return None
    flag = env_name(f"{spec.env_prefix}_ALLOW_ALL_USERS")
    if parse_bool(values.get(flag)) or parse_bool(values.get("GATEWAY_ALLOW_ALL_USERS")):
        ctx.warning("Open access is already enabled. Check your gateway access settings.")
        return None
    policy = yield from choice(ctx, "How should unauthorized users be handled?", (
        "Enable open access for this platform", "Use DM pairing and approve each request",
        "Politely decline unknown senders", "Ignore unknown senders"),
        3 if spec.stranger == "ignore" else 1, "gateway.access")
    if policy == 0:
        if (yield from yes_no("Allow anyone to use this bot?", False, "gateway.allow_all")):
            changes.append(SetEnv(flag, "true"))
        return None
    if policy == 1:
        ctx.info(f"Approve with: hermes pairing approve {spec.name} <code>")
    return SetValue((spec.name, "unauthorized_dm_behavior"), ("", "pair", "decline", "ignore")[policy], always=True)


def _edit(ctx: Ctx, files: Files, spec: PlatformSpec) -> Flow[None]:
    label = platform_plugins.label(spec.label)
    values, user = _values(ctx, files), files.store.user()
    ctx.header(f"{label} Setup")
    if blocked := plugin_disabled(user, spec.name):
        ctx.warning(f"Enable {blocked} with hermes plugins enable {blocked} first.")
        return
    active = platform_fields.enabled(spec, user, values)
    if active and _ready(spec, values, set()):
        action = yield from choice(ctx, f"{label} is already configured.", (
            "Keep current settings", "Edit settings", "Disconnect and keep credentials"), 0, "gateway.edit")
        if action == 0:
            return
        if action == 2:
            files.apply(SetValue((spec.name, "enabled"), False, always=True))
            ctx.success(f"{label} disconnected. Saved credentials were kept.")
            return
    keys = platform_fields.keys(spec)
    raw = files.store.env().raw
    changes: list[SetKey | SetEnv] = []
    ctx.info("Press Enter to keep an existing value or skip an optional field.")
    for key in keys:
        field = platform_fields.field(spec, key, values, raw)
        if field.required and not values.get(key):
            ctx.info(f"Required — {key}")
        change = yield from quick.value(ctx, key, private=field.kind == "secret", keep=bool(values.get(key)))
        if change:
            changes.append(change)
        elif field.required and not values.get(key):
            ctx.warning(f"{key} is required. No {label} settings were changed.")
            return
    if not _ready(spec, values, {field.name for field in changes}):
        ctx.warning(f"Set one of {', '.join(spec.env)}. No {label} settings were changed.")
        return
    policy = yield from _access(ctx, spec, values, changes)
    before = {name: raw.get(name) for name in (*keys, *(change.name for change in changes))}
    if changes and not files.apply_env(changes, before):
        ctx.warning(f"{label} settings changed while you were editing. Review them and try again.")
        return
    if policy:
        files.apply(policy)
    current = _values(ctx, files)
    if not platform_fields.enabled(spec, files.store.user(), current):
        if not parse_bool(current.get(f"{spec.env_prefix}_ENABLED"), default=True):
            ctx.warning(f"{spec.env_prefix}_ENABLED is off. Credentials saved, {label} remains disabled.")
            return
        if not (yield from yes_no(f"Enable {label}?", False, "gateway.enable")):
            return
        files.apply(SetValue((spec.name, "enabled"), True, always=True))
    ctx.success(f"{label} configured.")
    home = spec.home_env or f"{spec.env_prefix}_HOME_CHANNEL"
    if not spec.trusted and not current.get(home) and not current.get(spec.home_default or ""):
        ctx.info(f"Use /sethome in {label} to choose a destination for cron jobs and notifications.")


def _service(ctx: Ctx) -> Flow[None]:
    from hermes.core.platform import is_container
    from hermes.gateway import StartOutcome, start_if_installed

    home = Home.at(ctx.home)
    if commands.running(home):
        ctx.info("Restart the running gateway to apply these changes with hermes gateway restart.")
        return
    if is_container() or not home.profile.is_default:
        ctx.info("Use hermes gateway run to start the gateway in the foreground.")
        return
    if not (yield from yes_no("Run Hermes in the background for messaging and routines?", False,
                              "gateway.background")):
        ctx.info("Start manually with hermes gateway run.")
        return
    result = start_if_installed(home, ctx.environ)
    if result.outcome != StartOutcome.NOT_INSTALLED:
        ctx.info(*result.lines)
        return
    if (yield from yes_no("Install the gateway service and start it at login?", False, "gateway.install")):
        args = SimpleNamespace(start_now=True, start_on_login=True, if_missing=True)
        if commands.install(SimpleNamespace(home=home, environ=ctx.environ, args=args)):
            ctx.warning("Could not install the gateway service. Retry with hermes gateway install.")


def configure(ctx: Ctx, files: Files) -> Flow[None]:
    ctx.header("Messaging Platforms")
    ctx.info("Connect to messaging platforms to chat with Hermes from anywhere.",
             "Toggle with Space, confirm with Enter.", None)
    user, values = files.store.user(), _values(ctx, files)
    if platform_fields.exclusive_relay(values, user):
        ctx.warning(platform_fields.RELAY_NOTICE)
        return
    extra, offers = platform_plugins.inventory(ctx)
    specs = sorted((spec for spec in (*platforms.SPECS, *extra) if spec.name not in _SKIP
                    and not (sys.platform == "win32" and spec.name == "matrix")),
                   key=lambda spec: (spec.name != "mattermost", spec.name))
    selected = frozenset(i for i, spec in enumerate(specs) if _selected(spec, user, values))
    labels = []
    for index, spec in enumerate(specs):
        status = "configured" if index in selected else "not configured"
        labels.append(f"{_ICONS.get(spec.name, '💬')} {platform_plugins.label(spec.label)}  ({status})")
    labels.extend(offer.display() for offer in offers)
    answer = yield from ask(Checklist("Select platforms to configure:", tuple(labels), selected), "gateway.platforms")
    assert isinstance(answer, Checked)
    if not answer.indices:
        ctx.info("No platforms selected. Run 'hermes setup gateway' later to configure.")
    for index in sorted(answer.indices):
        rows = (specs[index],) if index < len(specs) else (yield from platform_plugins.enable(
            ctx, offers[index - len(specs)]))
        for row in rows:
            try:
                yield from _edit(ctx, files, row)
            except (OSError, Unreadable):
                ctx.warning("Platform settings could not be saved. Check the profile and try again.")
    yield from _service(ctx)
