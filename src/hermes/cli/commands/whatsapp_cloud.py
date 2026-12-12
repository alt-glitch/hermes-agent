"""Configure the selected profile's WhatsApp Business Cloud API adapter offline."""

import getpass
import re
import secrets
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.cli.commands.config import effective
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.fs import LockTimeout

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.config.env import EnvFile

_PREFIX = "WHATSAPP_CLOUD_"


@dataclass(frozen=True, slots=True)
class _Field:
    name: str
    label: str
    pattern: str
    help: str
    required: bool = False
    secret: bool = False

    def read(self, stored: bool) -> str:
        prompt = self.label + (" [Enter to keep]" if stored else "" if self.required else " [optional]") + " > "
        read = getpass.getpass if self.secret and sys.stdin.isatty() else input
        while value := read(prompt).strip():
            if re.fullmatch(self.pattern, value):
                return value
            print(self.help)
        if self.required and not stored:
            raise ValueError(f"{self.label} is required.")
        return ""


_FIELDS = (
    _Field("PHONE_NUMBER_ID", "Phone Number ID", "[0-9]{13,20}",
           "Use the 13-20 digit Phone Number ID shown below From in API Setup.", required=True),
    _Field("ACCESS_TOKEN", "Access Token", r"EAA[^\s]{97,}",
           "Enter the complete Meta token beginning with EAA, at least 100 characters.", required=True, secret=True),
    _Field("APP_SECRET", "App Secret", "[a-fA-F0-9]{32}",
           "Use the 32 hexadecimal characters shown under Settings → Basic.", secret=True),
    _Field("APP_ID", "App ID", "[0-9]{13,20}", "Enter the 13-20 digit App ID shown under Settings → Basic."),
    _Field("WABA_ID", "WhatsApp Business Account ID", "[0-9]{10,25}",
           "Enter the 10-25 digit WABA ID shown in API Setup."),
)


def _numbers() -> str:
    print("Enter phone numbers with country codes, separated by commas. * allows everyone.")
    while raw := input("Allowed users [Enter to keep] > ").strip():
        numbers = [re.sub(r"[\s+()-]", "", part) for part in raw.split(",")]
        if all(re.fullmatch(r"[0-9]+|\*", name) for name in numbers):
            return ",".join(dict.fromkeys(numbers))
        print("Check each phone number and remove any empty entries.")
    return ""


def _setup(ctx: Context) -> int:
    print("WhatsApp Business Cloud API setup")
    print("Open https://developers.facebook.com/apps and select WhatsApp → API Setup.")
    print("You will need an HTTPS webhook address to receive messages.")
    input("Press Enter to continue or Ctrl+C to cancel. ")
    seen = effective.secrets(ctx)
    fields: dict[str, str] = {}
    for item in _FIELDS:
        key = _PREFIX + item.name
        if value := item.read(bool(seen.get(key))):
            fields[key] = value
    verification = _PREFIX + "VERIFY_TOKEN"
    if not seen.get(verification) or input("Replace the webhook verify token? [y/N] ").strip().lower() in ("y", "yes"):
        fields[verification] = secrets.token_urlsafe(32)
    if users := _numbers():
        fields[_PREFIX + "ALLOWED_USERS"] = users

    def save(env: EnvFile) -> None:
        current = {**ctx.environ, **env.resolve(ctx.environ)}
        if any(current.get(name) != seen.get(name) for name in fields):
            raise ValueError("WhatsApp Cloud settings changed while you were editing. Reopen setup.")
        for name, value in fields.items():
            env.set(name, value)

    ConfigStore(ctx.home.path).update_env(save)
    configured = seen | fields
    print("WhatsApp Cloud settings saved.")
    if not configured.get(_PREFIX + "APP_SECRET"):
        print("Add WHATSAPP_CLOUD_APP_SECRET to verify inbound messages.")
    if not configured.get(_PREFIX + "ALLOWED_USERS"):
        print("No recipients selected. Set WHATSAPP_CLOUD_ALLOWED_USERS to admit senders.")
    port = configured.get(_PREFIX + "WEBHOOK_PORT", "8090")
    route = configured.get(_PREFIX + "WEBHOOK_PATH", "/whatsapp/webhook")
    print(f"Start or restart hermes gateway. Forward your public HTTPS webhook to localhost:{port}{route}.")
    print("In Meta, set the callback URL, enter the verify token and subscribe to messages.")
    if verification in fields:
        print("Copy the new verify token now.")
        print(fields[verification])
    else:
        print("Your existing WHATSAPP_CLOUD_VERIFY_TOKEN is unchanged.")
    return 0


def main(ctx: Context) -> int:
    try:
        return _setup(ctx)
    except (KeyboardInterrupt, EOFError):
        print("\nSetup cancelled.")
    except ValueError as error:
        print(str(error), file=sys.stderr)
    except (OSError, Unreadable, LockTimeout):
        print("Could not save this profile's WhatsApp Cloud settings.", file=sys.stderr)
    return 1
