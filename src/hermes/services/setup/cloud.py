"""`hermes model` for the providers a cloud account serves: AWS Bedrock, Google Vertex AI, Azure Foundry.

None of them signs in through a browser. Each reads the account's own credentials when a turn runs (the AWS
chain, Google's service account or Application Default Credentials, an Azure key), so setup asks only what a
route needs besides them, in `main`'s words and order:

    bedrock: the region, IAM chain or a Bedrock API key (the key's route is `custom:bedrock-mantle`), a model
    vertex: the GCP project and region (kept under `vertex:`, the URL is built from them at run time), a model
    azure-foundry: the endpoint, the key, the API format (probed, else asked), the deployment

What `main` asks the network (Bedrock's model list, Azure's `/models`) is tried where this build can; where it
cannot or nothing answers, the flow goes on with what is known offline, as `main` does.
"""

import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass

from hermes.core.config.views import VertexSection
from hermes.core.endpoint import provider_id
from hermes.core.ids import model_id
from hermes.core.secret import Secret
from hermes.services.setup import current
from hermes.services.setup.changes import DropValue, SetEnv, SetKey, SetRoute, SetValue
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Ctx, Flow, ask
from hermes.services.setup.model_setup import Facts, model_menu
from hermes.services.setup.steps import Keyed, Masked, Text, Typed, env_name

# -- AWS Bedrock ----------------------------------------------------------------------------------------

# The first group whose variables are all set names where the credentials come from (`main`'s order).
_AWS_CHAIN = (
    ("AWS_BEARER_TOKEN_BEDROCK",),
    ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"),
    ("AWS_PROFILE",),
    ("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",),
    ("AWS_WEB_IDENTITY_TOKEN_FILE",),
)
_BEDROCK_KEY = "AWS_BEARER_TOKEN_BEDROCK"
_BEDROCK_AUTH = (
    "  Choose authentication method:",
    "",
    "    1. IAM credential chain (recommended)",
    "       Works with EC2 instance roles, SSO, env vars, aws configure",
    "    2. Bedrock API Key",
    "       Enter your Bedrock API Key directly — also supports",
    "       team scenarios where an admin distributes keys",
    "",
)


def aws_source(now: current.Current) -> str:
    """The variable naming where AWS credentials come from, "" when the environment has none."""
    return next((group[0] for group in _AWS_CHAIN if all(now.value(v).strip() for v in group)), "")


def bedrock(ctx: Ctx, files: Files, known: Facts, now: current.Current) -> Flow[bool]:
    """Bedrock's native route (the IAM chain signs each request) or its API key on the mantle endpoint."""
    source = aws_source(now)
    if not source:
        ctx.say("  ⚠ No AWS credentials detected via environment variables.")
        ctx.say("  Bedrock will use boto3's default credential chain (IMDS, SSO, etc.)")
        ctx.say()
    ctx.say(f"  AWS credentials: {source} ✓" if source
            else "  AWS credentials: boto3 default chain (instance role / SSO)")
    ctx.say()
    present = now.value("AWS_REGION").strip() or now.value("AWS_DEFAULT_REGION").strip() or "us-east-1"
    typed = yield from _line(ctx, f"  AWS Region [{present}]: ", "bedrock.region")
    if typed is None:
        return False
    region = typed or present
    for line in _BEDROCK_AUTH:
        ctx.say(line)
    choice = yield from _line(ctx, "  Choice [1]: ", "bedrock.auth")
    if choice is None:
        return False
    if choice == "2":
        return (yield from _bedrock_key(ctx, files, region, now))
    ctx.say(f"  Discovering models in {region}...")
    from hermes.model import models

    # The live list (ListFoundationModels, signed as a turn is) is the model layer's to build
    # (plans/services-model.md "For other leads"); until then the curated list, as main offline.
    ids = list(models(known.slug))
    if not ids:
        ctx.say("  No models found. Check IAM permissions for bedrock:ListFoundationModels.")
        return False
    ctx.say(f"  Using {len(ids)} curated models (live discovery unavailable)")
    picked = yield from _pick(ctx, ids, now.model, "  Model ID: ")
    if not picked:
        ctx.say("  No change.")
        return False
    files.apply(SetRoute(provider_id(known.slug), model_id(picked), f"https://bedrock-runtime.{region}.amazonaws.com"))
    files.apply(SetValue(("bedrock", "region"), region))
    ctx.say(f"  Default model set to: {picked} (via AWS Bedrock, {region})")
    return True


def _bedrock_key(ctx: Ctx, files: Files, region: str, now: current.Current) -> Flow[bool]:
    """A Bedrock API key on the OpenAI-compatible mantle endpoint: for a person given a key by their AWS
    admin, with no account of their own. The route is a named provider entry carrying the key's variable,
    since a bare custom route sends no key to a host that is not OpenAI's."""
    mantle = f"https://bedrock-mantle.{region}.api.aws/v1"
    existing = now.value(_BEDROCK_KEY)
    if existing:
        ctx.say(f"  Bedrock API Key: {existing[:12]}... ✓")
    else:
        ctx.say(f"  Endpoint: {mantle}")
        ctx.say()
        answer = yield from ask(Masked("  Bedrock API Key: "), "bedrock.key")
        if not isinstance(answer, Keyed):
            return False
        key = answer.value.reveal().strip()
        if not key:
            ctx.say("  Cancelled.")
            return False
        files.apply(SetKey(env_name(_BEDROCK_KEY), Secret(key)))
        ctx.say("  ✓ API key saved.")
    ctx.say()
    from hermes.model import models

    ids = list(models("bedrock"))
    ctx.say(f"  Showing {len(ids)} curated models")
    picked = yield from _pick(ctx, ids, now.model, "  Model ID: ")
    if not picked:
        ctx.say("  No change.")
        return False
    files.apply(SetRoute(provider_id("custom:bedrock-mantle"), model_id(picked), None),
                DropValue(("model", "base_url")))
    files.apply(SetValue(("providers", "bedrock-mantle", "base_url"), mantle),
                SetValue(("providers", "bedrock-mantle", "key_env"), _BEDROCK_KEY),
                SetValue(("bedrock", "region"), region))
    ctx.say(f"  Default model set to: {picked} (via Bedrock API Key, {region})")
    ctx.say(f"  Endpoint: {mantle}")
    return True


# -- Google Vertex AI -----------------------------------------------------------------------------------

_VERTEX_FALLBACK = ("google/gemini-3-pro-preview", "google/gemini-3-flash-preview")


def vertex(ctx: Ctx, files: Files, known: Facts, now: current.Current) -> Flow[bool]:
    """Gemini through Vertex: OAuth2 from a service-account file or ADC (a path, never a key, is what `.env`
    holds); the project and region are plain settings, and the URL is built from them when a turn runs."""
    path = (now.value("VERTEX_CREDENTIALS_PATH") or now.value("GOOGLE_APPLICATION_CREDENTIALS")).strip()
    if path:
        ctx.say(f"  Vertex credentials: service account JSON ({path}) ✓")
    else:
        ctx.say("  Vertex credentials: Application Default Credentials (ADC)")
        ctx.say("    Vertex uses OAuth2, not a static API key. Either:")
        ctx.say("      • run 'gcloud auth application-default login', or")
        ctx.say("      • set VERTEX_CREDENTIALS_PATH in ~/.hermes/.env to a service account JSON")
    ctx.say()
    section = VertexSection.parse(files.store.user().get("vertex"))
    project_now = section.project_id.strip()
    typed = yield from _line(ctx, f"  GCP project ID [{project_now or 'from credentials'}]: ", "vertex.project")
    if typed is None:
        return False
    project = typed or project_now
    region_now = section.region.strip() or "global"
    typed = yield from _line(ctx, f"  Vertex region [{region_now}]: ", "vertex.region")
    if typed is None:
        return False
    region = typed or region_now
    from hermes.model import models

    picked = yield from model_menu(ctx, list(models(known.slug) or _VERTEX_FALLBACK), now.model)
    if not picked:
        ctx.say("  No change.")
        return False
    files.apply(SetRoute(provider_id(known.slug), model_id(picked), None), DropValue(("model", "base_url")))
    files.apply(SetValue(("vertex", "project_id"), project), SetValue(("vertex", "region"), region))
    ctx.say(f"  Default model set to: {picked} (via Google Vertex AI, {region})")
    return True


# -- Azure Foundry --------------------------------------------------------------------------------------

_AZURE_KEY = "AZURE_FOUNDRY_API_KEY"
_AZURE_INTRO = (
    "",
    "Azure Foundry Configuration",
    "=" * 50,
    "",
    "Azure Foundry can host models with either OpenAI-style or",
    "Anthropic-style API endpoints.  Hermes will probe your",
    "endpoint to auto-detect the transport and the deployed",
    "models when possible.",
    "",
)
_AZURE_AUTH = (
    "",
    "Authentication:",
    "  1. API key                  (AZURE_FOUNDRY_API_KEY in .env)",
    "  2. Microsoft Entra ID       (managed identity / workload identity / az login)",
    "     Recommended by Microsoft. Works for both OpenAI-style and Anthropic-style endpoints.",
    "     Requires the 'Azure AI User' role on the Foundry resource.",
)
_AZURE_FORMATS = (
    "",
    "Select the API format your Azure Foundry endpoint uses:",
    "  1. OpenAI-style  (POST /v1/chat/completions)",
    "     For: GPT models, Llama, Mistral, and most open models",
    "  2. Anthropic-style  (POST /v1/messages)",
    "     For: Claude models deployed via Anthropic API format",
)
_PROBE_VERSIONS = ("2025-04-01-preview", "2024-10-21")  # the oldest GA version that lists /models last
_ANTHROPIC_VERSION = "2025-04-15"
PROBE_WAIT = 6.0


def _mode_label(mode: str) -> str:
    return "OpenAI-style" if mode == "chat_completions" else "Anthropic-style"


@dataclass(frozen=True, slots=True)
class AzureNow:
    """The Azure route on the home (when it is the configured one) and the stored key."""

    base_url: str
    api_mode: str
    entra: bool
    key: str


def _azure_now(files: Files, now: current.Current) -> AzureNow:
    raw = files.store.user().get("model")
    auth = str(raw.get("auth_mode") or "").strip().lower() if isinstance(raw, Mapping) else ""
    mine = now.provider == "azure-foundry"
    return AzureNow(now.base_url if mine else "", now.api_mode if mine else "", mine and auth == "entra_id",
                    now.value(_AZURE_KEY))


@dataclass(frozen=True, slots=True)
class Detected:
    api_mode: str  # "" when nothing could tell
    models: tuple[str, ...]
    reason: str


def detect(base_url: str, key: str, wait: float = PROBE_WAIT) -> Detected:
    """What the endpoint says it is: an `/anthropic` path, an OpenAI-shaped `/models`, an Anthropic-shaped
    error to a zero-token `/v1/messages`, else nothing (`main`'s order)."""
    path = base_url.split("://", 1)[-1].partition("/")[2].lower().rstrip("/")
    if path.endswith("anthropic") or "anthropic/" in path + "/":
        return Detected("anthropic_messages", (), "URL path ends in /anthropic → Anthropic Messages API")
    base = base_url.rstrip("/")
    for url in (f"{base}/models", *(f"{base}/models?api-version={v}" for v in _PROBE_VERSIONS)):
        found = _get_models(url, key, wait)
        if found is not None:
            reason = (f"GET /models returned {len(found)} model(s) — OpenAI-style endpoint" if found
                      else "GET /models returned an OpenAI-shaped empty list — OpenAI-style endpoint")
            return Detected("chat_completions", found, reason)
    if _speaks_anthropic(base, key, wait):
        return Detected("anthropic_messages", (), "Endpoint accepts Anthropic Messages shape")
    return Detected("", (), "Could not probe endpoint (private network, missing model list, or non-standard path) — "
                    "falling back to manual API-mode selection")


def _headers(key: str) -> dict[str, str]:
    return {"api-key": key, "Authorization": f"Bearer {key}", "User-Agent": "hermes-agent/azure-detect"} if key else {}


def _get_models(url: str, key: str, wait: float) -> tuple[str, ...] | None:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=_headers(key)), timeout=wait) as reply:
            data = json.loads(reply.read(1024 * 1024).decode("utf-8", "replace"))
    except OSError, ValueError:
        return None
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    ids = (r.get("id") or r.get("model") or r.get("name") for r in rows if isinstance(r, dict))
    return tuple(str(i) for i in ids if isinstance(i, str) and i)


def _speaks_anthropic(base: str, key: str, wait: float) -> bool:
    root = base[:-3] if base.endswith("/v1") else base
    body = json.dumps({"model": "probe", "max_tokens": 1, "messages": [{"role": "user", "content": "ping"}]})
    request = urllib.request.Request(f"{root}/v1/messages?api-version={_ANTHROPIC_VERSION}", data=body.encode(),
                                     headers={**_headers(key), "anthropic-version": "2023-06-01",
                                              "content-type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=wait) as reply:
            return reply.status < 500
    except urllib.error.HTTPError as error:
        text = error.read(64 * 1024).decode("utf-8", "replace").lower()
        return "anthropic" in text or ('"type"' in text and '"error"' in text) or (
            error.code == 400 and ("messages" in text or "model" in text))
    except OSError, ValueError:
        return False


def azure_foundry(ctx: Ctx, files: Files, known: Facts, now: current.Current) -> Flow[bool]:
    """An Azure AI deployment: its endpoint, a key, the API format its URL or a probe tells (else asked),
    the deployment name, and the context window when it is known."""
    cur = _azure_now(files, now)
    for line in _AZURE_INTRO:
        ctx.say(line)
    if cur.base_url:
        ctx.say(f"  Current endpoint:  {cur.base_url}")
    if cur.api_mode:
        ctx.say(f"  Current API mode:  {_mode_label(cur.api_mode)}")
    if cur.entra:
        ctx.say("  Current auth mode: Microsoft Entra ID (keyless)")
    elif cur.key:
        ctx.say(f"  Current auth mode: API key ({cur.key[:8]}...)")
    ctx.say()
    hint = cur.base_url or ("e.g. https://<resource>.openai.azure.com/openai/v1 or "
                            "https://<resource>.services.ai.azure.com/anthropic")
    typed = yield from _line(ctx, f"API endpoint URL [{hint}]: ", "azure.url", cancelled="Cancelled.")
    if typed is None:
        return False
    url = (typed or cur.base_url).rstrip("/")
    if not url:
        ctx.say("No endpoint URL provided. Cancelled.")
        return False
    if not url.startswith(("http://", "https://")):
        ctx.say(f"Invalid URL: {url} (must start with http:// or https://)")
        return False
    for line in _AZURE_AUTH:
        ctx.say(line)
    default = "2" if cur.entra else "1"
    choice = yield from _line(ctx, f"Authentication mode [1/2] ({default}): ", "azure.auth", cancelled="Cancelled.")
    if choice is None:
        return False
    if (choice or default) == "2":
        # Keyless Entra ID needs a token from Azure's identity chain, which this build's model layer does not
        # mint yet (plans/services-model.md "For other leads"); main falls back the same way without it.
        ctx.say()
        ctx.say("⚠ Microsoft Entra ID sign-in is not in this build of Hermes yet.")
        ctx.say("  Falling back to API key auth.")
    ctx.say()
    answer = yield from ask(Masked(f"API key [{cur.key[:8] + '...' if cur.key else 'required'}]: "), "azure.key")
    if not isinstance(answer, Keyed):
        ctx.say()
        ctx.say("Cancelled.")
        return False
    key = answer.value.reveal().strip() or cur.key
    if not key:
        ctx.say("No API key provided. Cancelled.")
        return False
    ctx.say()
    ctx.say("◐ Probing endpoint to auto-detect transport and models...")
    found = detect(url, key)
    mode = yield from _azure_mode(ctx, found, cur)
    if mode is None:
        return False
    ctx.say()
    deployment = yield from _deployment(ctx, found.models, now.model or "(not set)")
    if deployment is None:
        return False
    if not deployment:
        ctx.say("No model name provided. Cancelled.")
        return False
    window = _window(deployment, url)
    files.apply(SetKey(env_name(_AZURE_KEY), Secret(key)))
    route = (SetValue(("model", "provider"), "azure-foundry"), SetValue(("model", "base_url"), url),
             SetValue(("model", "api_mode"), mode))  # main's key order for a new `model` section
    files.apply(*route, SetRoute(provider_id(known.slug), model_id(deployment), url, mode),
                SetValue(("model", "auth_mode"), "api_key", always=True), DropValue(("model", "entra")),
                *((SetValue(("model", "context_length"), window),) if window else ()))
    for name in ("OPENAI_BASE_URL", "OPENAI_API_KEY"):  # a stale custom endpoint would catch side tasks
        if files.store.env().get(name):
            files.apply(SetEnv(env_name(name), ""))
    for line in ("", "✓ Azure Foundry configured:", f"    Endpoint:       {url}",
                 f"    API mode:       {_mode_label(mode)}", "    Auth:           API key",
                 f"    Model:          {deployment}",
                 f"    Context length: {window:,} tokens" if window
                 else "    Context length: not auto-detected (will fall back at runtime)", ""):
        ctx.say(line)
    return True


def _azure_mode(ctx: Ctx, found: Detected, cur: AzureNow) -> Flow[str | None]:
    if found.api_mode:
        ctx.say(f"✓ Detected API transport: {_mode_label(found.api_mode)}")
        if found.reason:
            ctx.say(f"    ({found.reason})")
        if found.models:
            ctx.say(f"✓ Found {len(found.models)} deployed model(s) on this endpoint")
        return found.api_mode
    ctx.say(f"⚠ Auto-detection incomplete: {found.reason}")
    for line in _AZURE_FORMATS:
        ctx.say(line)
    default = "2" if cur.api_mode == "anthropic_messages" else "1"
    choice = yield from _line(ctx, f"API format [1/2] ({default}): ", "azure.mode", cancelled="Cancelled.")
    if choice is None:
        return None
    return "anthropic_messages" if (choice or default) == "2" else "chat_completions"


def _deployment(ctx: Ctx, found: tuple[str, ...], present: str) -> Flow[str | None]:
    if not found:
        typed = yield from _line(ctx, f"Model / deployment name [{present or 'e.g. gpt-5.4, claude-sonnet-4-6'}]: ",
                                 "azure.model", cancelled="Cancelled.")
        return None if typed is None else (typed or present)
    ctx.say("Available models on this endpoint:")
    for index, name in enumerate(found[:30], start=1):
        ctx.say(f"  {index:>2}. {name}")
    if len(found) > 30:
        ctx.say(f"  ... and {len(found) - 30} more (type name manually if not shown)")
    ctx.say()
    typed = yield from _line(ctx, f"Pick by number, or type a deployment name [{present or found[0]}]: ",
                             "azure.model", cancelled="Cancelled.")
    if typed is None:
        return None
    if not typed:
        return present or found[0]
    if typed.isdigit() and 1 <= int(typed) <= min(len(found), 30):
        return found[int(typed) - 1]
    return typed


def _window(model: str, url: str) -> int | None:
    """The deployment's context window when it is known (not the fallback every unknown model gets)."""
    from hermes.model import context_window
    from hermes.model.metadata import DEFAULT_CONTEXT

    found = context_window(model, "azure-foundry", None, base_url=url)
    return found if found and found != DEFAULT_CONTEXT else None


# -- shared ---------------------------------------------------------------------------------------------


def _line(ctx: Ctx, label: str, key: str, *, cancelled: str = "") -> Flow[str | None]:
    """A line prompt; None when it was interrupted (Ctrl+C, end of input), after `main`'s cancel words."""
    answer = yield from ask(Text(label), key)
    if not isinstance(answer, Typed):
        ctx.say()
        if cancelled:
            ctx.say(cancelled)
        return None
    return answer.text.strip()


def _pick(ctx: Ctx, ids: list[str], present: str, prompt: str) -> Flow[str | None]:
    if ids:
        return (yield from model_menu(ctx, ids, present))
    return (yield from _line(ctx, prompt, "model.name")) or None
