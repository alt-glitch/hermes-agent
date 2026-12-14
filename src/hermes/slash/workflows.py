"""Commands that hand the agent a prepared prompt as an ordinary turn (`/plan`, `/learn`): no engine of
their own and nothing added to the system prompt or the tools, so the prompt cache is untouched.

The prompts are `main`'s, word for word (`prompts.json`). The terminal UI and the desktop send the
prompt with no line of their own (`main`'s `tui_gateway` `command.dispatch`); a chat says what it is
doing first (`main`'s gateway acknowledgement), then sends it. Every surface of `main` sends the
turn's text stripped, so the prompt goes without its final newline.
"""

import json
import os
from functools import cache
from importlib.resources import files
from pathlib import Path

from hermes.core.config.store import Config
from hermes.slash.reply import Call, Effect, Host, Reply, Workdirs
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


# A project file that resolves to one of these is never read into a prompt (as the agent's context files).
_ENV_FILES = frozenset({".env", ".env.local", ".env.development", ".env.production", ".env.test", ".env.staging",
                        ".envrc"})


def init_text(folder: Path, notes: str, user_home: Path | None) -> str:
    """`main`'s `/init` prompt (`hermes_cli/init_command.py`) for *folder*: generate an AGENTS.md, or update the
    one there (its text follows, merged with care), with the user's *notes* last. An AGENTS.md linked outside the
    project (the git root, or *folder* when that root is the user's home or above) or to an env file is not read,
    as the agent's context files are not: the prompt then asks for a new one."""
    folder = Path(os.path.abspath(folder))   # as typed (links kept), as main prints it
    existing = _agents_md(folder.resolve(), user_home)
    texts = _texts()
    template = texts["init_update" if existing is not None else "init_generate"]
    text = template.replace("{cwd}/AGENTS.md", f"{str(folder).rstrip('/')}/AGENTS.md").replace("{cwd}", str(folder))
    if existing is not None:   # what the user wrote goes in last: braces in it stay as written
        text = text.replace("{existing}", existing)
    return text + (texts["init_notes"].replace("{notes}", notes.strip()) if notes.strip() else "")


def _agents_md(folder: Path, user_home: Path | None) -> str | None:
    path = folder / "AGENTS.md"
    if not path.is_file():
        return None
    root = next((p for p in (folder, *folder.parents) if (p / ".git").exists()), folder)
    try:
        if user_home is None or user_home.resolve().is_relative_to(root):
            root = folder
        target = path.resolve()
    except (OSError, RuntimeError):
        return None
    if not target.is_relative_to(root) or target.name.casefold() in _ENV_FILES:
        return None
    try:
        with target.open(encoding="utf-8-sig", errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


# A conversation with no project folder of its own works in the profile folder (a chat on a sandboxed backend, whose
# folder the gateway leaves to the engine; `terminal.cwd` set to it): /init would scan it and write AGENTS.md there.
INIT_IN_PROFILE = ("Not started: this conversation works in {cwd}, the Hermes profile folder, and /init would write "
                   "AGENTS.md there. Run /init in a conversation that works in a project folder.")


def _init(call: Call[Workdirs]) -> str | None:
    folder, home = call.host.workdir(), call.host.environ.get("HOME")
    try:
        if folder.resolve().is_relative_to(call.host.home.path.resolve()):   # the profile folder or inside it
            return None
    except OSError:
        return None
    return init_text(folder, call.args, Path(home) if home else None)


def init_app(call: Call[Workdirs]) -> Reply:
    """Sent as the next turn with no line (`main`'s terminal UI `_cmd_init`)."""
    prompt = _init(call)
    if prompt is None:
        return Reply.indented(INIT_IN_PROFILE.format(cwd=call.host.workdir()))
    return Reply(effect=Effect.SUBMIT, payload=prompt)


def init_chat(call: Call[Workdirs]) -> Reply:
    """Acknowledged first, in words that say whether the file is new (`main`'s gateway `_hm_cmd_init`)."""
    prompt = _init(call)
    if prompt is None:
        return Reply.say(INIT_IN_PROFILE.format(cwd=call.host.workdir()))
    ack = "gateway.init.ack_update" if "UPDATE the existing AGENTS.md" in prompt else "gateway.init.ack_generate"
    return Reply.say(call.host.strings(ack), effect=Effect.SUBMIT, payload=prompt)
