"""`plugin.call`: a client calling a method an enabled plugin declares (`[[rpc]]`), and the plugin's events
(`plugin.emit`) delivered on the session's stream as `plugin.event`.

Limits (`plans/plugins.md`, "From rpc (round 4)"): calls run on their own pool (`Lane.PLUGIN`); an event
reaches only a session the server already streams (a made-up id grows nothing) and carries at most
`PAYLOAD_LIMIT` bytes of JSON (the replay log is bounded by frame count, not bytes)."""

import json
import logging
import os
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.config.store import Unreadable
from hermes.core.fs import LockTimeout
from hermes.plugins import State, left_out, management
from hermes.rpc import events as ev
from hermes.rpc import methods as m
from hermes.rpc import plugin_types as pt
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Fail
from hermes.rpc.types import SessionId

if TYPE_CHECKING:
    from hermes.plugins.runtime.handle import Emit
    from hermes.rpc.assembly import Services
    from hermes.rpc.live.streams import Streams
    from hermes.rpc.server import Call, Handlers

log = logging.getLogger("hermes.rpc.plugins")
PAYLOAD_LIMIT = 64 * 1024   # bytes of a plugin event's payload, as JSON on the wire


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.PLUGINS_LIST)(plugins_list)
    handlers.add(m.PLUGINS_SEARCH)(plugins_search)
    handlers.add(m.PLUGINS_ENABLE)(plugins_enable)
    handlers.add(m.PLUGINS_SETTINGS)(plugins_settings)
    handlers.add(m.PLUGINS_REMOVE)(plugins_remove)
    handlers.add(m.PLUGINS_INSPECT)(plugins_inspect)
    handlers.add(m.PLUGINS_INSTALL)(plugins_install)
    handlers.add(m.PLUGINS_PAGE)(plugins_page)
    handlers.add(m.PLUGIN_CALL)(plugin_call)


def plugin_call(call: Call[Services], params: m.PluginCall) -> m.PluginResult:
    from hermes.plugins import has_any
    from hermes.plugins.bindings.rpc import NoSuchMethod, PluginRpcError, call_rpc

    home = call.services.home
    if not has_any(home):
        raise Fail("not_found", f"no plugin {params.plugin!r} is installed", path="$.plugin")
    from hermes.plugins.runtime.shared import shared

    plugins = shared(home, dict(os.environ), Path.cwd())
    plugins.emit = emitter(call.services.streams)
    try:
        result = call_rpc(plugins, params.plugin, params.method, params.params, session_id=params.session or "",
                          client=call.connection.client)
    except NoSuchMethod as missing:
        raise Fail("not_found", str(missing), path="$.method") from None
    except PluginRpcError as error:
        raise Fail("invalid_params", str(error), path="$.params") from None
    return m.PluginResult(result=result)


def emitter(streams: Streams) -> Emit:
    """`plugin.emit` for this server: True when the event went out on the session's stream."""

    def emit(session_id: str, plugin: str, event: str, payload: Any) -> bool:
        try:
            size = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())
        except (TypeError, ValueError):
            log.warning("plugin %s: event %s dropped: its payload is not JSON", plugin, event)
            return False
        if size > PAYLOAD_LIMIT:
            log.warning("plugin %s: event %s dropped: %d bytes, over %d", plugin, event, size, PAYLOAD_LIMIT)
            return False
        sent = streams.emit_existing(SessionId(session_id), ev.PluginEvent(plugin=plugin, event=event,
                                                                           payload=payload))
        return sent is not None

    return emit


@contextmanager
def _operation() -> Generator[None]:
    try:
        yield
    except management.Changed as error:
        raise Fail("conflict", str(error)) from None
    except management.PluginOpError as error:
        raise Fail("invalid_params", str(error)) from None
    except LockTimeout:
        raise Fail("busy", "Another process is changing the plugins. Try again.") from None
    except (OSError, Unreadable) as error:
        raise Fail("internal", f"Could not read or write this profile's plugins: {error}") from None


def _info(review: management.Review, environ: Mapping[str, str]) -> pt.PluginInfo:
    manifest = review.manifest
    fields = []
    if manifest:
        # Never resolve an arbitrary environment variable into the wire response, even for a
        # manifest that labels a credential variable as a non-secret string.
        for option in manifest.settings:
            secret = option.type == "secret"
            env = management.secret_setting_env(manifest, option) if secret else option.env
            raw = review.stored.get(option.key)
            value = None if secret else management.setting_value(option, raw)
            fields.append(pt.PluginSetting(
                key=option.key, type=option.type, label=option.label or option.key,
                env=env, description=option.description, choices=() if secret else option.choices,
                value=config_files.public(value, (option.key,)),
                has_value=bool(environ.get(env)) if secret else value is not None))
        for credential in manifest.secrets:
            if not any(field.type == "secret" and field.env == credential.name for field in fields):
                fields.append(pt.PluginSetting(
                    key=credential.name, type="secret", label=credential.name, env=credential.name,
                    description=credential.description, choices=(), value=None,
                    has_value=bool(environ.get(credential.name))))
    return pt.PluginInfo(
        id=review.id, name=manifest.name if manifest else review.id,
        description=manifest.description if manifest else "",
        version=manifest.version if manifest else "", source=review.source, state=review.state.value,
        enabled=review.state is State.ENABLED, compatible=review.compatible, revision=review.revision,
        problems=review.problems, tools=tuple(tool.name for tool in manifest.tools) if manifest else (),
        capabilities=tuple(f"{n} {kind}" for kind, n in manifest.contributions().items()) if manifest else (),
        settings=tuple(fields),
        desktop_page=next((p.label for p in manifest.pages if p.surface == "desktop"), "") if manifest else "")


def plugins_list(call: Call[Services], params: m.Empty) -> pt.PluginList:
    home = call.services.home
    with _operation():
        environ = config_files.environ(home)
        return pt.PluginList(plugins=tuple(_info(row, environ) for row in management.installed(home)))


def plugins_page(call: Call[Services], params: pt.PluginRef) -> pt.DesktopPage:
    with _operation():
        page = management.desktop_page(call.services.home, params.plugin)
    return pt.DesktopPage(plugin=params.plugin, label=page.label, source=page.source, sha256=page.sha256)


def plugins_search(call: Call[Services], params: pt.SearchPlugins) -> pt.PluginMatches:
    if params.page < 1 or not 1 <= params.limit <= 50:
        raise Fail("invalid_params", "Use page 1 or later and a limit from 1 to 50.")
    with _operation():
        rows = management.offers(params.query, params.tier)
    start = (params.page - 1) * params.limit
    matches = tuple(pt.PluginOffer(
        id=row.name, title=row.title or row.name, description=row.description, tier=row.tier,
        category=row.category, version=row.version, maintainer=row.maintainer, tools=row.tools,
        repository=row.repo, subdir=row.subdir, ref=row.sha, image=row.image, docs_url=row.docs_url,
        screenshots=row.screenshots, unavailable=left_out(row.name) or "") for row in rows[start:start + params.limit])
    return pt.PluginMatches(plugins=matches, total=len(rows))


def _changed(services: Services, review: management.Review) -> pt.PluginInfo:
    config_files.changed(services, "plugins")
    return _info(review, config_files.environ(services.home))


def plugins_enable(call: Call[Services], params: pt.EnablePlugin) -> pt.PluginInfo:
    with _operation():
        row = management.enable(call.services.home, params.plugin, params.revision, params.enabled)
        return _changed(call.services, row)


def plugins_settings(call: Call[Services], params: pt.PluginSettings) -> pt.PluginInfo:
    with _operation():
        row = management.configure(call.services.home, params.plugin, params.values)
        return _changed(call.services, row)


def plugins_remove(call: Call[Services], params: pt.RemovePlugin) -> m.Deleted:
    with _operation():
        management.remove(call.services.home, params.plugin, params.revision)
        config_files.changed(call.services, "plugins")
        return m.Deleted(deleted=True)


def plugins_inspect(call: Call[Services], params: pt.InspectPlugin) -> pt.PluginInfo:
    with _operation():
        return _info(management.inspect(params.source, params.ref), {})


def plugins_install(call: Call[Services], params: pt.InstallPlugin) -> pt.PluginInfo:
    with _operation():
        row = management.install(call.services.home, params.source, params.ref, params.revision, params.enabled)
        return _changed(call.services, row)
