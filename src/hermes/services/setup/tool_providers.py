"""Provider changes for the tools checklist. Credentials are collected before changing the selected route."""

from dataclasses import dataclass
from urllib.parse import urlsplit

from hermes.core.config.layers import get
from hermes.core.endpoint import provider_id
from hermes.core.text import sanitize_display_text
from hermes.services.setup import current, model_setup
from hermes.services.setup.changes import Change, DropValue, SetEnv, SetKey, SetValue
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Ctx, Flow, ask
from hermes.services.setup.steps import Choice, Keyed, Masked, Picked, SignedIn, SignIn, Text, Typed, env_name
from hermes.tools.toolsets import Table, rows

CONFIGURABLE = frozenset({"vision", "tts", "stt", "web", "browser", "image_gen", "video_gen",
                          "x_search", "computer_use"})


@dataclass(frozen=True, slots=True)
class Provider:
    name: str
    label: str
    keys: tuple[str, ...] = ()
    login: str = ""
    engine: str = ""
    free: bool = False


_NOUS = Provider("nous", "Nous Subscription", login="nous")
_XAI = (Provider("xai", "xAI Grok OAuth (SuperGrok / Premium+)", login="xai-oauth"),
        Provider("xai", "xAI API key", ("XAI_API_KEY",)))
_MEDIA = (_NOUS, Provider("fal", "FAL", ("FAL_KEY",)), *_XAI,
          Provider("openrouter", "OpenRouter", ("OPENROUTER_API_KEY",)),
          Provider("deepinfra", "DeepInfra", ("DEEPINFRA_API_KEY",)))
_CHOICES = {
    "browser": (
        Provider("local", "Local Browser (Chromium)", engine="auto"),
        Provider("local", "Lightpanda (local, text only)", engine="lightpanda"),
        _NOUS,
        Provider("browser-use", "Browser Use", ("BROWSER_USE_API_KEY",)),
        Provider("browserbase", "Browserbase", ("BROWSERBASE_API_KEY", "BROWSERBASE_PROJECT_ID")),
        Provider("firecrawl", "Firecrawl", ("FIRECRAWL_API_KEY",)),
    ),
    "image_gen": (*_MEDIA,
                  Provider("openai", "OpenAI", ("OPENAI_API_KEY",)),
                  Provider("openai-codex", "OpenAI Codex", login="openai-codex"),
                  Provider("krea", "Krea", ("KREA_API_KEY",)),
                  Provider("meta-ai", "Meta", ("META_MODEL_API_KEY",))),
    "video_gen": _MEDIA,
    "x_search": _XAI,
    "computer_use": (Provider("cua", "cua-driver (background)"),),
}
_FIELDS = {"web": "backend", "computer_use": "backend", "browser": "cloud_provider"}


def _web(*, extract: bool) -> tuple[Provider, ...]:
    from hermes.tools.web import VENDORS

    providers = [_NOUS]
    for vendor in VENDORS.values():
        if extract and not vendor.extracts:
            continue
        if vendor.name == "xai":
            providers.extend(_XAI)
            continue
        if vendor.in_ring:
            providers.append(Provider(vendor.name, vendor.display + " (free, no key)", free=True))
        if vendor.name == "firecrawl":
            providers.append(Provider("firecrawl", "Firecrawl Self-Hosted", ("FIRECRAWL_API_URL",)))
        key = "FIRECRAWL_API_KEY" if vendor.name == "firecrawl" else vendor.key_env
        providers.append(Provider(vendor.name, vendor.display, (key,) if key else ()))
    return tuple(providers)


def needs_setup(ctx: Ctx, files: Files, key: str) -> bool:
    if key == "vision":
        return not model_setup.active_provider(current.read(files.store, ctx.environ), files)
    if key == "x_search":
        from hermes.tools import xai_access

        return not xai_access.present({**ctx.environ, **files.store.env().raw}, ctx.home)
    return not get(files.store.user(), key, _FIELDS.get(key, "provider"))


def _pick(title: str, labels: tuple[str, ...], key: str, default: int = 0) -> Flow[int]:
    answer = yield from ask(Choice(title, (*labels, "Skip"), default, searchable=True), key)
    assert isinstance(answer, Picked)
    return answer.index


def _text(label: str, key: str) -> Flow[str]:
    answer = yield from ask(Text(f"  {label}: "), key)
    return answer.text.strip() if isinstance(answer, Typed) else ""


def _url(raw: str) -> bool:
    try:
        parts = urlsplit(raw)
        return bool(parts.scheme in {"http", "https"} and parts.hostname and not parts.username
                    and not parts.password and not parts.query and not parts.fragment)
    except ValueError:
        return False


def _credentials(ctx: Ctx, files: Files, provider: Provider) -> Flow[list[Change] | None]:
    """An empty entry keeps an existing key. A missing required value cancels the entire change."""
    now = current.read(files.store, ctx.environ)
    changes: list[Change] = []
    if provider.login:
        from hermes.tools.specs.media import login_present

        if not login_present(ctx.home, provider.login):
            command = f"hermes auth add {provider.login}"
            result = yield from ask(SignIn(provider_id(provider.login), provider.label, command,
                                           activate_if_unset=False), "tools.login")
            if not isinstance(result, SignedIn):
                ctx.warning(f"Sign-in did not complete. Try again with `{command}`.")
                return None
    for name in provider.keys:
        keep = " (Enter to keep)" if now.value(name) else ""
        if name.endswith("_URL"):
            url = yield from _text(name + keep, "tools.url")
            if url and not _url(url):
                ctx.warning("Enter an HTTP or HTTPS endpoint without credentials, query or fragment.")
                return None
            if url:
                changes.append(SetEnv(env_name(name), url))
                continue
        else:
            answer = yield from ask(Masked(f"  {name}{keep}: "), "tools.key")
            if not isinstance(answer, Keyed):
                return None
            if answer.value:
                changes.append(SetKey(env_name(name), answer.value))
                continue
        if not now.value(name):
            ctx.warning(f"Missing {name}. Provider unchanged.")
            return None
    return changes


def _tier(provider: Provider) -> list[Change]:
    if provider.free:
        return [SetValue(("web", "provider_tier", provider.name), "free")]
    return [DropValue(("web", "provider_tier", provider.name), prune_empty=True)]


def _web_settings(ctx: Ctx, files: Files, search: Provider) -> Flow[list[Change] | None]:
    providers = _web(extract=True)
    labels = tuple(p.label for p in providers)
    default = providers.index(search) if search in providers else 0
    picked = yield from _pick("Select Extract Provider", labels, "tools.extract", default)
    if picked == len(labels):
        ctx.info("Web providers unchanged.")
        return None
    extract = providers[picked]
    changes = [] if extract == search else (yield from _credentials(ctx, files, extract))
    if changes is None:
        return None
    return [*changes, *_tier(search), *_tier(extract), SetValue(("web", "backend"), search.name, always=True),
            SetValue(("web", "search_backend"), search.name, always=True),
            SetValue(("web", "extract_backend"), extract.name, always=True),
            SetValue(("web", "use_gateway"), search.name == "nous" and extract.name == "nous")]


def choose(ctx: Ctx, files: Files, key: str) -> Flow[None]:
    if key == "tts":
        from hermes.services.setup import tts

        yield from tts.choose(ctx, files)
        return
    if key == "stt":
        from hermes.services.setup import stt

        yield from stt.choose(ctx, files)
        return
    if key == "vision":
        yield from _vision(ctx, files)
        return
    providers = _web(extract=False) if key == "web" else _CHOICES[key]
    path = (key, _FIELDS.get(key, "provider"))
    active = get(files.store.user(), *path)
    default = next((i for i, p in enumerate(providers) if p.name == active), 0)
    title = {"web": "Search", "image_gen": "Image Generation", "video_gen": "Video Generation",
             "browser": "Browser", "x_search": "xAI Credential", "computer_use": "Computer Use"}[key]
    index = yield from _pick(f"Select {title} Provider", tuple(p.label for p in providers), "tools.provider", default)
    if index == len(providers):
        return
    selected = providers[index]
    changes = yield from _credentials(ctx, files, selected)
    if changes is None:
        return
    if key == "web":
        web = yield from _web_settings(ctx, files, selected)
        if web is None:
            return
        changes.extend(web)
    elif key != "x_search":
        managed = selected.name == "nous"
        name = {"browser": "browser-use", "video_gen": "fal"}.get(key, selected.name) if managed else selected.name
        changes.append(SetValue(path, name, always=True))
        if key != "computer_use":
            changes.append(SetValue((key, "use_gateway"), managed))
        if key == "browser":
            changes.append(SetValue((key, "engine"), selected.engine or "auto", always=True))
        elif key in ("image_gen", "video_gen"):
            model = yield from _text("Model ID (blank for provider default)", "tools.model")
            changes.append(SetValue((key, "model"), model) if model else DropValue((key, "model")))
    files.apply(*changes)
    ctx.success(f"{title}: {selected.label}")
    from hermes.services.setup import tool_install

    if key == "browser":
        hook = {"lightpanda": "lightpanda", "auto": "chromium"}.get(selected.engine, "browserbase")
        yield from tool_install.offer(ctx, files, hook)
    elif key == "computer_use":
        yield from tool_install.offer(ctx, files, "cua_driver")
    elif key == "web" and selected.name == "ddgs":
        yield from tool_install.offer(ctx, files, "ddgs")


def reconfigure(ctx: Ctx, files: Files, table: Table) -> Flow[None]:
    tools = [(key, label) for key, label, _ in rows(table) if key in CONFIGURABLE]
    selected = yield from _pick("Which tool would you like to reconfigure?",
                                tuple(label for _, label in tools), "tools.reconfigure")
    if selected < len(tools):
        yield from choose(ctx, files, tools[selected][0])


def _vision(ctx: Ctx, files: Files) -> Flow[None]:
    """A vision route is independent of the chat model. Never retain an old endpoint's credential."""
    from hermes.model import inventory

    index = yield from _pick("Configure vision backend", ("Auto — use your main model", "Pick a provider and model",
                                                           "Custom OpenAI-compatible endpoint"), "tools.vision")
    if index == 3:
        return
    path = ("auxiliary", "vision")
    changes: list[Change] = [DropValue((*path, key), prune_empty=True) for key in
                             ("provider", "model", "base_url", "api_key", "api", "key_env", "api_key_env", "api_mode",
                              "default_headers", "extra_headers")]
    if index == 1:
        env = {**ctx.environ, **files.store.env().raw}
        providers = inventory(ctx.home, files.store.load(lookup=env.get).data, env).configured
        if not providers:
            ctx.warning("No provider is signed in. Run `hermes model` to add one.")
            return
        picked = yield from _pick("Vision provider", tuple(sanitize_display_text(p.label) for p in providers),
                                  "tools.vision.provider")
        if picked == len(providers):
            return
        provider = providers[picked]
        models = provider.models[:40]
        chosen = yield from _pick("Vision model", (*models, "Enter model ID"), "tools.vision.model")
        if chosen > len(models):
            return
        model = models[chosen] if chosen < len(models) else (yield from _text("Model ID", "tools.vision.id"))
        if not model:
            return
        changes += [SetValue((*path, "provider"), provider.id), SetValue((*path, "model"), model)]
    elif index == 2:
        url = yield from _text("Base URL", "tools.vision.url")
        if not _url(url):
            ctx.warning("Enter an HTTP or HTTPS endpoint without credentials, query or fragment.")
            return
        answer = yield from ask(Masked("  API key (blank for no authentication): "), "tools.vision.key")
        if not isinstance(answer, Keyed):
            return
        model = yield from _text("Model ID", "tools.vision.id")
        if not model:
            return
        if answer.value:
            name = env_name("AUXILIARY_VISION_API_KEY")
            changes.append(SetKey(name, answer.value, reference=(*path, "api_key")))
        changes += [SetValue((*path, "provider"), "custom"), SetValue((*path, "model"), model),
                    SetValue((*path, "base_url"), url)]
    files.apply(*changes)
    ctx.success("Vision configuration saved.")
