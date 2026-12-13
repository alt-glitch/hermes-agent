"""`hermes delegation config` (pick the mode and set it up), `--show`, and `hermes delegation preset ...`.

The editor is built from Hermes' own pieces: the terminal's pickers (`ctx.ui`, as `hermes setup` draws them),
the providers this profile has credentials for and their models and reasoning levels (`plugin.models`), the
profile list (`plugin.profiles()`). Every write goes through `store`. `--show` needs no terminal; editing
refuses to run without one.
"""

import argparse
import sys
from collections.abc import Mapping
from pprint import pformat
from typing import Any

from hermes_plugin import Choice, CliContext, CliUI, Plugin, PluginError

from . import store

NO_TTY = ("`hermes delegation config` needs an interactive terminal to edit routes.\n"
          "Print the current setup with `hermes delegation config --show`, or set keys directly with\n"
          "`hermes config set delegation.backend default|model_map|profile_routes`.")
NO_DEFAULT_ROUTE = "No default — unrouted tasks use the main agent's model"


def arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="delegation_command", metavar="<command>")
    config = sub.add_parser(
        "config", help="Pick the delegation mode and edit its routes",
        description="Pick how delegate_task routes subagents (Default, Model routes, Profile routes) "
                    "and edit the routes. Changes apply to new sessions.")
    config.add_argument("--show", action="store_true", help="Print the current mode and routes, then exit")
    preset = sub.add_parser("preset", help="Manage named model-route presets")
    commands = preset.add_subparsers(dest="preset_command", metavar="<command>")
    save = commands.add_parser("save", help="Save the current model routes as a preset")
    save.add_argument("name", metavar="NAME")
    save.add_argument("--force", action="store_true", help="Overwrite an existing preset")
    commands.add_parser("list", help="List presets and mark the active one")
    for command in ("show", "use", "delete"):
        commands.add_parser(command, help=f"{command.capitalize()} a preset").add_argument("name", metavar="NAME")
    rename = commands.add_parser("rename", help="Rename a preset")
    rename.add_argument("name", metavar="OLD")
    rename.add_argument("new_name", metavar="NEW")


def handle(args: argparse.Namespace, ctx: CliContext) -> int:
    plugin = ctx.plugin
    if args.delegation_command == "preset":
        return preset(args, plugin)
    if args.delegation_command != "config":
        print("usage: hermes delegation config [--show]")
        return 0
    if args.show:
        print(store.describe(plugin, store.section(plugin)))
        return 0
    if ctx.ui is None:
        print(NO_TTY, file=sys.stderr)
        return 1
    try:
        Editor(plugin, ctx.ui).run()
    except PluginError as exc:  # the write was refused (managed install, unreadable config)
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    return 0


def preset(args: argparse.Namespace, plugin: Plugin) -> int:
    command = args.preset_command
    if not command:
        print("usage: hermes delegation preset {save,list,show,use,rename,delete} ...", file=sys.stderr)
        return 1
    try:
        view = store.section(plugin)
        if command == "list":
            names = store.list_presets(plugin, view)
            active = store.active_preset(plugin, view)
            if not names:
                print("No presets saved. Use `hermes delegation preset save NAME` to create one.")
            for name in names:
                print(f"{name}{' (active)' if name == active else ''}")
        elif command == "show":
            shown = plugin.redact_value(store.get_preset(plugin, view, args.name))
            print(f"Preset {args.name}:\n{pformat(shown, sort_dicts=False)}")
        elif command == "save":
            store.save_preset(plugin, args.name, overwrite=args.force)
            print(f"Saved preset {args.name!r}.")
        elif command == "use":
            store.use_preset(plugin, args.name)
            print(f"Using preset {args.name!r}; delegation mode is Model routes (model_map). "
                  "New sessions pick this up.")
        elif command == "rename":
            store.rename_preset(plugin, args.name, args.new_name)
            print(f"Renamed preset {args.name!r} to {args.new_name!r}.")
        elif command == "delete":
            store.delete_preset(plugin, args.name)
            print(f"Deleted preset {args.name!r}.")
    except (PluginError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    return 0


class Editor:
    """The interactive editor: one mode, then its routes or profiles."""

    def __init__(self, plugin: Plugin, ui: CliUI) -> None:
        self.plugin, self.ui = plugin, ui

    def run(self) -> None:
        view = store.section(self.plugin)
        mode = store.current_mode(view)
        choices = [Choice(m, store.MODES[m] + ("  ← current" if m == mode else ""), store.MODE_BLURBS[m])
                   for m in store.MODES]
        picked = self.ui.choose("Delegation mode: how delegate_task picks each subagent's route", choices,
                                selected=mode)
        if picked is None:
            print("No change.")
            return
        {"default": self.use_default, "model_map": self.model_routes, "profile_routes": self.profile_routes}[
            picked]()

    def use_default(self) -> None:
        store.set_mode(self.plugin, "default")
        view = store.section(self.plugin)
        model = store.text(view.get("model")) or "the parent's model"
        where = store.text(view.get("provider")) or store.text(view.get("base_url"))
        print(f"Delegation mode: Default. delegation.model / delegation.provider apply again: subagents use "
              f"{model}{f' on {where}' if where else ''}. New sessions pick this up.")

    # --- model routes -------------------------------------------------------------------------

    def model_routes(self) -> None:
        while True:
            view = store.section(self.plugin)
            options, default = store.routes(view), store.route_default(view)
            choices = [Choice(str(i), store.text(o.get("name")) + ("  ★ default" if store.text(o.get("name")) ==
                                                                   default else ""),
                              f"{store.text(o.get('description'))}  {store.route_summary(o)}")
                       for i, o in enumerate(options)]
            choices += [Choice("add", "+ Add a route"), Choice("done", "Done: use Model routes")]
            picked = self.ui.choose("Model routes: the agent picks one per subagent", choices)
            if picked is None:
                print("Route changes are saved; the delegation mode is unchanged.")
                return
            if picked == "done":
                if self.finish_model_routes(options, default):
                    return
                continue
            if picked == "add":
                route = self.edit_route({}, options)
                if route is not None:
                    store.save_routes(self.plugin, [*options, route], default)
                    print(f"Saved route '{route['name']}'.")
                continue
            self.route_actions(options, default, int(picked))

    def route_actions(self, options: list[dict[str, Any]], default: str, index: int) -> None:
        route = options[index]
        name = store.text(route.get("name"))
        is_default = name == default
        picked = self.ui.choose(f"Route '{name}': {store.text(route.get('description'))}", [
            Choice("edit", "Edit"),
            Choice("default", "Stop using it as the default" if is_default else "Make it the default"),
            Choice("delete", "Delete")])
        if picked == "edit":
            edited = self.edit_route(route, options[:index] + options[index + 1:])
            if edited is not None:
                store.save_routes(self.plugin, [*options[:index], edited, *options[index + 1:]],
                                  edited["name"] if is_default else default)
                print(f"Saved route '{edited['name']}'.")
        elif picked == "default":
            store.save_routes(self.plugin, options, "" if is_default else name)
        elif picked == "delete":
            store.save_routes(self.plugin, options[:index] + options[index + 1:], "" if is_default else default)
            print(f"Deleted route '{name}'.")

    def finish_model_routes(self, options: list[dict[str, Any]], default: str) -> bool:
        if not options:
            print("No routes yet, so Model routes would give the agent nothing to pick. The mode is unchanged.")
            return True
        names = [store.text(o.get("name")) for o in options]
        if default not in names:
            # delegation.model is inactive in this mode: the fallback for unrouted tasks is a visible choice.
            picked = self.ui.choose("Default route for tasks that pick none:",
                                    [*(Choice(n, n) for n in names), Choice("", NO_DEFAULT_ROUTE)])
            if picked is None:
                return False
            default = picked
            store.save_routes(self.plugin, options, default)
        store.set_mode(self.plugin, "model_map")
        shown = ", ".join(n + (" (default)" if n == default else "") for n in names)
        print(f"Delegation mode: Model routes ({shown}{'' if default else '; no default'}). delegation.model / "
              "delegation.provider are inactive in this mode. New sessions pick this up; switch modes in a chat "
              "with /delegation.")
        return True

    def ask_name(self, current: str, others: list[dict[str, Any]]) -> str:
        while True:
            name = self.ui.ask("Route name (what the agent picks, e.g. fast)", default=current) or ""
            if not name:
                return ""
            probe = {"name": name, "description": "-", "base_url": "-", "model": "-"}
            problems = [p for p in store.validate_route(self.plugin, probe, others, runtime=False)
                        if "name" in p or "named" in p]
            if not problems:
                return name
            for problem in problems:
                print(f"  ✗ {problem}")

    def edit_route(self, existing: Mapping[str, Any], others: list[dict[str, Any]]) -> dict[str, Any] | None:
        name = self.ask_name(store.text(existing.get("name")), others)
        description = (self.ui.ask("Description (one line the agent reads)",
                                   default=store.text(existing.get("description"))) or "") if name else ""
        if not name or not description:
            print("Route not saved.")
            return None
        where = self.pick_where(existing)
        if where is None:
            print("Route not saved.")
            return None
        route: dict[str, Any] = {"name": name, "description": description, **where}
        # Keys this editor does not ask about (fallback_providers, ...) survive an edit of the same endpoint.
        same = where.get("provider", "") == store.text(existing.get("provider")) and \
            where.get("base_url", "") == store.text(existing.get("base_url"))
        for key, value in existing.items():
            if key not in route and key not in store.ROUTE_KEYS and (same or key == "fallback_providers"):
                route[key] = value
        self.pick_effort(route, store.text(existing.get("reasoning_effort")))
        current_tier = store.text(existing.get("service_tier"))
        if current_tier and current_tier != "normal":  # this Hermes offers no speed tier on any route
            print(f"  This route offers no speed tier; dropped service_tier '{current_tier}'.")
        if existing.get("daybreak") is True:
            print("  Daybreak is not offered for this route's model; dropped daybreak.")
        if problems := store.validate_route(self.plugin, route, others):
            for problem in problems:
                print(f"  ✗ {problem}")
            print("Route not saved.")
            return None
        return route

    def pick_where(self, existing: Mapping[str, Any]) -> dict[str, str] | None:
        current_provider, current_url = store.text(existing.get("provider")), store.text(existing.get("base_url"))
        current_model = store.text(existing.get("model"))
        rows = self.plugin.models.providers()
        choices = [Choice(row.id, row.label + ("  ← current" if row.id == current_provider else "")) for row in rows]
        choices.append(Choice("__custom__", "Custom endpoint (direct URL)" + ("  ← current" if current_url else "")))
        picked = self.ui.choose("Provider for this route:", choices,
                                selected=current_provider or ("__custom__" if current_url else ""))
        if picked is None:
            return None
        if picked == "__custom__":
            url = self.ui.ask("Base URL (OpenAI-compatible, e.g. http://localhost:8080/v1)", default=current_url)
            model = self.ui.ask("Model", default=current_model) if url else ""
            return {"base_url": url, "model": model} if url and model else None
        model = self.pick_model(picked, current_model if picked == current_provider else "")
        return {"provider": picked, "model": model} if model else None

    def pick_model(self, provider: str, current: str) -> str:
        listed = self.plugin.models.models(provider)
        if not listed:
            return self.ui.ask(f"Model on {provider}", default=current) or ""
        choices = [Choice(m, m + ("  ← current" if m == current else "")) for m in listed]
        choices.append(Choice("__other__", "Enter a model name"))
        picked = self.ui.choose("Select the model for this route:", choices, selected=current)
        if picked == "__other__":
            return self.ui.ask(f"Model on {provider}", default=current) or ""
        return picked or ""

    def pick_effort(self, route: dict[str, Any], current: str) -> None:
        levels = self.plugin.models.efforts(route.get("provider", ""), route.get("model", "")) or store.EFFORTS
        choices = [Choice("", "Inherit parent"), *(Choice(level, level) for level in levels)]
        picked = self.ui.choose("Reasoning effort for this route:", choices, selected=current)
        effort = current if picked is None else picked
        if effort:
            route["reasoning_effort"] = effort

    # --- profile routes -----------------------------------------------------------------------

    def profile_routes(self) -> None:
        view = store.section(self.plugin)
        listed = {store.text(e.get("name")): store.text(e.get("description")) for e in store.listed_profiles(view)}
        profiles = self.plugin.profiles()
        names = [n for n in profiles.names if n != profiles.active]
        if not names:
            print("There are no other profiles to route to yet. Create one with `hermes profile create <name>`, "
                  "give it a model, then run this again.")
            return
        choices = [Choice(n, f"{n}  {listed[n]}".rstrip() if listed.get(n) else n) for n in names]
        chosen = self.ui.checklist("Profile routes: which profiles may the agent run a subagent as?", choices,
                                   selected=[n for n in names if n in listed])
        if chosen is None:
            print("No change.")
            return
        picked = [n for n in names if n in chosen]
        if not picked:
            self.clear_profiles(view, bool(listed))
            return
        items = []
        for name in picked:  # profiles already listed keep their line; only newly checked ones are asked
            description = listed[name] if name in listed else (
                self.ui.ask(f"One line the agent reads about '{name}' (optional)") or "")
            items.append({"name": name, **({"description": description} if description else {})})
        current = store.profile_default(view)
        default = self.ui.choose("Default profile for tasks that pick none:",
                                 [*(Choice(n, n) for n in picked), Choice("", "No default (the parent's model)")],
                                 selected=current if current in picked else picked[0])
        if default is None:
            default = current if current in picked else ""
        store.save_profiles(self.plugin, items, default)
        store.set_mode(self.plugin, "profile_routes")
        shown = ", ".join(n + (" (default)" if n == default else "") for n in picked)
        print(f"Delegation mode: Profile routes ({shown}). New sessions pick this up; switch modes in a chat with "
              "/delegation.")

    def clear_profiles(self, view: Mapping[str, Any], had_profiles: bool) -> None:
        """Every profile unchecked: empty the list after a confirmation; Profile routes with nothing to pick is
        never left active, so that mode goes back to Default."""
        if not had_profiles:
            print("No profiles picked; nothing changed.")
            return
        active = store.current_mode(view) == "profile_routes"
        title = "Clear the profile list? The agent will have no profiles to pick" + (
            "; the mode goes back to Default." if active else ".")
        if not self.ui.confirm(title):
            print("No change.")
            return
        store.save_profiles(self.plugin, [], "")
        if active:
            store.set_mode(self.plugin, "default")
        print("Profile list cleared." + (" Delegation mode: Default; delegation.model / delegation.provider apply "
                                         "again. New sessions pick this up." if active else ""))
