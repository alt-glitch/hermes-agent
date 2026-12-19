"""`/worktree [status|list|prune [--dry-run]]` on the terminal UI and the desktop, in `main`'s words
(hermes_cli/cli_commands_mixin.py `_handle_worktree_command`, which its terminal UI runs in a slash worker): the
conversation's folder decides the repository; a conversation working in one of the repository's `.worktrees/`
trees has it as its active worktree (`main`'s `_active_worktree`, set by `hermes -w`). `prune` is
`hermes worktree prune`'s attended reclaim (`hermes.services.worktrees.prune`, the same functions `main`'s
/worktree prune calls), never touching the active tree. `/worktree new` (create a tree and move the conversation
into it) is not built.
"""

from pathlib import Path
from typing import Protocol

from hermes.core.config.views import WorktreesSection
from hermes.services import worktrees
from hermes.services.worktrees import Checkout, Git, GitError
from hermes.slash.dispatch import not_built
from hermes.slash.reply import Call, Host, Reply


class Worktrees(Host, Protocol):
    def workdir(self) -> Path:
        """The conversation's folder: which repository `/worktree` reads."""
        ...


def worktree_app(call: Call[Worktrees]) -> Reply:
    t, host = call.host.strings, call.host
    word, _, rest = call.args.strip().partition(" ")
    sub = word.lower()
    folder = host.workdir()
    repo = _repository(host, folder)
    if sub in ("", "status", "show"):
        active = _active(repo, folder) if repo is not None else None
        lines = ([t("cli.commands.worktree.active", path=active.path),
                  t("cli.commands.worktree.branch", branch=active.branch)] if active is not None
                 else [t("cli.commands.worktree.none_active")])
        lines += ([t("cli.commands.worktree.hint_new"), t("cli.commands.worktree.hint_prune")] if repo is not None
                  else [t("cli.commands.worktree.not_in_repo_note")])
        return Reply.indented(*lines)
    if sub not in ("new", "list", "prune"):
        return Reply.indented(t("cli.commands.worktree.unknown_subcommand", subcommand=sub),
                              t("cli.commands.worktree.usage"))
    if repo is None:
        return Reply.indented(t("cli.commands.worktree.new_requires_repo") if sub == "new"
                              else t("cli.commands.worktree.not_in_repo"))
    if sub == "new":
        return not_built("worktree new")
    if sub == "list":
        try:
            listed = repo.text("worktree", "list").strip()
        except (GitError, OSError):
            listed = ""
        return Reply.indented(*(listed.splitlines() or [t("cli.commands.worktree.list_failed")]))
    return _prune(call, repo, _active(repo, folder), rest.lower())


def _repository(host: Worktrees, folder: Path) -> Git | None:
    try:
        return Git.repository(host.environ, str(folder))
    except (GitError, OSError):
        return None


def _active(repo: Git, folder: Path) -> Checkout | None:
    """The `.worktrees/` tree the conversation works in, if any."""
    try:
        linked = repo.checkouts()[1:]
    except (GitError, OSError):
        return None
    trees = repo.path / ".worktrees"
    return next((tree for tree in linked if tree.path.parent == trees
                 and (folder == tree.path or tree.path in folder.parents)), None)


def _prune(call: Call[Worktrees], repo: Git, active: Checkout | None, rest: str) -> Reply:
    t, host = call.host.strings, call.host
    dry_run = "--dry-run" in rest or "-n" in rest.split()
    settings = WorktreesSection.of(host.config)
    try:
        result = worktrees.prune(repo, host.home, settings, None, dry_run=dry_run, trees_only=False,
                                 branches_only=False, keep=active.path if active is not None else None)
    except (GitError, OSError, ValueError) as error:
        return Reply.indented(str(error))
    if result.actions:
        key = "cli.commands.worktree.actions_planned" if dry_run else "cli.commands.worktree.actions_done"
        lines = [*result.actions, t(key, count=len(result.actions))]
    else:
        lines = [t("cli.commands.worktree.nothing_to_reclaim")]
    kept = [tree for tree in result.preserved if "kanban" not in tree.reason and "in use" not in tree.reason]
    if kept:
        lines += [t("cli.commands.worktree.preserved", count=len(kept)),
                  *(f"  {tree.name}: {tree.reason}" for tree in kept)]
    return Reply.indented(*lines)
