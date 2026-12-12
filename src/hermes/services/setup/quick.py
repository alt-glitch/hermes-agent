"""The missing optional tool and messaging keys from the profile's environment catalog."""

import json
from functools import cache
from importlib import resources
from typing import NamedTuple

from hermes.core.config.env import UNWRITABLE
from hermes.core.config.env_settings import EnvSetting, env_settings
from hermes.core.secret import Secret
from hermes.gateway.platform_fields import RELAY_NOTICE, exclusive_relay, validate
from hermes.services import setup
from hermes.services.setup import current
from hermes.services.setup.changes import SetEnv, SetKey
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Cancelled, Ctx, Flow, ask
from hermes.services.setup.steps import Cancel, Checked, Checklist, Keyed, Masked, Text, Typed, env_name

_PLATFORMS = {"TELEGRAM": "📱 Telegram", "DISCORD": "💬 Discord", "SLACK": "💼 Slack"}


class Prompt(NamedTuple):
    description: str
    label: str
    url: str


@cache
def _labels() -> dict[str, Prompt]:
    """User-facing strings from main's optional settings. The shared catalog decides which are secret."""
    raw = resources.files(setup).joinpath("quick.json").read_text(encoding="utf-8")
    return {key: Prompt(*values) for key, values in json.loads(raw).items()}


def describe(name: str) -> Prompt:
    return _labels().get(name, Prompt(name.replace("_", " ").title(), name, ""))


def value(ctx: Ctx, name: str, *, private: bool, keep: bool = False) -> Flow[SetEnv | SetKey | None]:
    """An empty answer retains the old value. Validation failures never include entered credentials."""
    prompt = describe(name)
    label = f"  {prompt.label}" + (" (Enter to keep)" if keep else "") + ": "
    ctx.info(f"  {prompt.description}")
    if prompt.url:
        ctx.info(f"  {prompt.url}")
    while True:
        answer = yield from ask(Masked(label) if private else Text(label), f"setup.key.{name}")
        if isinstance(answer, Cancel):
            raise Cancelled
        raw = answer.value.reveal() if isinstance(answer, Keyed) else answer.text if isinstance(answer, Typed) else ""
        if UNWRITABLE.search(raw):
            ctx.warning(f"Enter a single value for {name}.")
            continue
        text = raw.strip()
        if not text:
            return None
        try:
            validate(name, text)
        except ValueError as error:
            ctx.warning(str(error))
            continue
        return SetKey(env_name(name), Secret(text)) if private else SetEnv(env_name(name), text)


def _prompt(ctx: Ctx, files: Files, setting: EnvSetting) -> Flow[None]:
    change = yield from value(ctx, setting.name, private=setting.secret or setting.name.endswith("_PROXY"))
    if change is None:
        ctx.info(f"  Skipped {setting.name}")
    else:
        files.apply(change)
        ctx.success(f"Saved {setting.name}")


def missing(ctx: Ctx, files: Files) -> Flow[bool]:
    now = current.read(files.store, ctx.environ)
    unset = [setting for setting in env_settings() if not now.value(setting.name)]
    tools = [setting for setting in unset if setting.category == "tool"]
    if tools:
        ctx.header("Tool API Keys", gap=True)
        labels = tuple(describe(s.name).description + (f" → {', '.join(s.tools[:2])}" if s.tools else "")
                       for s in tools)
        selected = yield from ask(Checklist("Which tools would you like to configure?", labels), "quick.tools")
        assert isinstance(selected, Checked)
        for index in sorted(selected.indices):
            yield from _prompt(ctx, files, tools[index])
    groups: dict[str, list[EnvSetting]] = {}
    for setting in unset:
        # config check also lists adapter-discovered variables. Quick setup asks only the
        # basic prompts from the optional settings table.
        if setting.category == "messaging" and not setting.advanced and setting.name in _labels():
            prefix = setting.name.partition("_")[0]
            if prefix in _PLATFORMS:
                groups.setdefault(_PLATFORMS[prefix], []).append(setting)
    if groups and exclusive_relay({**ctx.environ, **now.env}, files.store.user()):
        ctx.warning(RELAY_NOTICE)
        return True
    if groups:
        ctx.header("Messaging Platforms", gap=True)
        ctx.info("Connect Hermes to messaging apps to chat from anywhere.",
                 "You can configure these later with 'hermes setup gateway'.")
        platforms = Checklist("Which platforms would you like to set up?", tuple(groups))
        selected = yield from ask(platforms, "quick.messaging")
        assert isinstance(selected, Checked)
        for index in sorted(selected.indices):
            name = platforms.items[index]
            ctx.header(name)
            for setting in groups[name]:
                yield from _prompt(ctx, files, setting)
    return bool(tools or groups)
