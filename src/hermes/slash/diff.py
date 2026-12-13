"""`/diff [working|staged|all|session] [--stat] [<path>...]`: the git changes in the conversation's folder
(`hermes.services.working_diff`), or with `session` everything changed there since the oldest snapshot the
agent kept (`main`'s `CheckpointManager.session_diff`). The terminal form is `main`'s CLI
`_handle_diff_command` (the terminal UI's slash worker prints it); a chat's is `main`'s gateway
`_handle_diff_command`: fenced, cut to what a chat message holds, no paths."""

import shlex
from typing import TYPE_CHECKING, Protocol

from hermes.agent.checkpoints import CheckpointError, CheckpointsOff
from hermes.services.working_diff import DiffError, collect
from hermes.slash.reply import Call, Line, Reply, Span, Workdirs, indent

if TYPE_CHECKING:
    from hermes.agent import CheckpointDiff


class Diffs(Workdirs, Protocol):
    def session_diff(self) -> CheckpointDiff | None:
        """The workdir now against its oldest kept snapshot; None when there is none. Raises
        `CheckpointsOff`, `CheckpointError`."""
        ...


_MODES = {**dict.fromkeys(("staged", "--staged", "cached", "--cached"), "staged"),
          **dict.fromkeys(("all", "--all", "head"), "all"), "session": "session"}
_LABELS = {"working": "cli.commands.diff.label_working", "staged": "cli.commands.diff.label_staged",
           "all": "cli.commands.diff.label_all"}
# A conversation with no project folder of its own works in the profile folder (every chat today, a terminal
# conversation before its first message); its diff would show the profile's own files (config.yaml can hold keys).
DIFF_IN_PROFILE = ("Not shown: this conversation works in {cwd}, the Hermes profile folder, whose changes include its "
                   "settings. Run /diff in a conversation that works in a project folder.")
_BODY_LINES = 400        # the terminal's cap, with a pointer to --stat
_SHOWN_UNTRACKED = 20
_CHAT_LINES, _CHAT_CHARS, _CHAT_UNTRACKED = 60, 3000, 15


def _in_profile(call: Call[Diffs]) -> str | None:
    folder = call.host.workdir()
    try:
        inside = folder.resolve().is_relative_to(call.host.home.path.resolve())
    except OSError:
        inside = True
    return DIFF_IN_PROFILE.format(cwd=folder) if inside else None


def diff_app(call: Call[Diffs]) -> Reply:
    t = call.host.strings
    if refused := _in_profile(call):
        return Reply.indented(refused)
    try:
        words = shlex.split(call.args)
    except ValueError:
        words = call.args.split()
    stat_only, mode, paths = False, "working", []
    for word in words:
        low = word.lower()
        if low in ("--stat", "stat"):
            stat_only = True
        elif low in _MODES:
            mode = _MODES[low]
        else:
            paths.append(word)
    if mode == "session":
        return _session_app(call, stat_only)
    try:
        found = collect(call.host.workdir(), call.host.environ, mode, paths)
    except DiffError as error:
        return Reply.indented(str(error) or t("cli.commands.shared.could_not_generate_diff"))
    if found.empty:
        return Reply.indented(t("gateway.diff.no_changes"))
    lines: list[Line] = []
    if found.stat:
        lines += [(), indent(t(_LABELS[mode]) + ":"), *_plain(found.stat)]
    if found.untracked and mode in ("working", "all"):
        lines += [(), indent(t("cli.commands.diff.untracked"))]
        lines += [indent(f"  + {name}") for name in found.untracked[:_SHOWN_UNTRACKED]]
        if len(found.untracked) > _SHOWN_UNTRACKED:
            lines.append(indent("  " + t("cli.commands.diff.and_more", count=len(found.untracked) - _SHOWN_UNTRACKED)))
    if found.diff and not stat_only:
        lines += _body(call, found.diff, t("cli.commands.diff.stat_hint"))
    return Reply(tuple(lines))


def _session_app(call: Call[Diffs], stat_only: bool) -> Reply:
    t = call.host.strings
    try:
        found = call.host.session_diff()
    except CheckpointsOff:
        return Reply.indented(*t("cli.commands.diff.not_enabled").splitlines())
    except CheckpointError as error:
        return Reply.indented(str(error) or t("cli.commands.shared.could_not_generate_diff"))
    if found is None or not (found.stat or found.diff):
        return Reply.indented(t("cli.commands.diff.no_session_changes"))
    lines: list[Line] = [(), *_plain(found.stat)] if found.stat else []
    if found.diff and not stat_only:
        lines += _body(call, found.diff, t("cli.commands.diff.stat_hint_session"))
    return Reply(tuple(lines))


def _plain(text: str) -> list[Line]:
    return [(Span(line),) if line else () for line in text.splitlines()]


def _body(call: Call[Diffs], diff: str, hint: str) -> list[Line]:
    every = diff.splitlines()
    lines: list[Line] = [(), *_plain("\n".join(every[:_BODY_LINES]))]
    if len(every) > _BODY_LINES:
        lines += [(), indent(call.host.strings("cli.commands.diff.more_lines", count=len(every) - _BODY_LINES,
                                               hint=hint))]
    return lines


def diff_chat(call: Call[Diffs]) -> Reply:
    t = call.host.strings
    if refused := _in_profile(call):
        return Reply.say(refused)
    words = [word.lower() for word in call.args.split()]
    stat_only = bool({"--stat", "stat"} & set(words))
    mode = "working"
    for word in words:
        mode = _MODES.get(word, mode)
    try:
        if mode == "session":
            try:
                session = call.host.session_diff()
            except CheckpointsOff:
                return Reply.say(*t("gateway.diff.not_enabled").splitlines())
            stat, diff, untracked = (session.stat, session.diff, ()) if session else ("", "", ())
        else:
            found = collect(call.host.workdir(), call.host.environ, mode)
            stat, diff, untracked = found.stat, found.diff, found.untracked
    except (DiffError, CheckpointError) as error:
        return Reply.say(*t("gateway.diff.failed", error=str(error) or t("gateway.diff.err_default")).splitlines())
    if not (stat or diff or untracked):
        return Reply.say(t("gateway.diff.no_changes"))
    parts: list[str] = []
    if stat:
        parts.append(f"```\n{stat}\n```")
    if untracked:
        shown = "\n".join(f"+ {name}" for name in untracked[:_CHAT_UNTRACKED])
        more = (t("gateway.diff.more_untracked", count=len(untracked) - _CHAT_UNTRACKED)
                if len(untracked) > _CHAT_UNTRACKED else "")
        parts.append(f"{t('gateway.diff.untracked_label')}\n```\n{shown}{more}\n```")
    if diff and not stat_only:
        every = diff.splitlines()
        cut = len(every) > _CHAT_LINES
        body = "\n".join(every[:_CHAT_LINES]) if cut else diff
        if len(body) > _CHAT_CHARS:
            body, cut = body[:_CHAT_CHARS], True
        note = t("gateway.diff.truncated_note", lines=len(every)) if cut else ""
        parts.append(f"```diff\n{body}{note}\n```")
    return Reply.say(*"\n\n".join(parts).split("\n"))
