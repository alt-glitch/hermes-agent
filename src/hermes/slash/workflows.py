"""Commands that hand the agent a prepared prompt as an ordinary turn (`/plan`, `/learn`): no engine of
their own and nothing added to the system prompt or the tools, so the prompt cache is untouched.

The prompts are `main`'s, word for word (`prompts.json`). The terminal UI and the desktop send the
prompt with no line of their own (`main`'s `tui_gateway` `command.dispatch`); a chat says what it is
doing first (`main`'s gateway acknowledgement), then sends it. Every surface of `main` sends the
turn's text stripped, so the prompt goes without its final newline.
"""

import json
from functools import cache
from importlib.resources import files

from hermes.core.config.store import Config
from hermes.slash.reply import Call, Effect, Host, Reply
from hermes.tools.knowledge.skills import SkillSettings


@cache
def _texts() -> dict[str, str]:
    return json.loads(files("hermes.slash").joinpath("prompts.json").read_text(encoding="utf-8"))


def plan_prompt(task: str) -> str:
    """Plan mode for *task*; without one, the agent infers the task from the conversation."""
    texts, task = _texts(), task.strip()
    block = f"Task to plan:\n{task}\n" if task else texts["plan_no_task"]
    return "[/plan — plan mode]\n\n" + texts["plan_rules"] + "\n" + block + "\n" + texts["plan_craft"]


def learn_prompt(request: str, desc_limit: int) -> str:
    """Learn a skill from what *request* names (the conversation itself when empty), under the
    skill-authoring standards with descriptions of at most *desc_limit* characters."""
    texts = _texts()
    return (texts["learn_template"]   # the user's words go in last: braces in them stay as typed
            .replace("{hygiene}", texts["learn_hygiene"])
            .replace("{authoring}", texts["learn_authoring"].replace("{desc_limit}", str(desc_limit)))
            .replace("{knowledge}", texts["learn_knowledge"])
            .replace("{request}", request.strip() or texts["learn_default_request"]))


def _learned(call: Call[Host]) -> str:
    limit = SkillSettings.parse(call.host.home, Config(call.host.config), call.host.environ).desc_limit
    return learn_prompt(call.args, limit)


def plan_app(call: Call[Host]) -> Reply:
    return Reply(effect=Effect.SUBMIT, payload=plan_prompt(call.args).strip())


def learn_app(call: Call[Host]) -> Reply:
    return Reply(effect=Effect.SUBMIT, payload=_learned(call).strip())


def plan_chat(call: Call[Host]) -> Reply:
    t, task = call.host.strings, call.args.strip()
    ack = (t("gateway.plan.ack_task", task=task[:80] + ("…" if len(task) > 80 else "")) if task
           else t("gateway.plan.ack_conversation"))
    return Reply.say(ack, effect=Effect.SUBMIT, payload=plan_prompt(task).strip())


def learn_chat(call: Call[Host]) -> Reply:
    t = call.host.strings
    ack = t("gateway.learn.ack_described") if call.args.strip() else t("gateway.learn.ack_conversation")
    return Reply.say(ack, effect=Effect.SUBMIT, payload=_learned(call).strip())
