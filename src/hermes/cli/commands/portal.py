"""`hermes portal`: the human-readable entry point for Nous Portal (`main`'s `hermes_cli/portal_cli.py`).

Bare and `login`: the one-shot Portal setup `hermes setup --portal` runs (sign in, pick a Nous model, offer the
Tool Gateway), here even without a terminal, as `main` runs it. `open`: the subscription page in the default
browser. `info` (and its old name `status`): the login as stored (no refresh) and each Tool Gateway category's
routing; `tools`: the gateway's partners and which of them serve this profile. The routing reads the account's
entitlement (`hermes.model.nous_account`) and the profile's tool settings (`hermes.services.tool_gateway`).
"""

import time
import webbrowser
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.agent.census import recorder
from hermes.cli.commands.auth.pool import FREE_TIER
from hermes.cli.commands.config import effective
from hermes.cli.paint import DIM, GREEN, MAGENTA, YELLOW, Paint, painter
from hermes.core import units
from hermes.core.config.views import ModelSection
from hermes.model import AuthStore, nous_account
from hermes.model.credentials.login import nous
from hermes.model.credentials.singletons import is_guest
from hermes.services import tool_gateway
from hermes.services.setup import commands
from hermes.services.setup.wizard import Request

if TYPE_CHECKING:
    from hermes.cli.context import Context

SUBSCRIPTION_URL = "https://portal.nousresearch.com/manage-subscription"


def login(ctx: Context[object]) -> int:
    metrics = recorder(ctx.home, ctx.environ)
    try:
        wizard = commands.start(ctx.home.path, ctx.environ, Request.PORTAL, interactive=True, cli=True,
                                metrics=metrics)
        return commands.terminal.run(wizard, commands.terminal_sign_in(ctx.home.path, ctx.environ)).code
    except (KeyboardInterrupt, EOFError):
        print()
        print("Portal setup cancelled.")
        return 1
    finally:
        metrics.close()


def open_page(ctx: Context[object]) -> int:
    del ctx
    print(f"Opening {SUBSCRIPTION_URL}")
    try:
        opened = webbrowser.open(SUBSCRIPTION_URL)
    except webbrowser.Error:
        opened = False
    if opened:
        return 0
    print()
    print("Could not launch a browser. Visit the URL above manually.")
    return 1


DOCS_URL = "https://hermes-agent.nousresearch.com/docs/user-guide/features/tool-gateway"
# The partners the Tool Gateway routes to: (category, label, partner).
CATALOG = (("web", "Web search & extract", "Nous-managed"), ("image_gen", "Image generation", "FAL"),
           ("tts", "Text-to-speech", "OpenAI TTS"), ("browser", "Browser automation", "Browser Use"),
           ("modal", "Cloud terminal", "Modal"))


def _state(feature: tool_gateway.Feature, via_nous: str, paint: Paint) -> str:
    """The routing column of `info` and `tools` (`main`'s `_feature_state`)."""
    if feature.managed_by_nous:
        return paint(via_nous, GREEN)
    if feature.active:
        return feature.current_provider or "active"
    return paint("not configured", DIM)


def _heading(title: str, paint: Paint) -> None:
    print()
    print(paint(f"  {title}", MAGENTA))
    print(paint("  " + "─" * len(title), MAGENTA))


@dataclass(frozen=True, slots=True)
class _Login:
    logged_in: bool = False
    free_tier: bool = False
    portal: str = ""
    inference: str = ""


def _local_login(store: AuthStore, environ: Mapping[str, str]) -> _Login:
    """The login as stored, never refreshed (`main`'s `get_nous_auth_status_local`): a usable inference token, or a
    refresh token not quarantined for good. A guest without the free tier is no login; with no login stored, the
    Nous pool's row is read (`_snapshot_nous_pool_status`): logged in when it is a Portal OAuth row."""
    state = store.read().provider_state("nous")
    if not state or (is_guest(state) and state.get("welcome_claim") is not True):
        row = nous_account.pool_login(store, environ)
        if row is None or row.raw.get("auth_method") == "anonymous":
            return _Login()
        oauth = nous_account.portal_oauth(row)
        inference = row.raw.get("inference_base_url") or row.base_url
        return _Login(oauth, False, str(row.raw.get("portal_base_url") or nous.PORTAL) if oauth else "",
                      str(inference or ""))
    now = units.epoch_seconds(time.time())
    access = str(state.get("access_token") or "")
    last = state.get("last_auth_error")
    quarantined = (isinstance(last, Mapping) and bool(last.get("relogin_required"))
                   and not (state.get("access_token") or state.get("refresh_token")))
    usable = bool(access) and nous.invoke_problem(access, state, now) is None
    return _Login(usable or (bool(state.get("refresh_token")) and not quarantined), is_guest(state),
                  str(state.get("portal_base_url") or nous.PORTAL), str(state.get("inference_base_url") or ""))


def _features(ctx: Context[object], config: Mapping[str, object], environ: Mapping[str, str]) -> tool_gateway.Features:
    """The routing as `main` judges it: the account once for the rows, and once more, as stored after any renewal
    the first read did, for whether the gateway is ready (`main` asks its account reader again there)."""
    account = nous_account.account(ctx.home.path, environ)
    ready = False
    if account.logged_in and account.tool_gateway_entitled:   # `main` asks again only for an entitled account
        state = AuthStore.at(ctx.home.path).read().provider_state("nous") or {}
        ready = tool_gateway.gateway_ready(nous_account.account(ctx.home.path, environ), environ,
                                           nous_account.held_token(state))
    probes = tool_gateway.probe(ctx.home.path, environ, config)
    return tool_gateway.features(config, environ, account, probes, gateway_ready=ready)


def info(ctx: Context[object]) -> int:
    """`main`'s `_cmd_status`: the Portal login as stored, the inference provider, each category's routing."""
    paint = painter(ctx.environ)
    environ = effective.secrets(ctx)
    config = effective.config(ctx, "hermes portal info", environ).data
    login = _local_login(AuthStore.at(ctx.home.path), environ)
    logged_in = login.logged_in
    _heading("Nous Portal", paint)
    if login.free_tier:
        print(f"  Auth:    {paint(FREE_TIER[0], GREEN)}")
        print(f"           {FREE_TIER[1]}")
        if login.inference:
            print(f"  API:     {login.inference}")
    elif logged_in:
        print(f"  Auth:    {paint('✓ logged in', GREEN)}")
        print(f"  Portal:  {login.portal}")
        if login.inference:
            print(f"  API:     {login.inference}")
    else:
        print(f"  Auth:    {paint('not logged in', YELLOW)}")
        print(f"  Sign up: {SUBSCRIPTION_URL}")
        print("  Login:   hermes portal")
    provider = ModelSection.of(config).provider.strip().lower()
    if provider == "nous":
        print(f"  Model:   {paint('✓ using Nous as inference provider', GREEN)}")
    elif provider:
        print(f"  Model:   currently {provider} (switch with `hermes model`)")
    _heading("Tool Gateway", paint)
    features = _features(ctx, config, environ)
    rows = [(f.label, _state(f, "via Nous Portal", paint)) for f in features.rows()]
    width = max((len(label) for label, _ in rows), default=0)
    for label, routed in rows:
        print(f"  {label:<{width}}   {routed}")
    if not logged_in:
        print()
        print(paint(f"  Docs: {DOCS_URL}", DIM))
    return 0


def tools(ctx: Context[object]) -> int:
    """`main`'s `_cmd_tools`: the gateway's partners and how each category is routed here."""
    paint = painter(ctx.environ)
    environ = effective.secrets(ctx)
    config = effective.config(ctx, "hermes portal tools", environ).data
    features = _features(ctx, config, environ)
    _heading("Tool Gateway catalog", paint)
    if not features.nous_auth_present:
        print(paint("  Not logged into Nous Portal — sign in with `hermes portal`.", YELLOW))
        print()
    width = max(len(label) for _, label, _ in CATALOG)
    for key, label, partner in CATALOG:
        if key == "image_gen":
            partner = tool_gateway.image_partner(config) or partner
        feature = features.features.get(key)
        routed = paint("unknown", DIM) if feature is None else _state(feature, "✓ via Nous Portal", paint)
        print(f"  {label:<{width}}  partner: {partner:<14} {routed}")
    print()
    print(paint(f"  Manage your subscription: {SUBSCRIPTION_URL}", DIM))
    print(paint(f"  Docs: {DOCS_URL}", DIM))
    return 0
