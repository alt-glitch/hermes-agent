"""`hermes fallback check [--live] [--json]`: whether each chain entry can be used, without a session.

Static: each entry resolved as the switch resolves it (`hermes.model.resolve` with the home's `auth.json` and
its plugins' providers); it is ready when the route carries a credential or needs none. `--live`: one
minimal request per statically ready entry, through the model layer's client alone (no recovery: a retry or
another provider would hide a dead entry); `auto` and `moa` are never probed. Exit 1 when an entry is not
ready, so cron and CI can gate on it. Errors name the entry's provider and reason; a credential never shows
(each error and URL goes through the redactor with the entry's own key as an exact secret).
"""

import dataclasses
import json
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime

from hermes.core.home import Home
from hermes.core.redact import Mode, Redactor
from hermes.model import Catalog, catalog
from hermes.model.credentials import AuthSnapshot, AuthStore
from hermes.model.fallback import chain_entries, fallback_chain
from hermes.model.routing import RouteError, RouteProblem, RouteRequest, is_local, resolve
from hermes.model.types import ApiMode, Route
from hermes.services.fallback.chain import Read, Say, read, say_dropped

LeftCore = Callable[[str], str]  # a provider id -> the words saying it moved to a plugin ("" when it did not)

_LIVE_PROMPT = ({"role": "user", "content": "Reply with exactly: OK"},)
_LIVE_MAX_TOKENS = 512
_LIVE_TIMEOUT = 30.0
_NOT_PROBED = frozenset({"auto", "moa"})
_UNKNOWN_TAIL = " Check 'hermes model' for available providers, or run 'hermes doctor' to diagnose config issues."

# `main`'s words for a provider whose credential is missing, where they are its own.
_NO_CREDENTIAL = {
    "nous": "Hermes is not logged into Nous Portal.",
    "openai-codex": "No Codex credentials stored. Run `hermes auth add openai-codex --type oauth` to authenticate.",
    "xai-oauth": "No xAI OAuth credentials stored. Select xAI Grok OAuth (SuperGrok / Premium+) in `hermes model`.",
    "qwen-oauth": "Qwen CLI credentials not found. Qwen OAuth was discontinued on 2026-04-15 and current Qwen CLI no "
                  "longer creates ~/.qwen/oauth_creds.json. Pick an API-key provider in `hermes model` instead: "
                  "Alibaba Cloud (Token Plan), Alibaba Cloud (Coding Plan) or Qwen Cloud.",
    "minimax-oauth": "Not logged into MiniMax OAuth. Run `hermes model` and select MiniMax (OAuth).",
    "anthropic": "No Anthropic credentials found. Run 'hermes auth add anthropic' to sign in, or set ANTHROPIC_TOKEN / "
                 "ANTHROPIC_API_KEY.",
}
# ... and for one whose endpoint is not given (a credential problem to `main`: the entry names a real provider).
_NO_ENDPOINT = {
    "vertex": "Vertex AI credentials could not be resolved. Vertex uses OAuth2 (not a static API key): provide a "
              "service-account JSON via GOOGLE_APPLICATION_CREDENTIALS (or VERTEX_CREDENTIALS_PATH) in ~/.hermes/.env, "
              "or run 'gcloud auth application-default login' for ADC. Set the GCP project/region under vertex: in "
              "config.yaml if they aren't embedded in the credentials. Run `hermes setup` to install Vertex support.",
    "azure-foundry": "Azure Foundry requires a base URL. Set it via 'hermes model' or the AZURE_FOUNDRY_BASE_URL "
                     "environment variable.",
    "custom": "provider 'custom' resolved without credentials (no endpoint or API key configured). If this is a named "
              "custom provider, use its real name (see providers: in config.yaml).",
}

# ... and for `auto` when nothing is configured.
_NO_PROVIDER = ("Hermes is not connected to any AI provider yet. Run `hermes model` to pick one, type `/login` in chat, "
                "or add a key with `hermes auth add <provider>`. (Advanced: put an API key such as OPENROUTER_API_KEY "
                "in {env}.)")


def _shown(home: Home, environ: Mapping[str, str]) -> str:
    """The home as `main` shows it: under the account home as `~/...`, else in full."""
    from hermes.core import paths

    account = paths.user_home(environ)
    if account:
        try:
            return "~/" + home.path.relative_to(account).as_posix()
        except ValueError:
            pass
    return str(home.path)


@dataclass
class EntryCheck:
    """One entry's verdict; `inference_ready` stays None until `--live` probes it."""

    provider: str
    model: str
    base_url: str = ""
    api_mode: str = ""
    auth_source: str = ""
    configured: bool = False
    auth_ready: bool = False
    inference_ready: bool | None = None
    latency_ms: int | None = None
    model_returned: str = ""
    error_class: str = ""
    error: str = ""

    @property
    def ready(self) -> bool:
        return self.configured and self.auth_ready and self.inference_ready is not False

    @property
    def status(self) -> str:
        if self.ready:
            return "ready" if self.inference_ready else "ready (static)"
        return self.error_class


@dataclass(frozen=True, slots=True)
class _Entry:
    """One chain entry with what checking it needs: its declared fields, its request, and its own key."""

    fields: Mapping[str, object]
    request: RouteRequest
    redactor: Redactor


def run(home: Home, environ: Mapping[str, str], *, live: bool, as_json: bool, left_core: LeftCore,
        say: Say) -> int:
    found = read(home.path, environ)
    seen = found.environ
    table = _table(home, seen)
    auth = AuthStore.at(home.path).read()
    entries = _entries(found, seen)
    results = [_static(home, entry, seen, auth, table, left_core) for entry in entries]
    if live:
        _probe(entries, results, seen, auth, table)
    ready = all(result.ready for result in results)
    if as_json:
        payload = {
            "profile": home.profile.name, "live": live, "ready": ready, "checked_at": datetime.now(UTC).isoformat(),
            "results": [{**dataclasses.asdict(r), "ready": r.ready, "status": r.status} for r in results],
            "dropped_entries": list(found.dropped),
        }
        say(json.dumps(payload, indent=2))
    elif not results and not found.dropped:
        say("\n  No fallback providers configured. Add one with: hermes fallback add\n")
    else:
        if results:
            _table_lines(results, live, say)
        if found.dropped:
            say_dropped(found.dropped, len(results), say)
    return 0 if ready else 1


def _table(home: Home, environ: Mapping[str, str]) -> Catalog:
    """The provider table a session of *home* resolves against: the shipped one with its plugins' providers."""
    from hermes.plugins import has_any

    if not has_any(home):
        return catalog()
    from hermes.plugins import Plugins
    from hermes.plugins.providers import catalog as with_plugins

    return with_plugins(Plugins.open(home, environ))[0]


def _entries(found: Read, environ: Mapping[str, str]) -> list[_Entry]:
    entries = chain_entries(found.config)
    requests = fallback_chain(found.config, environ)
    return [_Entry(fields, request, Redactor(exact_secrets=_secrets(request.api_key)))
            for fields, request in zip(entries, requests, strict=True)]


def _secrets(*candidates: str) -> tuple[str, ...]:
    return tuple(c for c in candidates if len(c) >= 8)


def _redact(entry: _Entry, text: object) -> str:
    return str(entry.redactor.redact(str(text or ""), Mode(force=True, urls=True)))


# -- static -------------------------------------------------------------------------------------------------


def _static(home: Home, entry: _Entry, environ: Mapping[str, str], auth: AuthSnapshot, table: Catalog,
            left_core: LeftCore) -> EntryCheck:
    provider = str(entry.fields.get("provider") or "").strip().lower()
    result = EntryCheck(provider=provider, model=str(entry.fields.get("model") or ""))
    try:
        route = resolve(entry.request, environ, auth=auth, table=table)
    except RouteError as error:
        if error.problem is RouteProblem.UNSUPPORTED:
            result.error_class, result.error = "config", _unknown(home, provider, left_core)
        elif error.problem is RouteProblem.MISSING and provider in _NO_ENDPOINT:
            result.configured, result.error_class, result.error = True, "auth", _NO_ENDPOINT[provider]
        elif error.problem is RouteProblem.MISSING and provider == "auto":
            result.configured, result.error_class, result.error = True, "auth", _NO_PROVIDER.format(
                env=f"{_shown(home, environ)}/.env")
        else:
            result.error_class, result.error = "config", _redact(entry, error)
        return result
    except ValueError as error:  # a provider name or URL the resolver cannot parse
        result.error_class, result.error = "config", _redact(entry, error) or type(error).__name__
        return result
    result.configured = True
    result.auth_ready = _credentialed(route)
    if not result.auth_ready:
        result.error_class = "auth"
        if entry.fields.get("base_url") or provider not in (_NO_CREDENTIAL.keys() | _keyed(table)):
            result.error = f"No usable credentials found for {provider}."
        else:
            row = table.providers.get(route.provider)
            keys = ", ".join(row.keys) if row is not None else ""
            result.error = _NO_CREDENTIAL.get(provider) \
                or f"No usable credentials found for provider '{provider}'. Set {keys}."
            return result  # `main` stops before it has an endpoint
    if route.quirks.transport is not None:  # code, not an endpoint: `main` names its process
        result.base_url, result.api_mode, result.auth_source = f"process://{route.provider}", str(route.api_mode), \
            "process"
        return result
    result.base_url = _redact(entry, route.endpoint.url)
    result.api_mode = str(route.api_mode)
    result.auth_source = _source(entry, route, auth)
    return result


def _unknown(home: Home, provider: str, left_core: LeftCore) -> str:
    """No provider of that name here: the profile's plugin it comes from when this build does not load it,
    else `main`'s words (with where it went, for a provider that left core for a plugin)."""
    from hermes.plugins import unloaded

    if note := unloaded(home, provider):
        return f"Unknown provider '{provider}' ({note})."
    hint = left_core(provider)
    return f"Unknown provider '{provider}'." + (f"\n\n{hint}" if hint else _UNKNOWN_TAIL)


def _keyed(table: Catalog) -> set[str]:
    """Providers whose missing key `main` names by its variables (every built-in with keys but OpenRouter)."""
    return {pid for pid, row in table.providers.items() if row.keys and pid != "openrouter"}


def _credentialed(route: Route) -> bool:
    """The route carries a key, or needs none: a local endpoint, the managed runtime, AWS's own chain, a
    plugin provider's own code (it signs in its own way)."""
    return bool(route.api_key.reveal()) or route.local_runtime or is_local(route.endpoint) \
        or route.provider == "bedrock" or route.api_mode is ApiMode.BEDROCK \
        or route.quirks.transport is not None


def _source(entry: _Entry, route: Route, auth: AuthSnapshot) -> str:
    """Where the key came from, in `main`'s words: `explicit` (the entry's own key or URL), the pool row's
    source, an `env:` variable, a named endpoint's `custom_provider:<name>`, a bare URL's `direct-alias`, AWS's
    `aws-sdk-default-chain`, a keyless local server's `default`."""
    if entry.request.api_key:
        return "explicit"
    if route.provider == "bedrock" and not route.api_key.reveal():
        return "aws-sdk-default-chain"
    found = route.credential
    if found is not None:
        if found.row_id is not None:
            row = next((r for r in auth.rows(found.provider) if r.id == found.row_id), None)
            return row.source if row is not None else found.source
        return found.source
    provider = str(entry.fields.get("provider") or "").strip()
    if route.provider == "custom" and provider.lower() != "custom":
        return f"custom_provider:{provider}"
    if route.provider == "custom":
        return "direct-alias"
    if entry.fields.get("base_url"):
        return "explicit"
    return "default" if is_local(route.endpoint) else ""


# -- live ---------------------------------------------------------------------------------------------------


def _probe(entries: Sequence[_Entry], results: Sequence[EntryCheck], environ: Mapping[str, str],
           auth: AuthSnapshot, table: Catalog) -> None:
    """One request per statically ready entry, all at once (each waits on its own provider)."""
    jobs = [(entry, result) for entry, result in zip(entries, results, strict=True)
            if result.ready and result.provider not in _NOT_PROBED]
    if not jobs:
        return
    with ThreadPoolExecutor(max_workers=min(8, len(jobs))) as pool:
        for future in [pool.submit(_live, entry, result, environ, auth, table) for entry, result in jobs]:
            future.result()


def _live(entry: _Entry, result: EntryCheck, environ: Mapping[str, str], auth: AuthSnapshot,
          table: Catalog) -> None:
    from hermes.model.client import complete
    from hermes.model.errors import ModelError
    from hermes.model.types import ChatRequest

    route = resolve(entry.request, environ, auth=auth, table=table)
    request = ChatRequest(messages=_LIVE_PROMPT, tools=(), max_tokens=_LIVE_MAX_TOKENS, timeout=_LIVE_TIMEOUT)
    started = time.monotonic()
    try:
        turn = complete(route, request, environ)
    except ModelError as error:
        result.latency_ms = _elapsed(started)
        result.inference_ready, result.error_class = False, f"live_{error.classified.reason.value}"
        result.error = _redact(entry, error)[:300] or error.classified.reason.value
        return
    result.latency_ms = _elapsed(started)
    if not (turn.text.strip() or (turn.reasoning or "").strip()):
        result.inference_ready, result.error_class = False, "live_response"
        result.error = "the provider answered without a usable completion"
        return
    result.inference_ready = True


def _elapsed(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


# -- the table ----------------------------------------------------------------------------------------------


def _mark(value: bool | None) -> str:
    return "—" if value is None else "ok" if value else "FAIL"


def _table_lines(results: Sequence[EntryCheck], live: bool, say: Say) -> None:
    say("")
    say(f"  {'#':<3}{'Provider / model':<44}{'Config':<8}{'Auth':<8}{'Live':<8}{'Latency':<10}Status")
    for index, r in enumerate(results, 1):
        latency = f"{r.latency_ms} ms" if r.latency_ms is not None else "—"
        label = f"{r.provider} / {r.model}"
        auth = _mark(r.auth_ready if r.configured else None)
        say(f"  {index:<3}{label[:43]:<44}{_mark(r.configured):<8}{auth:<8}{_mark(r.inference_ready):<8}"
            f"{latency:<10}{r.status}")
        if r.error:
            say(f"     {r.error}")
    say("")
    if not live:
        say("  Static check only (no inference request sent). Use --live to send one minimal request per entry.")
        say("")
