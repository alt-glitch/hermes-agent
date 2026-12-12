"""`hermes status`: what a turn would use and what is running, read without writing anything.

The Model and Provider lines are the route a turn resolves: `hermes.model.resolve` over the config
and the environment with the home's `.env` applied, read the way `Session.open` reads them, never
a resolver of its own (READ-SURFACE-DIVERGENCE). Nothing here opens a store, takes a lock, makes a
directory or refreshes a credential. The other lines come from `status.facts`.

Every fact is gathered before the first line prints, so a line this build cannot state honestly
raises `NotBuilt` for the whole run. Extended reports use local credential snapshots.
Only an explicit `--deep` probes the network.
"""

import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.core.profiles.ownership import Marker
    from hermes.model import Route, RouteError

# main's `provider_label` where it differs from the provider's picker name (the catalog's `display`).
STATUS_LABELS = {"openai-codex": "ChatGPT or Codex Subscription", "qwen-oauth": "Qwen OAuth (Portal)",
                 "kimi-coding": "Kimi / Kimi Coding Plan", "minimax-oauth": "MiniMax (OAuth)",
                 "meta-ai": "Meta Model API", "gemini": "gemini", "custom": "custom", "auto": "Auto"}
HEADER = ("┌─────────────────────────────────────────────────────────┐",
          "│                 ☤ Hermes Agent Status                  │",
          "└─────────────────────────────────────────────────────────┘")
CYAN, GREEN, RED, YELLOW, BOLD, DIM, RESET = ("\033[36m", "\033[32m", "\033[31m", "\033[33m", "\033[1m", "\033[2m",
                                              "\033[0m")


@dataclass(frozen=True, slots=True)
class TurnView:
    """What a turn started now would resolve: its route, or why resolving fails; and the
    environment it would see (the launch environment with the home's `.env` over it)."""

    config: Config
    route: Route | None
    failure: RouteError | None
    environ: Mapping[str, str]
    owner: Marker | None


def turn_view(home: Home, environ: Mapping[str, str], *, ignore_user_config: bool = False) -> TurnView:
    """The route `Session.open` would resolve for *home*, by the same steps (`hermes.agent.setup.setup`):
    the launch environment with the home's `.env` over it, the effective config (defaults only when
    user config is ignored), `model` and `agent` handed to `hermes.model.resolve`."""
    from hermes.cli.commands.config.effective import environment
    from hermes.core.config.layers import effective
    from hermes.core.config.store import Config, ConfigStore, Unreadable
    from hermes.model import AuthStore, RouteError, RouteRequest, resolve

    seen, owner = environment(home, environ)
    if ignore_user_config:
        config = Config(effective({}, lookup=seen.get), {})
    else:
        try:
            config = ConfigStore(home.path).load(lookup=seen.get)
        except Unreadable:
            raise NotBuilt("hermes status (with an unreadable config.yaml)") from None
    section: Any = config.get("model")
    section = dict(section) if isinstance(section, dict) else {"default": section}
    try:
        request = RouteRequest.from_section(section, dict(config.get("agent") or {}), config=config.data)
        table = None if owner or ignore_user_config else _plugin_table(home, seen)
        route = resolve(request, seen, auth=AuthStore.at(home.path).read(), table=table)
        return TurnView(config, route, None, seen, owner)
    except RouteError as failure:
        return TurnView(config, None, failure, seen, owner)
    except ValueError:  # an unparsable provider or base_url: the turn fails with a traceback today
        raise NotBuilt("hermes status (with a model section the resolver refuses)") from None


def _plugin_table(home: Home, environ: Mapping[str, str]) -> Any:
    """The provider table a session of *home* resolves against: the shipped one with the profile's plugin
    providers (manifests only), as `hermes.agent.setup` builds it; None when the profile has no plugin."""
    from hermes.plugins import has_any

    if not has_any(home):
        return None
    from hermes.plugins import Plugins
    from hermes.plugins.providers import catalog

    return catalog(Plugins.open(home, environ))[0]


def model_line(view: TurnView) -> str:
    if view.route is not None:
        return view.route.model
    section = view.config.get("model")
    name = (section.get("default") or section.get("name") or "") if isinstance(section, dict) else section
    return (name.strip() if isinstance(name, str) else "") or "(not set)"


def provider_label(provider: str) -> str:
    """main's name for a provider id on the Provider line."""
    from hermes.model import providers

    if provider in STATUS_LABELS:
        return STATUS_LABELS[provider]
    row = next((row for row in providers() if row.id == provider), None)
    return (row.display or row.id) if row is not None else provider


def provider_line(view: TurnView, home: Home) -> str:
    """The provider a turn would call; when none resolves, the one asked for (config `model.provider`,
    else `HERMES_INFERENCE_PROVIDER`), else `Auto`. An OpenRouter route over a configured base URL
    is a custom endpoint, as main labels it."""
    if view.route is not None:
        provider = view.route.provider
        section = view.config.get("model")
        base_url = section.get("base_url") if isinstance(section, dict) else None
        if provider == "openrouter" and ((isinstance(base_url, str) and base_url.strip())
                                         or view.environ.get("OPENAI_BASE_URL")):
            provider = "custom"
        if view.route.quirks.transport is not None and view.route.quirks.display:
            return view.route.quirks.display  # a plugin's provider: its label, as `main` showed it
        return provider_label(provider)
    section = view.config.get("model")
    asked = section.get("provider") if isinstance(section, dict) else None
    if not (isinstance(asked, str) and asked.strip()):
        asked = view.environ.get("HERMES_INFERENCE_PROVIDER", "")
    return provider_label(asked.strip().lower() or "auto") + _unloaded_plugin(home, view.environ, asked.strip())


def _unloaded_plugin(home: Home, environ: Mapping[str, str], provider: str) -> str:
    """A note when the provider asked for is a plugin of this profile written for `main`'s plugin API,
    which this build finds but does not load: the user learns why no turn can reach it."""
    from hermes.model import providers
    from hermes.plugins import unloaded

    if not provider or any(row.id == provider for row in providers()):
        return ""
    note = unloaded(home, provider)
    return f" ({note})" if note else ""


def main(ctx: Context) -> int:
    from hermes.cli.commands.status import facts as facts
    from hermes.gateway.ondemand import observe

    view = turn_view(ctx.home, ctx.environ, ignore_user_config=ctx.ignores_user_config)
    paint = _painter(ctx.environ)
    paused = facts.paused(ctx.home)
    out = ["", *(paint(line, CYAN) for line in HEADER)]
    if paused is not None:
        out += ["", paint(paused, YELLOW, BOLD)]
    if view.owner:
        out += ["", paint(f"  {view.owner.keys_note()}", YELLOW)]
    if ctx.args.full or ctx.args.deep:
        from hermes.cli.commands.status.report import report

        out.extend(report(ctx, view, paint))
        sys.stdout.write("\n".join(out) + "\n")
        return 0
    current = view.route.provider if view.route is not None else ""
    rows = [("Model:", model_line(view)), ("Provider:", provider_line(view, ctx.home)),
            ("Providers:", ", ".join(facts.connected_providers(ctx.home, view.config, view.environ, current))
             or "none connected")]
    gateway = observe(ctx.home, ctx.environ)
    rows.append(("Gateway:", f"{paint('✓', GREEN) if gateway.running else paint('✗', RED)} {gateway.description}"))
    if (web := facts.web_row(ctx.home, view.config, view.environ)) is not None:
        rows.append(("Web:", web))
    rows.append(("Platforms:", ", ".join(facts.platforms(view.config, view.environ)) or "none configured"))
    rows.append(("Jobs:", facts.jobs(ctx.home)))
    out += ["", *(f"  {label:<14}{value}" for label, value in rows)]
    out += ["", paint("  Run 'hermes status --full' for every section", DIM), ""]
    sys.stdout.write("\n".join(out) + "\n")
    return 0


def _painter(environ: Mapping[str, str]) -> Any:
    on = environ.get("NO_COLOR") is None and environ.get("TERM") != "dumb" and sys.stdout.isatty()

    def paint(text: str, *codes: str) -> str:
        return "".join(codes) + text + RESET if on else text

    return paint
