"""`hermes model` as steps: choose a provider, give it a key, choose one of its models and a reasoning effort.

    Current model / Active provider -> provider menu (groups open a member menu) -> the provider's
    flow (key: keep / replace / clear, or enter one; base URL; model menu) -> config.yaml, .env,
    auth.json -> reasoning-effort menu

The screens and the files are `main`'s for the same answers. A provider whose setup signs in through a
browser or a cloud account asks for that sign-in (`SignIn`) when the model layer has it; until then its
row says the sign-in is not in this build yet, names the command that does it, and the provider menu opens
again: never a dead end, never a half-written route.
"""

import functools
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib import resources
from types import MappingProxyType
from typing import Any

from hermes.core.endpoint import provider_id
from hermes.core.ids import model_id
from hermes.core.secret import Secret
from hermes.services.setup import current
from hermes.services.setup.changes import SetEnv, SetKey, SetRoute, SetValue
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Ctx, Flow, ask
from hermes.services.setup.steps import (
    Choice,
    Keyed,
    Masked,
    Note,
    Picked,
    SignedIn,
    SignIn,
    SignInFailed,
    Text,
    Typed,
    env_name,
)

_CUSTOM_LABEL, _SKIP_LABEL, _CURRENT = "Enter custom model name", "Skip (keep current)", "  ← currently in use"
_TRAILING = (
    ("custom", "Custom endpoint (enter URL manually)"),
    ("reasoning", "Reasoning effort for the current model..."),
    ("aux-config", "Configure auxiliary models..."),
    ("cancel", "Leave unchanged"),
)
# Where each provider that signs in (or needs a cloud account) is set up outside `hermes model`.
_ELSEWHERE = {
    "nous": "hermes auth add nous",
    "openai-codex": "hermes auth add openai-codex",
    "anthropic": "hermes auth add anthropic",
    "xai-oauth": "hermes auth add xai-oauth",
    "qwen-oauth": "hermes auth add qwen-oauth",
    "minimax-oauth": "hermes auth add minimax-oauth",
}


@functools.cache
def picker() -> Mapping[str, Any]:
    """`main`'s provider menu and each provider's key facts (`picker.json`, dumped from `main`)."""
    return json.loads(resources.files("hermes.services.setup").joinpath("picker.json").read_text(encoding="utf-8"))


@dataclass(frozen=True, slots=True)
class Row:
    key: str  # a provider slug, `group:<id>`, or a trailing action
    label: str
    members: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Facts:
    """One provider's row of `picker.json`, parsed."""

    slug: str
    label: str
    name: str
    flow: str  # "api_key" (a key, then the base URL), "fixed_url" (a key, no URL question), or "" (its own flow)
    keys: tuple[str, ...]
    base_url: str
    base_url_env: str
    api_mode: str | None
    menu: tuple[str, ...] | None
    menu_note: str
    hint: tuple[str, ...]
    efforts: Mapping[str, tuple[str, ...]] = MappingProxyType({})
    """(plugin providers) the levels the effort step offers per model; a model not listed gets the ladder."""


def facts(slug: str) -> Facts:
    raw = picker()["providers"].get(slug, {})
    return Facts(
        slug=slug,
        label=str(raw.get("label") or slug),
        name=str(raw.get("name") or raw.get("label") or slug),
        flow=str(raw.get("flow") or ""),
        keys=tuple(raw.get("keys") or ()),
        base_url=str(raw.get("base_url") or ""),
        base_url_env=str(raw.get("base_url_env") or ""),
        api_mode=raw.get("api_mode") or None,
        menu=tuple(raw["menu"]) if "menu" in raw else None,
        menu_note=str(raw.get("menu_note") or ""),
        hint=tuple(raw.get("hint") or ()),
    )


def rows(active: str, plugins: tuple[Facts, ...] = ()) -> tuple[list[Row], int]:
    """The provider menu: `main`'s rows, the profile's plugin providers, the trailing actions."""
    data, out, default = picker(), [], 0
    for row in data["rows"]:
        if row["kind"] == "group":
            label = f"{row['label']} ▸ ({row['description']})" if row.get("description") else f"{row['label']} ▸"
            key, members = f"group:{row['group_id']}", tuple(row["members"])
            here = active in members
        else:
            key, members = row["slug"], ()
            label = data["providers"].get(key, {}).get("desc") or key
            here = key == active
        if here and active:
            label, default = f"{label}  ← currently active", len(out)
        out.append(Row(key, label, members))
    for known in plugins:
        label = f"{known.label} (plugin)"
        if known.slug == active:
            label, default = f"{label}  ← currently active", len(out)
        out.append(Row(known.slug, label))
    out.extend(Row(key, label) for key, label in _TRAILING)
    return out, default


def plugin_providers(files: Files, environ: Mapping[str, str]) -> tuple[Facts, ...]:
    """The enabled plugins' model providers (manifests only, nothing imported) that no built-in row has.
    `flow`: "plugin_key" when the provider takes a key, "plugin_signin" when it signs in, "plugin" when it
    needs neither here (a transport with its own login)."""
    from hermes.core.home import Home
    from hermes.plugins import Plugins, has_any

    home = Home.at(files.home)
    if not has_any(home):
        return ()
    known = picker()["providers"]
    out = []
    for _entry, declared in Plugins.open(home, environ).each_enabled(lambda m: m.providers):
        if declared.id in known or provider_id(declared.id) != declared.id:
            continue  # a built-in's id or alias: the host refuses it too (`plugins.providers.catalog`)
        flow = "plugin_key" if declared.key_variables else "plugin_signin" if declared.sign_in else "plugin"
        menu = tuple(dict.fromkeys(m for m in (declared.default_model, *declared.models) if m))
        out.append(Facts(slug=declared.id, label=declared.label, name=declared.label, flow=flow,
                         keys=declared.key_variables, base_url=declared.base_url,
                         base_url_env="", api_mode=None, menu=menu, menu_note="", hint=(),
                         efforts=MappingProxyType(dict(declared.efforts))))
    return tuple(out)


_KEYED_OWN_FLOW = frozenset({"azure-foundry", "kimi-coding", "stepfun"})  # a key provider with a flow of its own


def active_provider(now: current.Current, files: Files) -> str:
    """The provider a turn would use now: the configured one, else the first with a key (OpenRouter's
    first), else the login `auth.json` marks active, else Bedrock when AWS credentials are in the
    environment; "" when none (`main`'s auto detection)."""
    if now.provider and now.provider != "auto":
        return now.provider
    if now.value("OPENAI_BASE_URL"):
        return "custom"
    if now.value("OPENROUTER_API_KEY"):
        return "openrouter"
    for slug, raw in picker()["providers"].items():
        keyed = raw.get("flow") in ("api_key", "fixed_url") or slug in _KEYED_OWN_FLOW
        if keyed and any(now.value(k) for k in raw.get("keys") or ()):
            return slug
    from hermes.model import AuthStore

    marked = AuthStore.at(files.home).read().active_provider
    if marked:
        return str(marked)
    from hermes.services.setup.cloud import aws_source

    # AWS credentials are host state, not a choice: last, below every key and sign-in (main NS-829)
    return "bedrock" if aws_source(now) else ""


def choose(ctx: Ctx, files: Files) -> Flow[bool]:
    """The whole `hermes model` flow; True when a model was saved."""
    while True:
        outcome = yield from _once(ctx, files)
        if outcome is not None:
            return outcome


def _once(ctx: Ctx, files: Files) -> Flow[bool | None]:
    """One pass from the header to a result; None means "open the provider menu again"."""
    now = current.read(files.store, ctx.environ)
    active = active_provider(now, files)
    plugged = {known.slug: known for known in plugin_providers(files, ctx.environ)}
    if not active:
        ctx.say("No provider is set up yet — pick one below. (Nous Portal works without an API key.)")
    ctx.say()
    ctx.say(f"  Current model:    {now.model or '(not set)'}")
    shown = plugged[active].label if active in plugged else facts(active).label if active else "none"
    ctx.say(f"  Active provider:  {shown}")
    ctx.say()
    chosen = yield from _provider(ctx, active, tuple(plugged.values()))
    if chosen in plugged:
        return (yield from _plugin_flow(ctx, files, plugged[chosen], now))
    if chosen is None:
        ctx.say("No change.")
        return False
    if chosen == "reasoning":
        yield from effort(ctx, files)
        return False
    if chosen == "aux-config":
        from hermes.services.setup import auxiliary

        yield from auxiliary.menu(ctx, files)
        files.finish()
        return False
    flow = _own_flow(chosen)
    if flow is None:
        if facts(chosen).flow not in ("api_key", "fixed_url"):
            return (yield from _elsewhere(ctx, files, chosen))
        flow = _api_key_flow
    picked = yield from flow(ctx, files, facts(chosen), now)
    # main offers the effort after a flow that recorded a pick or changed the model; Azure's records none
    same = chosen == "azure-foundry" and current.read(files.store, ctx.environ).model == now.model
    if picked and not same:
        yield from effort(ctx, files)
    files.finish()
    if chosen != "custom":  # a custom endpoint is the one route that uses OPENAI_BASE_URL (main #5161)
        stale = _stale_openai_base_url(files)
        if stale:
            shown = stale[:40] + "..." if len(stale) > 40 else stale
            ctx.say(f"Cleared stale OPENAI_BASE_URL from .env (was: {shown})")
    return picked


ProviderFlow = Callable[[Ctx, Files, Facts, current.Current], Flow[bool]]


def _own_flow(slug: str) -> ProviderFlow | None:
    """The providers whose setup is not the generic key flow; True from a flow when a model was saved."""
    from hermes.services.setup import cloud, custom, moa

    flows: dict[str, ProviderFlow] = {
        "custom": lambda ctx, files, _known, now: custom.flow(ctx, files, now),
        "kimi-coding": _kimi,
        "stepfun": _stepfun,
        "bedrock": cloud.bedrock,
        "vertex": cloud.vertex,
        "azure-foundry": cloud.azure_foundry,
        "moa": moa.pick,
    }
    return flows.get(slug)


def _provider(ctx: Ctx, active: str, plugins: tuple[Facts, ...] = ()) -> Flow[str | None]:
    listed, default = rows(active, plugins)
    answer = yield from ask(Choice("Select provider:", tuple(r.label for r in listed), default), "model.provider")
    assert isinstance(answer, Picked)
    row = listed[answer.index]
    if row.key == "cancel":
        return None
    ctx.say()
    if not row.members:
        return row.key
    group = row.label.split(" ▸", 1)[0]
    members = tuple(facts(m).label for m in row.members)
    start = row.members.index(active) if active in row.members else 0
    member = yield from ask(Choice(f"Select {group} provider:", members, start), "model.member")
    assert isinstance(member, Picked)
    ctx.say()
    return row.members[member.index]


def _elsewhere(ctx: Ctx, files: Files, slug: str) -> Flow[bool | None]:
    """A provider whose setup is a sign-in or a cloud account: the model layer's sign-in when it is in
    this build, else say so with the command that does it, and open the provider menu again."""
    known = facts(slug)
    command = _ELSEWHERE.get(slug, "")
    if command and _sign_in_built(slug):
        answer = yield from ask(SignIn(provider_id(slug), known.label, command), f"model.signin.{slug}")
        if isinstance(answer, SignedIn):
            return (yield from after_sign_in(ctx, files, known))
        if isinstance(answer, SignInFailed):
            for line in answer.lines:
                ctx.say(line)
        ctx.say()
        return None
    ctx.say(f"Setting up {known.label} is not in this build of Hermes yet.")
    if command:
        ctx.say(f"Sign in with `{command}`, then choose its model with `hermes model`.")
    yield from ask(Note(), f"model.elsewhere.{slug}")
    ctx.say()
    return None


def _plugin_flow(ctx: Ctx, files: Files, known: Facts, now: current.Current) -> Flow[bool | None]:
    """A plugin's provider: its key (when it takes one) or its sign-in, then one of the models it
    declares. A sign-in is `hermes auth add <id>`'s (the plugin runs it); until it is stored here,
    say so and open the provider menu again."""
    if known.flow == "plugin_signin" and not signed_in(files, known.slug):
        ctx.say(f"{known.label} signs in through its plugin.")
        ctx.say(f"Sign in with `hermes auth add {known.slug}`, then choose its model with `hermes model`.")
        yield from ask(Note(), f"model.elsewhere.{known.slug}")
        ctx.say()
        return None
    if known.flow == "plugin_key":
        existing = next((v for k in known.keys if (v := now.value(k))), "")
        if (yield from _key(ctx, files, known, existing)):
            return False
        if not _key_accepted(ctx, files, known):
            return False
    picked = yield from model_menu(ctx, list(known.menu or ()), now.model)
    if not picked:
        ctx.say("No change.")
        return False
    files.apply(SetRoute(provider_id(known.slug), model_id(picked), known.base_url or None))
    ctx.say(f"Default model set to: {picked} (via {known.name})")
    yield from effort(ctx, files, known.efforts.get(picked))
    files.finish()
    return True


def _key_accepted(ctx: Ctx, files: Files, known: Facts) -> bool:
    """The plugin's check of the key now set (`[[provider]] check_key`; `main` refused a free-tier Gemini key here
    and saved nothing as the default provider). A provider without a check accepts every key."""
    from hermes.core.home import Home
    from hermes.plugins import signin

    key = next((v for k in known.keys if (v := current.read(files.store, ctx.environ).value(k))), "")
    found = signin.provider(Home.at(files.home), ctx.environ, known.slug)
    checked = signin.check_key(found, key) if key and found is not None else None
    for line in checked.lines if checked is not None else ():
        ctx.say(line)
    return checked is None or checked.ok


def signed_in(files: Files, slug: str) -> bool:
    from hermes.model import AuthStore

    snapshot = AuthStore.at(files.home).read()
    return bool(snapshot.rows(slug) or snapshot.provider_state(slug))


def _sign_in_built(slug: str) -> bool:
    """Whether the model layer has a sign-in for *slug* (plans/model.md "Sign in", settled)."""
    from hermes.model import sign_in_providers

    return slug in sign_in_providers()


def after_sign_in(ctx: Ctx, files: Files, known: Facts) -> Flow[bool]:
    """After a sign-in: one of the provider's models, its route, the effort."""
    from hermes.model import models

    now = current.read(files.store, ctx.environ)
    picked = yield from model_menu(ctx, list(models(known.slug)), now.model)
    if not picked:
        ctx.say("No change.")
        return False
    files.apply(SetRoute(provider_id(known.slug), model_id(picked), known.base_url or None, known.api_mode or ""))
    ctx.say(f"Default model set to: {picked} (via {known.name})")
    yield from effort(ctx, files)
    files.finish()
    return True


def _api_key_flow(ctx: Ctx, files: Files, known: Facts, now: current.Current) -> Flow[bool]:
    existing = next((v for k in known.keys if (v := now.value(k))), "")
    if not existing:
        for line in known.hint:
            ctx.say(line)
    stop = yield from _key(ctx, files, known, existing)
    if stop:
        return False
    base = known.base_url
    if known.slug == "zai":
        base = yield from _zai_endpoint(ctx, files, known, now)
    elif known.flow == "api_key":
        base = yield from _base_url(ctx, files, known, now)
    if known.menu is not None:  # main's offline answer for this provider (models.dev snapshot, curated list)
        ids = list(known.menu)
        if known.menu_note:
            ctx.say(known.menu_note)
    else:
        from hermes.model import models

        ids = list(models(known.slug))
    picked = yield from model_menu(ctx, ids, now.model)
    if not picked:
        ctx.say("No change.")
        return False
    files.apply(SetRoute(provider_id(known.slug), model_id(picked), base, known.api_mode or ""))
    ctx.say(f"Default model set to: {picked} (via {known.name})")
    return True


_KIMI_CODING = "https://api.kimi.com/coding"


def _kimi(ctx: Ctx, files: Files, known: Facts, now: current.Current) -> Flow[bool]:
    """Kimi / Moonshot: the key decides the endpoint (`sk-kimi-` keys are the Coding Plan's), no URL is
    asked, and a manual base URL override is cleared so the runtime detects it (`main`'s Kimi flow)."""
    existing = next((v for k in known.keys if (v := now.value(k))), "")
    if (yield from _key(ctx, files, known, existing)):
        return False
    after = current.read(files.store, ctx.environ)
    key = next((v for k in known.keys if (v := after.value(k))), "")
    coding = key.startswith("sk-kimi-")
    base = _KIMI_CODING if coding else known.base_url
    ctx.say(f"  Detected Kimi Coding Plan key → {base}" if coding else f"  Using Moonshot endpoint → {base}")
    if known.base_url_env and after.env.get(known.base_url_env):
        files.apply(SetEnv(env_name(known.base_url_env), ""))
    ctx.say()
    from hermes.model import models

    ids = list(models("kimi-coding")) if coding else list(picker()["menus"]["moonshot"])
    picked = yield from model_menu(ctx, ids, now.model)
    if not picked:
        ctx.say("No change.")
        return False
    files.apply(SetRoute(provider_id(known.slug), model_id(picked), base))
    ctx.say(f"Default model set to: {picked} (via {'Kimi Coding' if coding else 'Moonshot'})")
    return True


_STEPFUN = {"international": ("International", "https://api.stepfun.ai/step_plan/v1"),
            "china": ("China", "https://api.stepfun.com/step_plan/v1")}


def _stepfun(ctx: Ctx, files: Files, known: Facts, now: current.Current) -> Flow[bool]:
    """StepFun Step Plan: the key, then the region (its endpoint), then a model (`main`'s StepFun flow)."""
    existing = next((v for k in known.keys if (v := now.value(k))), "")
    if (yield from _key(ctx, files, known, existing)):
        return False
    present = now.value(known.base_url_env) or (now.base_url if now.provider == known.slug else "")
    active = "china" if "api.stepfun.com" in (present or known.base_url).lower() else "international"
    order = [active, *(r for r in _STEPFUN if r != active)]
    labels = [f"{_STEPFUN[r][0]} ({_STEPFUN[r][1]})" + ("  ← currently active" if r == active else "") for r in order]
    answer = yield from ask(Choice("Select provider:", (*labels, "Cancel"), 0), "model.stepfun.region")
    if not isinstance(answer, Picked) or answer.index == len(order):
        ctx.say("No change.")
        return False
    ctx.say()
    base = _STEPFUN[order[answer.index]][1]
    files.apply(SetEnv(env_name(known.base_url_env), base))
    from hermes.model import models

    ids = list(models(known.slug))
    if ids:
        ctx.say(f"  Found {len(ids)} model(s) from {known.name} API")
    picked = yield from model_menu(ctx, ids, now.model)
    if not picked:
        ctx.say("No change.")
        return False
    files.apply(SetRoute(provider_id(known.slug), model_id(picked), base))
    ctx.say(f"Default model set to: {picked} (via {known.name})")
    return True


def _key(ctx: Ctx, files: Files, known: Facts, existing: str) -> Flow[bool]:
    """`main`'s key step: first entry, or [K]eep / [R]eplace / [C]lear. Returns True to stop."""
    variable = known.keys[0] if known.keys else ""
    if not existing:
        ctx.say(f"No {known.name} API key configured.")
        if not variable:
            return True
        entered = yield from _secret(f"{variable} (or Enter to cancel): ", "model.key")
        if not entered:
            ctx.say("Cancelled.")
            return True
        files.apply(SetKey(env_name(variable), entered))
        ctx.say("API key saved.")
        ctx.say()
        return False
    ctx.say(f"  {known.name} API key: {existing[:8]}... ✓")
    choice = yield from _text("  [K]eep / [R]eplace / [C]lear (default K): ", "model.key.keep")
    choice = (choice or "k").strip().lower()
    if choice.startswith("r"):
        entered = yield from _secret(f"{variable} (or Enter to cancel): ", "model.key")
        if not entered:
            ctx.say("  No change.")
            ctx.say()
            return False
        files.apply(SetKey(env_name(variable), entered))
        ctx.say("  API key updated.")
        ctx.say()
        return False
    if choice.startswith("c"):
        files.apply(SetEnv(env_name(variable), ""))
        ctx.say(f"  API key cleared.  Re-run `hermes setup` to configure {known.name} again.")
        return True
    ctx.say()
    return False


def _base_url(ctx: Ctx, files: Files, known: Facts, now: current.Current) -> Flow[str]:
    variable = known.base_url_env
    present = now.value(variable) if variable else ""
    if not present and now.provider == known.slug:
        present = now.base_url
    effective = present or known.base_url
    override = (yield from _text(f"Base URL [{effective}]: ", "model.base_url")).strip()
    if override and variable:
        if not override.startswith(("http://", "https://")):
            ctx.say("  Invalid URL — must start with http:// or https://. Keeping current value.")
        else:
            files.apply(SetEnv(env_name(variable), override))
            return override
    return effective


# Z.AI's official endpoints, Coding Plan first: each bills differently, so the person matches the endpoint to
# their key's plan instead of typing a URL (`main` f3372d3407; the list is its ZAI_ENDPOINTS, #42536 the order).
_ZAI = (("Global (Coding Plan)", "https://api.z.ai/api/coding/paas/v4"),
        ("China (Coding Plan)", "https://open.bigmodel.cn/api/coding/paas/v4"),
        ("Global", "https://api.z.ai/api/paas/v4"),
        ("China", "https://open.bigmodel.cn/api/paas/v4"))


def _zai_endpoint(ctx: Ctx, files: Files, known: Facts, now: current.Current) -> Flow[str]:
    """Z.AI / GLM: one of the official endpoints or a proxy URL instead of a free-text base URL; a
    change is kept in `.env` under the provider's base-URL variable."""
    present = now.value(known.base_url_env) or (now.base_url if now.provider == known.slug else "")
    effective = present or known.base_url
    here = effective.strip().rstrip("/")
    default = next((i for i, (_label, url) in enumerate(_ZAI) if url == here), len(_ZAI) if here else 0)
    labels = (*(f"{label} ({url})" for label, url in _ZAI), "Custom proxy URL")
    answer = yield from ask(Choice("Select Z.AI / GLM endpoint:", labels, default), "model.zai.endpoint")
    if not isinstance(answer, Picked):
        return effective
    ctx.say()
    if answer.index < len(_ZAI):
        chosen = _ZAI[answer.index][1]
    else:
        typed = (yield from _text(f"Custom base URL [{effective}]: ", "model.zai.url")).strip()
        if typed and not typed.startswith(("http://", "https://")):
            ctx.say("  Invalid URL — must start with http:// or https://. Keeping current value.")
        chosen = typed.rstrip("/") if typed.startswith(("http://", "https://")) else effective
    if chosen and chosen != effective and known.base_url_env:
        files.apply(SetEnv(env_name(known.base_url_env), chosen))
    return chosen


def model_menu(ctx: Ctx, ids: list[str], present: str) -> Flow[str | None]:
    if not ids:
        return (yield from _text("Model name: ", "model.name")).strip() or None
    ordered = ([present] if present in ids else []) + [m for m in ids if m != present]
    labels = [m + (_CURRENT if m == present else "") for m in ordered] + [_CUSTOM_LABEL, _SKIP_LABEL]
    answer = yield from ask(Choice("Select default model:", tuple(labels), 0, searchable=True), "model.model")
    assert isinstance(answer, Picked)
    ctx.say()
    if answer.index < len(ordered):
        return ordered[answer.index]
    if answer.index == len(ordered):
        return (yield from _text("Enter model name: ", "model.name")).strip() or None
    return None


def effort(ctx: Ctx, files: Files, declared: tuple[str, ...] | None = None) -> Flow[None]:
    """`main`'s effort menu: the ladder (the current level marked), "Disable reasoning", "Skip". *declared*: the
    levels a plugin provider lists for the model (main's `setup_reasoning_efforts`); none listed skips the step."""
    if declared is not None and not declared:
        return
    efforts = list(declared if declared is not None else picker()["efforts"])
    present = current.read(files.store, ctx.environ).effort
    labels = (*(f"{e}{_CURRENT}" if e == present else e for e in efforts), "Disable reasoning", "Skip (keep current)")
    if present == "none":
        selected = len(efforts)
    else:
        fallback = efforts.index("medium") if "medium" in efforts else 0
        selected = efforts.index(present) if present in efforts else fallback
    answer = yield from ask(Choice("Select reasoning effort:", labels, selected), "model.effort")
    if not isinstance(answer, Picked):
        return
    ctx.say()
    if answer.index == len(labels) - 1:
        return
    value = "none" if answer.index == len(efforts) else efforts[answer.index]
    files.apply(SetValue(("agent", "reasoning_effort"), value))
    ctx.say("Reasoning effort disabled." if value == "none" else f"Reasoning effort set to: {value}")


def _stale_openai_base_url(files: Files) -> str | None:
    provider = current.read(files.store, {}).provider
    stale = files.store.env().get("OPENAI_BASE_URL") if provider not in ("", "custom") else None
    if stale:
        files.apply(SetEnv(env_name("OPENAI_BASE_URL"), ""))
    return stale


def _text(label: str, key: str) -> Flow[str]:
    answer = yield from ask(Text(label), key)
    return answer.text if isinstance(answer, Typed) else ""


def _secret(label: str, key: str) -> Flow[Secret | None]:
    """A key typed without echo; None for nothing typed (Enter, Ctrl+C)."""
    answer = yield from ask(Masked(label), key)
    if isinstance(answer, Keyed) and answer.value.reveal().strip():
        return Secret(answer.value.reveal().strip())
    return None
