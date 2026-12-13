"""Schedule a named template or review a profile's suggested automations."""
import difflib
import json
import shlex
from collections.abc import Mapping
from dataclasses import asdict

from hermes_plugin import Blueprint

from hermes.core.json import JsonMapping, JsonObject
from hermes.slash.reply import Call, Effect, Host, Reply, Tone
from hermes.tools.scheduling.blueprints import catalog, suggestions


def _matches(items: Mapping[str, Blueprint], query: str) -> list[Blueprint]:
    query = query.casefold()
    if query in items:
        return [items[query]]
    starts = [b for b in items.values() if any(token.casefold().startswith(query)
                                               for token in (b.key, b.key.rpartition(":")[2], *b.title.split()))]
    if starts:
        return starts
    contains = [b for b in items.values() if query in f"{b.key} {b.title} {b.description}".casefold()]
    return contains or [items[key] for key in difflib.get_close_matches(query, items)]


def _schedule(host: Host, spec: JsonMapping, suggestion: str | None = None) -> str:
    from hermes.core.config.store import Config
    from hermes.core.config.views import ModelSection
    from hermes.tools.registry.types import ConversationState, ToolContext
    from hermes.tools.scheduling.tool.manage import ModelEdit, OperatorOptions, cronjob_manage

    platform = host.setting("platform") or host.surface.value
    context = ToolContext(home=host.home, config=Config(host.config), environ=host.environ, cwd=host.cwd,
                          session_id=host.session_id or "", platform=platform, state=ConversationState(),
                          async_delivery=bool(host.session_id))
    # The user's explicit acceptance authorizes this suggestion's saved model.
    # No endpoint, environment or arbitrary tool parameters come from a skill.
    pin = None
    if spec.get("model"):
        provider = spec.get("provider") or context.config.view(ModelSection).provider
        pin = (str(provider or ""), str(spec["model"]))
    allowed = ("name", "prompt", "schedule", "deliver", "skills", "enabled_toolsets", "no_agent", "script")
    fields: JsonObject = {key: spec[key] for key in allowed if spec.get(key) is not None}
    # A command on the welcome screen has no stored chat yet. Existing
    # conversations resolve inside the tool so Bot Chat keeps its own target.
    if (not host.session_id and platform in ("desktop", "web")
            and fields.get("deliver") in (None, "origin") and not fields.get("no_agent")):
        fields["deliver"] = "inbox"
    options = OperatorOptions(ModelEdit(pin), suggestion=suggestion or "")
    result = json.loads(cronjob_manage({"action": "create", **fields}, context, editor=options))
    if not result.get("success"):
        raise ValueError(result.get("error") or "The job could not be scheduled.")
    message = f"Scheduled '{result['name']}' ({result['schedule']}), delivering to {result['deliver']}."
    if result.get("gateway_running") is False:
        message += " Start the Hermes gateway to run this job."
    return message


def _setup(template: Blueprint) -> Reply:
    fields = []
    for slot in template.slots:
        options = f" ({', '.join(slot.options)})" if slot.options else ""
        default = f" Default: {slot.default}." if slot.default else ""
        fields.append(f"- {slot.name}: {slot.label}{options}{default} {slot.help}".rstrip())
    seed = "\n".join([
        f"Set up the '{template.title}' automation for me. {template.description}",
        "Ask for the following choices in plain language and confirm before scheduling.",
        *fields,
        f"Use cronjob(action='create', name={template.title!r}, skills={list(template.skills)!r}).",
        f"Fill schedule {template.schedule_template!r} using the requested time and day. "
        "For recurrence use everyday=*, weekdays=1-5, weekends=0,6.",
        f"Fill this job prompt with my answers: {template.prompt_template}",
        f"Use the delivery target I chose, defaulting to {template.deliver_default!r}.",
    ])
    return Reply.say(f"Setting up '{template.title}'.", effect=Effect.SUBMIT, payload=seed)


def blueprint(call: Call[Host]) -> Reply:
    from hermes.plugins import automation_blueprints

    try:
        items = catalog.available(automation_blueprints(call.host.home, call.host.environ))
        args = shlex.split(call.args)
        if not args:
            return Reply.say("Automation Blueprints", *(f"{b.key} — {b.title}" for b in items.values()),
                             "Use /blueprint <name> for setup, or /blueprint morning-brief time=08:00.")
        found = _matches(items, args[0])
        if not found:
            return Reply.say(f"No automation blueprint matches {args[0]!r}. Run /blueprint to see the catalog.")
        if len(found) > 1:
            return Reply.say(f"{args[0]!r} matches several blueprints:", *(f"{b.key} — {b.title}" for b in found))
        values = {}
        for part in args[1:]:
            name, sep, value = part.partition("=")
            if not sep or not name.strip():
                raise ValueError(f"Expected field=value, received {part!r}.")
            values[name.strip()] = value.strip()
        if not values:
            return _setup(found[0])
        return Reply.say(_schedule(call.host, asdict(catalog.fill(found[0], values))))
    except (ValueError, OSError) as error:
        return Reply.say(f"Cannot set up this automation: {error}", tone=Tone.ERROR)


def review(call: Call[Host]) -> Reply:
    verb, _, arg = call.args.strip().partition(" ")
    home = call.host.home
    try:
        match verb.lower():
            case "":
                entries = suggestions.pending(home)
                if not entries:
                    return Reply.say("No pending suggestions. Run /suggestions catalog to add starter automations.")
                return Reply.say("Suggested automations", *(
                    f"{index}. {row.get('title')} — {row.get('description')}" for index, row in enumerate(entries, 1)
                ), "Run /suggestions accept N or /suggestions dismiss N.")
            case "accept" | "add" | "schedule":
                saved = suggestions.resolve(home, arg.strip(), lambda key, job: _schedule(call.host, job, key))
                return Reply.say(saved)
            case "dismiss" | "no" | "reject":
                return Reply.say(suggestions.resolve(home, arg.strip(), None))
            case "catalog":
                added = suggestions.seed(home)
                if not added:
                    return Reply.say("No new catalog automations to add. Run /suggestions to review.")
                return Reply.say(f"Added {len(added)} suggestions: {', '.join(added)}.", "Run /suggestions to review.")
            case "clear":
                return Reply.say(f"Cleared {suggestions.clear(home)} resolved suggestion records.")
            case _:
                return Reply.say("Usage: /suggestions [accept N | dismiss N | catalog | clear]")
    except (ValueError, OSError) as error:
        return Reply.say(str(error), tone=Tone.ERROR)
