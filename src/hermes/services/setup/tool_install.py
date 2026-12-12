"""Prepare optional dependencies using the install's own PM and pinned packages."""

from collections.abc import Mapping
from pathlib import Path

from hermes.core.config.layers import get
from hermes.core.text import sanitize_display_text
from hermes.services.setup import tool_providers
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Ctx, Ending, Flow, ask
from hermes.services.setup.steps import SignedIn, SignIn
from hermes.tools import runtime
from pm import Extras, InstallError, Layout, ensure_tool

_EXTRAS = {"faster_whisper": "stt-whisper", "kittentts": "kittentts", "piper": "piper", "ddgs": "ddgs"}
_AUTH = {"xai_grok": "xai-oauth", "openai_codex": "openai-codex"}
KEYS = frozenset({"lightpanda", "chromium", "browserbase", "cua_driver", *_EXTRAS, *_AUTH})


def _driver(home: Path, environ: Mapping[str, str], config: Mapping[str, object], *, install: bool) -> str | None:
    from hermes.tools.desktop.computer_use.diagnostics import Driver, incompatibility

    override = environ.get("HERMES_CUA_DRIVER_CMD", "").strip()
    if install and not override:
        path = str(ensure_tool(Layout.resolve({**environ, "HERMES_HOME": str(home)}), "cua-driver").executable)
    else:
        path = runtime.cua_driver(home, environ)
    if not path:
        return None
    driver = Driver.at(path, environ, str(home), config)
    if reason := incompatibility(driver.manifest()):
        remedy = " Update the binary selected by HERMES_CUA_DRIVER_CMD or unset it." if override else ""
        raise ValueError(reason + remedy)
    return f"cua-driver ready: {path}"


def prepare(key: str, home: Path, environ: Mapping[str, str], config: Mapping[str, object], *,
            install: bool = True) -> str | None:
    """Return a ready message, None when installation is necessary, or an actionable error."""
    if key == "cua_driver":
        return _driver(home, environ, config, install=install)
    if key in {"lightpanda", "chromium", "browserbase"}:
        from hermes.tools.browser.harness import available

        if not available():
            raise ValueError("Missing browser-harness. Re-sync your Hermes installation with `hermes update`.")
    if key == "browserbase":
        return "Browser harness ready."
    if key == "lightpanda":
        if binary := runtime.lightpanda(home, environ):
            return f"Lightpanda ready: {binary}"
        raise ValueError("Install Lightpanda and put its executable on PATH. "
                         "See https://lightpanda.io/docs/run-locally/installation/one-liner")
    layout = Layout.resolve({**environ, "HERMES_HOME": str(home)})
    if key == "chromium":
        pinned = str(get(config, "browser", "executable_path") or "")
        found = runtime.chromium(home, environ, pinned)
        if not found and not install:
            return None
        return f"Chromium ready: {found or ensure_tool(layout, 'chromium').executable}"
    if key not in _EXTRAS:
        raise ValueError("Unknown tool installation request")
    packages = Extras.load(layout)
    extra = _EXTRAS[key]
    if not packages.supported(extra):
        raise ValueError(f"Extra {extra} is not supported on this platform.")
    if not packages.available(extra):
        if not install:
            return None
        packages.ensure(extra)
    return f"{extra} dependencies ready. Restart Hermes to use them."


def offer(ctx: Ctx, files: Files, key: str) -> Flow[None]:
    """An interactive provider selection can be saved even when installation is deferred."""
    from hermes.services.setup.wizard import yes_no

    env = {**ctx.environ, **files.store.env().raw}
    config = files.store.load(lookup=env.get).data
    retry = f"Run `hermes tools post-setup {key}` to retry."
    try:
        result = prepare(key, ctx.home, env, config, install=False)
        if result is None:
            if not (yield from yes_no(f"Install {key.replace('_', '-')} now?", True, "tools.install")):
                ctx.info(retry)
                return
            result = prepare(key, ctx.home, env, config)
        if result:
            ctx.success(sanitize_display_text(result))
    except (OSError, ValueError, InstallError, runtime.Missing) as error:
        ctx.warning(sanitize_display_text(str(error)))
        ctx.info(retry)


def post_setup(ctx: Ctx, key: str, *, interactive: bool) -> Flow[Ending]:
    from hermes.core.endpoint import provider_id
    from hermes.tools import xai_access
    from hermes.tools.specs.media import media_route

    if key not in KEYS:
        ctx.error(f"Unknown post-setup key: {key!r}. Valid keys: {', '.join(sorted(KEYS))}")
        return Ending(code=2)
    ctx.info(f"Running post-setup hook: {key}")
    files = Files(ctx.home)
    env = {**ctx.environ, **files.store.env().raw}
    if key in _AUTH:
        login = _AUTH[key]
        ready = (xai_access.present(env, ctx.home) if key == "xai_grok"
                 else media_route(ctx.home, env, "openai-codex") is not None)
        if ready:
            ctx.success("Credentials already configured.")
        elif not interactive:
            ctx.info(f"No terminal to sign in from. Run: hermes auth add {login}")
        elif key == "xai_grok":
            yield from tool_providers.choose(ctx, files, "x_search")
        else:
            action = SignIn(provider_id(login), "OpenAI Codex", f"hermes auth add {login}", activate_if_unset=False)
            if not isinstance((yield from ask(action, "tools.login")), SignedIn):
                ctx.warning(f"Sign-in did not complete. Retry with `{action.command}`.")
                return Ending(code=1)
    else:
        try:
            result = prepare(key, ctx.home, env, files.store.load(lookup=env.get).data)
        except (OSError, ValueError, InstallError, runtime.Missing) as error:
            ctx.error(f"Post-setup failed: {sanitize_display_text(str(error))}")
            return Ending(code=1)
        if result:
            ctx.success(sanitize_display_text(result))
    ctx.success(f"Post-setup '{key}' complete")
    return Ending()
