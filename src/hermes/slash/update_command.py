"""`/update` in a chat: `main`'s gateway `_handle_update_command`.

Refused, in `main`'s order and words, before anything is written: a platform no person writes on, a managed
install (its package manager updates it), an install `hermes update` does not update (with the command that does),
a tree that is no git checkout, a checkout with no launcher to run, and an update of this profile still running.
Otherwise the host records the chat that asked and starts `hermes update --gateway` detached
(`hermes.services.update.chat.start`), and the gateway streams its progress to that chat. The terminal UI's `/update`
is the client's (`main`'s Ink exits and runs `hermes update`).
"""

from collections.abc import Callable
from pathlib import Path
from subprocess import Popen
from typing import Protocol

from hermes.services import install
from hermes.services.update import chat
from hermes.services.update.checkout import Tree
from hermes.slash.reply import Call, Host, Reply


class ChatUpdates(Host, Protocol):
    def updates_allowed(self) -> bool:
        """A chat on this platform may ask for `/update`."""
        ...

    def update_in_flight(self) -> bool:
        """An earlier chat `/update` of this profile has not finished."""
        ...

    @property
    def home_path(self) -> Path: ...

    def start_update(self, launch: Callable[[], Popen[bytes]]) -> None:
        """Record the chat that asked, run *launch* and follow the update there; OSError when it cannot start."""
        ...


def update_chat(call: Call[ChatUpdates]) -> Reply:
    host, t = call.host, call.host.strings
    if not host.updates_allowed():
        return Reply.say(t("gateway.update.platform_not_messaging"))
    if (managed := install.managed_system(host.home, host.environ)) is not None:
        return Reply.say(f"✗ Cannot {t('gateway.update.managed_action')}: this Hermes installation is managed by "
                         f"{managed}.\nUse your package manager to upgrade or reinstall Hermes.")
    facts, _stamp = install.read(install.executing_root(), host.home, host.environ)
    if facts.method not in ("git", "unknown"):
        return Reply.say(t("gateway.update.not_applicable", method=facts.method,
                           command=install.update_command(facts, host.home, host.environ)))
    if not facts.root_is_checkout:
        return Reply.say(t("gateway.update.not_git_repo"))
    root = Path(facts.root)
    if not Tree(root).launcher.is_file():
        return Reply.say(t("gateway.update.hermes_cmd_not_found"))
    if host.update_in_flight():   # before any write: the marker names the chat its progress goes to
        return Reply.say(t("gateway.update.already_running"))
    environ = host.environ
    try:
        host.start_update(lambda: chat.start(root, host.home_path, environ))
    except OSError as error:
        return Reply.say(t("gateway.update.start_failed", error=error))
    return Reply.say(t("gateway.update.starting"))
