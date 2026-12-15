"""Discover, preview and install skills against the owner of this backend connection."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from hermes.core.fs import LockTimeout
from hermes.rpc import methods as m
from hermes.rpc import skill_types as st
from hermes.rpc.handlers import config_files
from hermes.rpc.handlers.capabilities import _lookup, skill_catalog
from hermes.rpc.server import Call, Fail, Handlers
from hermes.tools.knowledge.skills import hub_index, hub_sources
from hermes.tools.net import UrlPolicy

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services
    from hermes.tools.knowledge.skills.hub_sources import Offer, Package


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.SKILLS_SEARCH)(search)
    handlers.add(m.SKILLS_CATALOG)(catalog)
    handlers.add(m.SKILLS_PREVIEW)(preview)
    handlers.add(m.SKILLS_INSTALL)(install)
    handlers.add(m.SKILLS_UPDATES)(updates)
    handlers.add(m.SKILLS_UPDATE)(update)
    handlers.add(m.SKILLS_UNINSTALL)(uninstall)


@contextmanager
def _errors() -> Generator[None]:
    from hermes.tools.knowledge.skills import hub

    try:
        yield
    except hub.Conflict as error:
        raise Fail("conflict", str(error)) from None
    except LockTimeout:
        raise Fail("busy", "Another program is managing skills. Try again.") from None
    except ValueError as error:
        raise Fail("invalid_params", str(error), path="$") from None
    except OSError as error:
        raise Fail("internal", f"Could not access the skill package: {error}") from None


def _offers(home: Home, rows: tuple[Offer, ...]) -> tuple[st.SkillOffer, ...]:
    from hermes.tools.knowledge.skills import hub

    installed = {hub_index.same_skill(str(row.get("identifier", "")), str(row.get("source", "")))
                 for row in hub.installed(home.path / "skills").values()}
    return tuple(st.SkillOffer(identifier=o.identifier, name=o.name, category=o.category, description=o.description,
                               installed=hub_index.same_skill(o.identifier, o.source) in installed,
                               upstream=o.upstream, source=o.source) for o in rows)


def catalog(call: Call[Services], params: m.Empty) -> st.SkillOffers:
    home = call.services.home
    with _errors():
        optional = hub_sources.optional_skills_dir(config_files.environ(home))
        return st.SkillOffers(skills=_offers(home, tuple(hub_sources.catalog(optional))))


def search(call: Call[Services], params: st.SearchSkills) -> st.SkillMatches:
    if not 1 <= params.limit <= 100 or params.page < 1:
        raise Fail("invalid_params", "Use a positive page and a limit of 1 to 100 skills.", path="$")
    home = call.services.home
    with _errors():
        env = config_files.environ(home)
        policy = UrlPolicy.from_settings(config_files.store(home).load(lookup=env.get), env)
        result = hub_index.search(home.path / "skills", env, params.query, source=params.source, policy=policy,
                                  each=hub_index.SEARCH if params.query.strip() else hub_index.BROWSE_API)
        end = params.page * params.limit
        matches = _offers(home, result.rows[end - params.limit:end])
        return st.SkillMatches(skills=matches, stale=result.stale, more=len(result.rows) > end)


def _fetch(home: Home, identifier: str) -> Package:
    env = config_files.environ(home)
    policy = UrlPolicy.from_settings(config_files.store(home).load(lookup=env.get), env)
    identifier = hub_index.target(home.path / "skills", env, identifier, policy=policy)
    return hub_sources.fetch(hub_sources.optional_skills_dir(env), identifier, env, policy=policy)


def preview(call: Call[Services], params: st.PreviewSkill) -> st.SkillPreview:
    from hermes.tools.knowledge.skills import hub

    with _errors():
        package = _fetch(call.services.home, params.identifier)
        reviewed = hub.review(package)
        return st.SkillPreview(identifier=package.offer.identifier, name=package.name,
                               files=tuple(sorted(package.files)),
                               content=package.files["SKILL.md"].decode("utf-8-sig"),
                               revision=package.revision, verdict=reviewed.verdict, findings=reviewed.findings,
                               upstream=package.offer.upstream, trust=reviewed.trust)


def install(call: Call[Services], params: st.InstallSkill) -> m.Ok:
    from hermes.tools.knowledge.skills import hub
    from hermes.tools.scheduling.blueprints import suggestions

    home = call.services.home
    with _errors():
        package = _fetch(home, params.identifier)
        settings, _ = skill_catalog(home)
        target = hub.install(home, settings, package, params.revision, category=params.category, force=params.force)
        suggestions.installed(home, target)
    config_files.changed(call.services, "skills")
    return m.Ok()


def uninstall(call: Call[Services], params: st.UninstallSkill) -> m.Ok:
    from hermes.tools.knowledge.skills import hub

    home = call.services.home
    with _errors():
        settings, current = skill_catalog(home)
        entry = _lookup(current, params.name)
        hub.uninstall(home, settings, entry.skill_dir.name, params.revision)
    config_files.changed(call.services, "skills")
    return m.Ok()


def updates(call: Call[Services], params: m.Empty) -> st.SkillUpdates:
    from hermes.tools.knowledge.skills import hub

    home = call.services.home
    with _errors():
        env = config_files.environ(home)
        policy = UrlPolicy.from_settings(config_files.store(home).load(lookup=env.get), env)
        rows = []
        for result in hub.updates(home.path / "skills", env, policy):
            review = result.review
            rows.append(st.SkillUpdate(name=result.name, identifier=result.identifier,
                                       status=result.status, modified=result.modified,
                                       revision=result.revision, verdict=review.verdict if review else "",
                                       trust=review.trust if review else "",
                                       findings=review.findings if review else (), error=result.error))
        return st.SkillUpdates(skills=tuple(rows))


def update(call: Call[Services], params: st.UpdateSkill) -> st.SkillUpdated:
    from hermes.tools.knowledge.skills import hub

    home = call.services.home
    with _errors():
        env = config_files.environ(home)
        settings, _ = skill_catalog(home)
        policy = UrlPolicy.from_settings(config_files.store(home).load(lookup=env.get), env)
        change = next(hub.updates(settings.local, env, policy, name=params.name), None)
        if change is None or not params.revision or change.revision != params.revision:
            raise hub.Conflict("Skill files changed. Check for updates again.")
        backup = hub.update(home, settings, change, overwrite=params.overwrite)
    config_files.changed(call.services, "skills")
    return st.SkillUpdated(backup=str(backup))
