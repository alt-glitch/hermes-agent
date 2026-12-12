"""Discover plugin platforms from manifests. Review capabilities and the exact install before enabling code."""

from dataclasses import dataclass

from hermes.core.config.store import Unreadable
from hermes.core.home import Home
from hermes.core.text import sanitize_display_text
from hermes.gateway import PlatformSpec, platforms
from hermes.plugins import CatalogEntry, Plugins, catalog_entry, management, platform_specs
from hermes.services.setup.flow import Ctx, Flow, ask
from hermes.services.setup.steps import Text, Typed
from hermes.services.setup.wizard import yes_no


def label(text: str) -> str:
    return " ".join(sanitize_display_text(text).split())


@dataclass(frozen=True, slots=True)
class Offer:
    title: str
    plugin: str
    status: str
    source: CatalogEntry | None = None

    def display(self) -> str:
        return f"📦 {label(self.title)}  ({self.status})"


def _catalog(plugin: CatalogEntry) -> Offer | None:
    # A shipped port supersedes its previous-API catalog archive. Retain its listing and tier,
    # but show the exact local source and version when the user inspects it.
    entry = catalog_entry(plugin.name) if plugin.tier == "included" else plugin
    if not entry or entry.category != "platform" or entry.tier not in ("official", "verified"):
        return None
    return Offer(entry.title or entry.name, entry.name, f"not installed · {entry.tier}", plugin)


def inventory(ctx: Ctx) -> tuple[tuple[PlatformSpec, ...], list[Offer]]:
    host = Plugins.open(Home.at(ctx.home), ctx.environ)
    try:
        specs, clashes = platform_specs(host, frozenset(platforms.BY_NAME))
        for message in clashes:
            ctx.warning(label(message))
        present = {entry.id for entry in host.entries} | set(platforms.BY_NAME) | {spec.name for spec in specs}
        extra = [Offer(entry.manifest.name, entry.id, entry.state.value) for entry in host.entries
                 if not entry.usable and entry.manifest and entry.manifest.platforms]
        for row in management.offers("", "all"):
            if row.name not in present and (offer := _catalog(row)):
                extra.append(offer)
        return specs, sorted(extra, key=lambda row: row.title.casefold())
    finally:
        host.close()


def _consent(ctx: Ctx, plugin: management.Review, verb: str) -> Flow[bool]:
    manifest = plugin.manifest
    if not plugin.compatible or not manifest or not manifest.platforms:
        ctx.warning(f"{plugin.id} cannot provide a platform in this installation.")
        for problem in plugin.problems:
            ctx.warning(label(problem))
        return False
    ctx.info(f"{label(manifest.name)} {label(manifest.version)} · {label(plugin.source)}",
             label(manifest.description),
             "Provides " + ", ".join(f"{n} {k}" for k, n in manifest.contributions().items()))
    names = {credential.name for credential in manifest.secrets}
    names.update(management.secret_setting_env(manifest, setting)
                 for setting in manifest.settings if setting.type == "secret")
    names.update(key for platform in manifest.platforms for key in platform.env)
    if names:
        ctx.info("Requests " + ", ".join(sorted(names)))
    ctx.warning("Plugins run with the same permissions as Hermes. Enable only code you trust.")
    # Typed approval cannot be replayed when Left navigates back through a later menu.
    answer = yield from ask(Text(f"  {verb} {plugin.id}? Type {plugin.id} to confirm: "), "gateway.plugin.confirm")
    return isinstance(answer, Typed) and answer.text.strip() == plugin.id


def _review(ctx: Ctx, offer: Offer, home: Home) -> Flow[bool]:
    entry = offer.source
    if entry:
        source = "catalog:" + entry.name
        if entry.repo:
            ctx.info(label(entry.description), f"{entry.repo} @ {entry.sha}")
            if not (yield from yes_no("Download this plugin for review?", False, "gateway.plugin.review")):
                return False
        review = management.inspect(source, entry.sha)
        if not (yield from _consent(ctx, review, "Install and enable")):
            return False
        management.install(home, source, entry.sha, review.revision, enabled=True)
    else:
        found = next((row for row in management.installed(home) if row.id == offer.plugin), None)
        if not found or not (yield from _consent(ctx, found, "Enable")):
            return False
        management.enable(home, found.id, found.revision, True)
    return True


def enable(ctx: Ctx, offer: Offer) -> Flow[tuple[PlatformSpec, ...]]:
    try:
        if (yield from _review(ctx, offer, Home.at(ctx.home))):
            specs, _ = inventory(ctx)
            return tuple(spec for spec in specs if spec.factory == f"plugin:{offer.plugin}")
    except management.PluginOpError as error:
        ctx.warning(label(str(error)))
    except (OSError, Unreadable):
        ctx.warning("Plugin settings could not be read or saved. Run hermes plugins doctor.")
    return ()
