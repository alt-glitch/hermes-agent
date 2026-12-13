"""`hermes model`'s "Configure auxiliary models...": which provider and model each side task uses.

Side tasks (vision, compression, title generation, ...) use the main model unless one is pinned here. The
menu lists every task with its route now; picking one offers "auto", each provider already set up on this
home with its models, or a direct OpenAI-compatible URL; then the task's reasoning effort when it takes one.
"Delegation" (the model of subagents) sits in the same menu but lives in the top-level `delegation` section,
where "auto" (inherit the parent) is stored as an empty provider. A key typed for a direct URL goes to `.env`
(`AUXILIARY_<TASK>_API_KEY`, `HERMES_DELEGATION_API_KEY`) and the section holds `${NAME}`; moving a task to
another route drops the old route's key pointers with it (`main` #141832).
"""

from collections.abc import Mapping
from dataclasses import dataclass

from hermes.core.config import schema
from hermes.core.secret import Secret
from hermes.services.setup.changes import Change, DropValue, SetKey, SetSecretRef, SetValue
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Ctx, Flow, ask
from hermes.services.setup.model_setup import model_menu
from hermes.services.setup.steps import Choice, Keyed, Masked, Picked, Text, Typed, env_name

# (key, name, what it is for), in `main`'s order
TASKS = (
    ("vision", "Vision", "image/screenshot analysis"),
    ("compression", "Compression", "context summarization"),
    ("approval", "Approval", "smart command approval"),
    ("mcp", "MCP", "MCP tool reasoning"),
    ("title_generation", "Title generation", "session titles"),
    ("review", "Review", "/review reviewer subagent"),
    ("memory_query_rewrite", "Memory query rewrite", "memory retrieval queries"),
    ("tts_audio_tags", "TTS audio tags", "Gemini TTS tag insertion"),
    ("voice_chat", "Voice chat", "spoken voice-mode replies"),
    ("triage_specifier", "Triage specifier", "kanban spec fleshing"),
    ("kanban_decomposer", "Kanban decomposer", "task decomposition"),
    ("profile_describer", "Profile describer", "auto profile descriptions"),
    ("curator", "Curator", "skill-usage review pass"),
    ("group_router", "Group router", "who answers in auto-routed Group Chats"),
)
DELEGATION = ("delegation", "Delegation", "subagent model (delegate_task)")
_EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
_CURRENT = "  ← currently in use"
_CREDENTIALS = ("api_key", "api", "key_env", "api_key_env", "api_mode")  # a route's key pointers


@dataclass(frozen=True, slots=True)
class Route:
    """One task's stored route: `provider` "auto" for the main model (delegation's "" reads as "auto")."""

    provider: str
    model: str
    base_url: str
    effort: str  # a level, "none", or "" for the provider's default

    def shown(self) -> str:
        tail = (f" · {self.model}" if self.model else "") + (f" · {self.effort}" if self.effort else "")
        if self.base_url:
            return f"custom ({_short(self.base_url)})" + tail
        return self.provider + tail


def _short(url: str) -> str:
    return url.replace("https://", "").replace("http://", "").rstrip("/")


def _text(value: object) -> str:
    return "" if value is None or isinstance(value, (dict, list)) else str(value).strip()


def route(tree: Mapping[str, object], task: str) -> Route:
    """*task*'s route in the user's *tree* (the file): absent keys read as the shipped defaults."""
    if task == DELEGATION[0]:
        found = tree.get("delegation")
        section = found if isinstance(found, Mapping) else {}
    else:
        found = tree.get("auxiliary")
        block = found.get(task) if isinstance(found, Mapping) else None
        section = {**schema.defaults()["auxiliary"].get(task, {}), **(block if isinstance(block, Mapping) else {})}
    effort = section.get("reasoning_effort")
    return Route(_text(section.get("provider")) or "auto", _text(section.get("model")), _text(section.get("base_url")),
                 "none" if effort is False else _text(effort).lower())


def takes_effort(task: str) -> bool:
    """MoA slots and `memory_query_rewrite` have no effort by design; `review` runs as a delegation, which
    reads `delegation.reasoning_effort`."""
    block = schema.defaults()["auxiliary"].get(task)
    return task == DELEGATION[0] or not isinstance(block, dict) or "reasoning_effort" in block


def _name(task: str) -> str:
    return next((name for key, name, _what in (*TASKS, DELEGATION) if key == task), task)


def _key_env(task: str) -> str:
    return "HERMES_DELEGATION_API_KEY" if task == DELEGATION[0] else f"AUXILIARY_{task.upper()}_API_KEY"


def menu(ctx: Ctx, files: Files) -> Flow[None]:
    """The task menu, again after each change, until "Back"."""
    tasks = (*TASKS, DELEGATION)
    names = max(len(name) for _key, name, _what in tasks) + 2
    whats = max(len(what) for _key, _name, what in tasks) + 4
    while True:
        tree = files.store.user()
        for line in ("", "  Auxiliary models — side-task routing", "",
                     "  Side tasks (vision, compression, title generation, etc.) default",
                     '  to your main chat model.  "auto" means "use my main model" —',
                     "  Hermes only falls back to a lightweight backend (OpenRouter,",
                     "  Nous Portal) if the main model is unavailable.  Override a",
                     "  task below if you want it pinned to a specific provider/model.", ""):
            ctx.say(line)
        labels = [f"{name.ljust(names)}{f'({what})'.ljust(whats)}{route(tree, key).shown()}"
                  for key, name, what in tasks]
        answer = yield from ask(Choice("Select provider:", (*labels, "Reset all to auto", "Back"), 0), "aux.task")
        if not isinstance(answer, Picked) or answer.index == len(tasks) + 1:
            return
        ctx.say()
        if answer.index == len(tasks):
            count = _reset(files)
            ctx.say(f"Reset {count} auxiliary task(s) to auto." if count
                    else "All auxiliary tasks were already set to auto.")
            ctx.say()
            continue
        yield from _task(ctx, files, tasks[answer.index][0])


def _task(ctx: Ctx, files: Files, task: str) -> Flow[None]:
    """One task: auto, a provider already set up (then one of its models), or a direct URL."""
    from hermes.model import inventory

    now = route(files.store.user(), task)
    name = _name(task)
    environ = {**ctx.environ, **files.store.env().raw}  # a key in `.env` sets a provider up as one exported does
    listed = inventory(files.home, files.store.user(), environ).picker
    here = now.provider.lower() if not now.base_url else ""
    # (provider, label, models): the task's own direct URL first when it has one, then each provider set up
    # here (moa unwraps to its aggregator, so it is not offered), the task's model counted in its provider's
    choices: list[tuple[str, str, tuple[str, ...]]] = []
    if now.base_url:
        choices.append(("custom", "Custom endpoint", (now.model,) if now.model else ()))
    for view in listed:
        if view.configured and view.id != "moa":
            mine = view.id.lower() == here and now.model and now.model not in view.models
            choices.append((view.id, view.label, (now.model, *view.models) if mine else view.models))
    rows = [("auto (inherit main agent)" if task == DELEGATION[0] else "auto (recommended)")
            + ("  ← current" if now.provider == "auto" and not now.base_url else "")]
    rows += [f"{label}{f' — {len(models)} models' if models else ''}"
             + ("  ← current" if here and slug.lower() == here else "") for slug, label, models in choices]
    rows += ["Custom endpoint (direct URL)" + ("  ← current" if now.base_url else ""), "Back"]
    ctx.say()
    ctx.say(f"  Configure {name} — current: {now.shown()}")
    ctx.say()
    answer = yield from ask(Choice("Select provider:", tuple(rows), 0), "aux.provider")
    if not isinstance(answer, Picked) or answer.index == len(rows) - 1:
        return
    ctx.say()
    if answer.index == 0:
        files.apply(*_save(files, task, "auto", "", "", None, ""))
        ctx.say(f"{name}: reset to auto.")
    elif answer.index == len(rows) - 2:
        yield from _direct(ctx, files, task, now)
    else:
        slug, _label, models = choices[answer.index - 1]
        # the task's own endpoint keeps its URL (main saves its model with the URL emptied, leaving a
        # custom route with nowhere to go)
        yield from _provider_model(ctx, files, task, slug, list(models), now, now.base_url if slug == "custom" else "")


def _provider_model(ctx: Ctx, files: Files, task: str, provider: str, models: list[str], now: Route,
                    base_url: str = "") -> Flow[None]:
    name = _name(task)
    if models:
        picked = yield from model_menu(ctx, models, now.model)
        if picked is None:
            ctx.say("No change.")
            return
    else:
        ctx.say(f"No curated model list for {provider}.")
        ctx.say("Enter a model slug manually (blank = use provider default):")
        answer = yield from ask(Text("Model: "), "aux.model")
        if not isinstance(answer, Typed):
            ctx.say()
            return
        picked = answer.text.strip()
    effort = (yield from _effort(ctx, task, now.effort)) if takes_effort(task) else None
    files.apply(*_save(files, task, provider, picked, base_url, None, effort))
    note = f" · reasoning {effort}" if effort else ""
    ctx.say(f"{name}: {provider} · {picked}{note}" if picked else f"{name}: {provider} (provider default model){note}")


def _direct(ctx: Ctx, files: Files, task: str, now: Route) -> Flow[None]:
    """A direct OpenAI-compatible URL, an optional model and key."""
    name = _name(task)
    for line in ("", f"  Custom endpoint for {name}",
                 "  Provide an OpenAI-compatible base URL (e.g. http://localhost:11434/v1)", ""):
        ctx.say(line)
    answer = yield from ask(Text(f"Base URL [{now.base_url}]: " if now.base_url else "Base URL: "), "aux.url")
    if not isinstance(answer, Typed):
        ctx.say()
        return
    url = answer.text.strip() or now.base_url
    if not url:
        ctx.say("No URL provided. No change.")
        return
    answer = yield from ask(Text(f"Model slug (optional) [{now.model}]: " if now.model else "Model slug (optional): "),
                            "aux.model")
    if not isinstance(answer, Typed):
        ctx.say()
        return
    model = answer.text.strip() or now.model
    keyed = yield from ask(Masked("API key (optional, blank = use OPENAI_API_KEY): "), "aux.key")
    if not isinstance(keyed, Keyed):
        ctx.say()
        return
    key = keyed.value.reveal().strip()
    effort = (yield from _effort(ctx, task, now.effort)) if takes_effort(task) else None
    files.apply(*_save(files, task, "custom", model, url, Secret(key) if key else None, effort))
    ctx.say(f"{name}: custom ({_short(url)})" + (f" · {model}" if model else "")
            + (f" · reasoning {effort}" if effort else ""))


def _effort(ctx: Ctx, task: str, present: str) -> Flow[str | None]:
    """A level, "none", "" (the provider's default; for delegation: inherit the parent's), or None to keep."""
    default_label = "Inherit parent" if task == DELEGATION[0] else "Provider default"
    values: tuple[str | None, ...] = (*_EFFORTS, "none", "", None)
    labels = (*(e + (_CURRENT if e == present else "") for e in _EFFORTS), "Disable reasoning",
              default_label + (_CURRENT if present == "" else ""), "Skip (keep current)")
    start = values.index(present) if present in values else values.index("medium")
    answer = yield from ask(Choice("Select reasoning effort:", labels, start), "aux.effort")
    if not isinstance(answer, Picked):
        return None
    ctx.say()
    return values[answer.index]


def _section(task: str) -> tuple[str, ...]:
    return ("delegation",) if task == DELEGATION[0] else ("auxiliary", task)


def _save(files: Files, task: str, provider: str, model: str, base_url: str, key: Secret | None,
          effort: str | None) -> tuple[Change, ...]:
    """The four routing fields (and the effort when given); the old route's key pointers go when the route
    moves. Delegation's "auto" is stored as an empty provider."""
    at = _section(task)
    before = route(files.store.user(), task)
    stored = "" if task == DELEGATION[0] and provider == "auto" else provider
    changes: list[Change] = []
    moved = (before.provider.lower(), before.base_url.rstrip("/")) != (provider.lower(), base_url.rstrip("/"))
    if moved:  # api_key is rewritten below, in place
        changes += [DropValue((*at, field)) for field in _CREDENTIALS if field != "api_key"]
    changes += [SetValue((*at, "provider"), stored), SetValue((*at, "model"), model),
                SetValue((*at, "base_url"), base_url)]
    if key is not None:
        variable = env_name(_key_env(task))
        changes += [SetKey(variable, key), SetSecretRef((*at, "api_key"), variable)]
    else:
        changes.append(SetSecretRef((*at, "api_key"), None))
    if effort is not None and takes_effort(task):
        changes.append(SetValue((*at, "reasoning_effort"), effort))
    return tuple(changes)


def _reset(files: Files) -> int:
    """Every task (and delegation) back to its shipped route; timeouts and other tuning stay. The number of
    tasks that changed."""
    tree = files.store.user()
    defaults = schema.defaults()["auxiliary"]
    changes: list[Change] = []
    count = 0
    for task in (*(key for key, _name, _what in TASKS), DELEGATION[0]):
        at = _section(task)
        found = tree.get(at[0])
        block = found.get(at[1]) if len(at) > 1 and isinstance(found, Mapping) else found
        if not isinstance(block, Mapping):
            continue
        shipped = defaults.get(task, {}) if task != DELEGATION[0] else {}
        auto = "" if task == DELEGATION[0] else "auto"
        mine: list[Change] = []
        if block.get("provider") not in (None, "", auto):
            mine.append(SetValue((*at, "provider"), auto))
        mine += [DropValue((*at, field)) for field in ("key_env", "api_key_env", "api_mode") if block.get(field)]
        for field in ("model", "base_url", "api_key", "reasoning_effort"):
            value, default = block.get(field), _text(shipped.get(field))
            if (value or value is False or default) and value != default:
                mine.append(SetSecretRef((*at, field), None) if field == "api_key"
                            else SetValue((*at, field), default))
        if mine:
            count += 1
            changes += mine
    if changes:
        files.apply(*changes)
    return count
