"""`/rollback`: the filesystem snapshots the agent took before it changed files in the conversation's
directory: list them, restore one. A chat restores the files only (`main`'s gateway
`_handle_rollback_command`); the conversation stays as it is."""

from typing import TYPE_CHECKING, Protocol

from hermes.agent.checkpoints import CheckpointError, CheckpointsOff, render_list, resolve_ref
from hermes.slash.reply import Call, Host, Reply

if TYPE_CHECKING:
    from hermes.agent import Checkpoint, Rollback


class Rollbacks(Host, Protocol):
    def checkpoints(self) -> tuple[list[Checkpoint], str]:
        """The snapshots of the conversation's directory, newest first, and the directory. Raises
        `CheckpointsOff`."""
        ...

    def roll_back(self, target: str, *, everything: bool) -> Rollback:
        """Restore the directory to snapshot *target* (a list number or a hash), files only. Raises
        `CheckpointsOff`, `CheckpointError` (its message is the user's words), ValueError (busy, read-only)."""
        ...


_FLAGS = ("--all", "--force")
_KEPT = (("skipped_user_edits", "gateway.rollback.kept_user_edits"),
         ("skipped_oversize", "gateway.rollback.kept_oversize"),
         ("failed_deletes", "gateway.rollback.failed_deletes"))


def rollback_chat(call: Call[Rollbacks]) -> Reply:
    """Bare: the list (`main`'s `format_checkpoint_list`). `<N>` or a hash: restore, keeping files changed by
    hand since the agent wrote them unless `--all`/`--force`; what was kept is named, five at most."""
    t = call.host.strings
    tokens = call.args.split()
    everything = any(token.lower() in _FLAGS for token in tokens)
    target = " ".join(token for token in tokens if token.lower() not in _FLAGS)
    try:
        listed, directory = call.host.checkpoints()
    except CheckpointsOff:
        return Reply.say(t("gateway.rollback.not_enabled"))
    if not target:
        return Reply.say(render_list(listed, directory))
    if not listed:
        return Reply.say(t("gateway.rollback.none_found", cwd=directory))
    try:   # the number is checked before anything else, as `main` resolves it before restoring
        resolve_ref(listed, target)
    except (CheckpointError, ValueError):   # ValueError: a digit `int` refuses (`²`)
        return Reply.say(t("gateway.rollback.invalid_number", max=len(listed)))
    try:
        done = call.host.roll_back(target, everything=everything)
    except CheckpointsOff:
        return Reply.say(t("gateway.rollback.not_enabled"))
    except (CheckpointError, ValueError) as error:
        return Reply.say(t("gateway.rollback.restore_failed", error=str(error)))
    restored = done.restored
    lines = [t("gateway.rollback.restored", hash=restored.restored_to, reason=restored.reason)]
    for field, key in _KEPT:
        files: tuple[str, ...] = getattr(restored, field)
        if files:
            more = f" (+{len(files) - 5})" if len(files) > 5 else ""
            lines.append(t(key, files=", ".join(files[:5]) + more))
    return Reply.say("\n".join(lines))
