"""`/goal` and its verbs, as `main`'s `hermes_cli/goal_command.py` parses them on every surface:
`/goal <text>` (inline `field: value` lines make a completion contract), `-- <text>` for a goal that
starts with a control word, `status`, `show`, `pause`, `resume` (`continue`, `unpause`), `clear`
(`stop`, `done`), `unwait`, `subgoals`, `add <criterion>`, `remove <N|all>`. `wait`, `gate` and
`draft` are not in this build yet.

A verb answers words and maybe a prompt: the goal itself (`/goal <text>` kicks the loop off) or the
next continuation (`/goal resume`). The terminal UI and desktop send that prompt with the words as
its notice (`main`'s `command.dispatch` `_cmd_goal`); a chat says the words in `main`'s gateway
strings and sends the prompt as its next turn.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Protocol

from hermes.slash.dispatch import not_built
from hermes.slash.goals import GoalManager, kick_prompt, parse_contract
from hermes.slash.reply import Call, Effect, Host, Reply, Tone

type Render = Callable[..., str]
"""(catalog key, `main`'s English default, values) -> the words; a chat uses the gateway's strings."""


def english(key: str, default: str, **values: object) -> str:
    return default.format(**values)


class GoalHost(Host, Protocol):
    def goals(self) -> GoalManager | None:
        """The conversation's goal, None without a conversation."""
        ...

    def last_user_message(self) -> str:
        ...


@dataclass(frozen=True, slots=True)
class Result:
    output: str
    prompt: str | None = None
    kickoff: bool = False
    error: bool = False


def _status(mgr: GoalManager, render: Render) -> Result:
    return Result(mgr.status_line())


def _show(mgr: GoalManager, render: Render) -> Result:
    return Result(f"{mgr.status_line()}\n{mgr.contract_text()}")


def _pause(mgr: GoalManager, render: Render) -> Result:
    state = mgr.pause()
    return Result(render("gateway.goal.paused", "⏸ Goal paused: {goal}", goal=state.goal) if state
                  else render("gateway.goal.no_goal_set", "No goal set."))


def _resume(mgr: GoalManager, render: Render) -> Result:
    state = mgr.resume()
    if state is None:
        return Result(render("gateway.goal.no_resume", "No goal to resume."))
    return Result(render("gateway.goal.resumed", "▶ Goal resumed: {goal}", goal=state.goal),
                  prompt=mgr.continuation_prompt())


def _clear(mgr: GoalManager, render: Render) -> Result:
    had = mgr.has_goal()
    mgr.clear()
    return Result(render("gateway.goal_cleared", "✓ Goal cleared.") if had
                  else render("gateway.no_active_goal", "No active goal."))


def _unwait(mgr: GoalManager, render: Render) -> Result:
    return Result("▶ Wait barrier cleared — goal loop resumes." if mgr.stop_waiting() else "No wait barrier set.")


def _subgoals(mgr: GoalManager, render: Render) -> Result:
    if not mgr.has_goal():
        return Result(render("gateway.subgoal.no_goal", "No active goal. Set one with /goal <text>."))
    return Result(f"{mgr.status_line()}\n{mgr.subgoals_text()}")


def _subgoal_add(mgr: GoalManager, arg: str, render: Render) -> Result:
    if not arg:
        return Result("Usage: /goal add <criterion> (use /goal -- <text> for a goal that starts with 'add')",
                      error=True)
    text = mgr.add_subgoal(arg)
    assert mgr.state is not None
    return Result(render("gateway.subgoal.added", "✓ Added subgoal {index}: {text}", index=len(mgr.state.subgoals),
                         text=text))


def _subgoal_remove(mgr: GoalManager, arg: str, render: Render) -> Result:
    if arg.lower() == "all":
        count = mgr.clear_subgoals()
        if not count:
            return Result(render("gateway.subgoal.none_to_clear", "No subgoals to clear."))
        key = "gateway.subgoal.cleared_one" if count == 1 else "gateway.subgoal.cleared_other"
        return Result(render(key, "✓ Cleared {count} subgoal" + ("." if count == 1 else "s."), count=count))
    try:
        index = int(arg)
    except ValueError:
        return Result("Usage: /goal remove <N|all> (N is the 1-based subgoal number from /goal subgoals; "
                      "use /goal -- <text> for a goal that starts with 'remove')", error=True)
    removed = mgr.remove_subgoal(index)
    return Result(render("gateway.subgoal.removed", "✓ Removed subgoal {index}: {text}", index=index, text=removed))


_EXACT: dict[str, Callable[[GoalManager, Render], Result]] = {
    "": _status, "status": _status, "show": _show, "pause": _pause,
    "resume": _resume, "continue": _resume, "unpause": _resume,
    "clear": _clear, "stop": _clear, "done": _clear, "unwait": _unwait, "subgoals": _subgoals,
}
_SUBGOAL = {"add": _subgoal_add, "remove": _subgoal_remove}
# With trailing words a control verb still wins (`/goal resume last goal` resumes); clear/stop/done
# stay out: guessing wrong would end a goal the user meant to keep.
_BARE_CONTROL = frozenset({"resume", "continue", "unpause", "pause", "status", "show", "unwait", "subgoals"})


def _set(mgr: GoalManager, text: str, last_user_message: str, render: Render) -> Result:
    headline, contract = parse_contract(text)
    previous = mgr.state.goal if mgr.has_goal() and mgr.state else ""
    state = mgr.set(headline or text, None if contract.empty() else contract)
    output = render("gateway.goal.set", "⊙ Goal set ({budget}-turn budget): {goal}", budget=state.max_turns,
                    goal=state.goal)
    if previous and previous != state.goal:
        output += f"\n(replaced the previous goal)\n  was: {previous}"
    if state.has_contract():
        output += f"\nCompletion contract:\n{state.contract.block()}"
    against = " against the contract above" if state.has_contract() else ""
    output += (f"\nAfter each turn, a judge model checks if the goal is done{against}. "
               "Hermes keeps working until it is, you pause/clear it, or the budget is "
               "exhausted. Use /goal status, /goal show, /goal pause, /goal resume, /goal clear.")
    return Result(output, kick_prompt(state.goal, last_user_message), kickoff=True)


def dispatch_goal(mgr: GoalManager, arg: str, last_user_message: str, render: Render = english) -> Result | None:
    """One `/goal` command applied to *mgr*; None for a verb this build does not run yet."""
    arg = arg.strip()
    words = arg.split(None, 1)
    verb = words[0].lower() if words else ""
    rest = words[1].strip() if len(words) > 1 else ""
    prefix = "Invalid goal"
    try:
        if verb == "--":
            return _set(mgr, rest, last_user_message, render)
        if handler := _EXACT.get(arg.lower()):
            return handler(mgr, render)
        if verb in _BARE_CONTROL:
            result = _EXACT[verb](mgr, render)
            return replace(result, output=result.output + (
                f"\n(ignored {rest!r}: a control command never sets goal text — use /goal -- <text> "
                "when the goal really starts with a control word.)"))
        if verb in ("wait", "gate", "draft"):
            return None
        if subgoal := _SUBGOAL.get(verb):
            prefix = f"/goal {verb}"
            return subgoal(mgr, rest, render) if mgr.has_goal() else _subgoals(mgr, render)
        return _set(mgr, arg, last_user_message, render)
    except (RuntimeError, ValueError, IndexError) as error:
        output = (render("gateway.goal.invalid", "Invalid goal: {error}", error=str(error))
                  if prefix == "Invalid goal" else f"{prefix}: {error}")
        return Result(output, error=True)


def _verb(arg: str) -> str:
    return (arg.split(None, 1)[0].lower() if arg.strip() else "")


def goal_app(call: Call[GoalHost]) -> Reply:
    """In the terminal UI and the desktop (`main`'s `_cmd_goal`)."""
    mgr = call.host.goals()
    if mgr is None:
        return Reply.say("no active session for /goal", tone=Tone.ERROR)
    result = dispatch_goal(mgr, call.args, call.host.last_user_message())
    if result is None:
        return not_built(f"goal {_verb(call.args)}")
    if result.error:
        return Reply.say(*result.output.splitlines(), tone=Tone.ERROR)
    if not result.prompt:
        return Reply.say(*result.output.splitlines())
    notice = result.output if result.kickoff else result.output + "\nContinuing now — taking the next step."
    return Reply.say(*notice.splitlines(), effect=Effect.SUBMIT, payload=result.prompt)


def goal_chat(call: Call[GoalHost]) -> Reply:
    """In a chat (`main`'s gateway `_handle_goal_command`): the gateway's words, the prompt as the next turn."""
    t = call.host.strings
    mgr = call.host.goals()
    if mgr is None:
        return Reply.say(t("gateway.goal.unavailable"))
    result = dispatch_goal(mgr, call.args, call.host.last_user_message(),
                           lambda key, default, **values: t(key, **values))
    if result is None:
        return not_built(f"goal {_verb(call.args)}")
    return Reply.say(*result.output.splitlines(), effect=Effect.SUBMIT if result.prompt else Effect.NONE,
                     payload=result.prompt or "")
