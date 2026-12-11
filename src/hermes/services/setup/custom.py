"""`hermes model`'s "Custom endpoint (enter URL manually)": any OpenAI-compatible server, local or remote.

Asked in `main`'s order and words: the base URL, an optional key (masked), `/v1` for a local server that
lacks it, a probe of `<url>/models`, the API mode, the model (picked from what the probe found, or typed),
a context length and a display name. Written: the key to `.env` under the endpoint's own variable
(`HERMES_CUSTOM_<HOST[_PORT][_PATH]>_<HASH>_API_KEY`, so two endpoints never share one), the route with
`api_key: ${VAR}`, and a `custom_providers` row (one per base URL) so the endpoint is offered again.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from hermes.core.endpoint import provider_id
from hermes.core.ids import model_id
from hermes.core.secret import Secret
from hermes.core.units import Seconds, seconds
from hermes.services.setup import current
from hermes.services.setup._files import Files
from hermes.services.setup.changes import SaveEndpoint, SetKey, SetRoute
from hermes.services.setup.flow import Ctx, Flow, ask
from hermes.services.setup.steps import Keyed, Masked, Text, Typed, env_name

_MODES = (  # (value, label, description, answers)
    ("", "Auto-detect", "Use Hermes URL heuristics; best for standard OpenAI-compatible endpoints.",
     ("1", "auto", "detect", "auto-detect")),
    ("chat_completions", "Chat Completions", "Use /chat/completions for standard OpenAI-compatible servers.",
     ("2", "chat", "chat_completions", "completions")),
    ("codex_responses", "Responses / Codex", "Use /responses for Codex-compatible tool-calling backends.",
     ("3", "responses", "codex", "codex_responses")),
    ("anthropic_messages", "Anthropic Messages", "Use /v1/messages for Anthropic-compatible endpoints.",
     ("4", "anthropic", "anthropic_messages", "messages")),
)
_ANSWERS = {answer: value for value, _label, _what, answers in _MODES for answer in answers}
PROBE_WAIT = seconds(5)
_LOCAL = ("localhost", "127.0.0.1", "0.0.0.0", ":11434", ":8080", ":5000")


class Stop(Exception):
    """The flow ends here (a cancel or a refusal already said why)."""


def key_env(base_url: str) -> str:
    """The `.env` name of an endpoint's key (`main`'s `endpoint_api_key_env`)."""
    parsed = urllib.parse.urlparse(base_url.strip())
    if not parsed.hostname:
        return "HERMES_MODEL_API_KEY"
    identity = parsed.hostname + (f"_{parsed.port}" if parsed.port else "")
    path = parsed.path.strip("/")
    if path and path.lower() != "v1":
        identity = f"{identity}_{path}"
    port = parsed.port or {"http": 80, "https": 443}.get(parsed.scheme.lower(), "")
    canonical = f"{parsed.scheme.lower()}://{parsed.hostname.lower()}:{port}{parsed.path.rstrip('/')}"
    identity = f"{identity}_{hashlib.sha256(canonical.encode()).hexdigest()[:8].upper()}"
    slug = re.sub(r"[^A-Z0-9]+", "_", identity.upper()).strip("_")
    return f"HERMES_CUSTOM_{slug}_API_KEY" if slug else "HERMES_CUSTOM_API_KEY"


def display_name(base_url: str) -> str:
    """"Local (localhost:11434)", "RunPod (x.runpod.io)", or the host capitalised."""
    name = re.sub(r"/v1/?$", "", base_url.replace("https://", "").replace("http://", "").rstrip("/")).split("/")[0]
    if "localhost" in name or "127.0.0.1" in name:
        return f"Local ({name})"
    if "runpod" in name.lower():
        return f"RunPod ({name})"
    return name.capitalize()


def detected_mode(base_url: str) -> str:
    """The wire a URL mandates (the model layer's rule): Anthropic's hosts and `/anthropic` paths, OpenAI's."""
    parsed = urllib.parse.urlparse(base_url.strip().lower().rstrip("/"))
    host, path = parsed.hostname or "", parsed.path
    if host == "api.anthropic.com" or path.endswith(("/anthropic", "/anthropic/v1")) or (
            host == "api.kimi.com" and "/coding" in path):
        return "anthropic_messages"
    if host == "api.openai.com" or host.endswith(".api.openai.com"):
        return "codex_responses"
    return ""


@dataclass(frozen=True, slots=True)
class Probe:
    models: tuple[str, ...] | None  # None: nothing answered
    probed: str
    base_url: str  # the base that answered (or the one typed)
    suggested: str  # the other spelling, offered when nothing answered


def probe(key: str, base_url: str, wait: Seconds = PROBE_WAIT) -> Probe:
    """`GET <base>/models`, then the same with `/v1` added or dropped (`main`'s light heuristics)."""
    base = base_url.strip().rstrip("/")
    other = base[:-3].rstrip("/") if base.endswith("/v1") else base + "/v1"
    for candidate in (base, other):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        request = urllib.request.Request(candidate + "/models", headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=wait) as reply:
                data = json.loads(reply.read().decode("utf-8", "replace"))
        except (OSError, ValueError, urllib.error.URLError):
            continue
        rows = data.get("data") if isinstance(data, dict) else None
        ids = tuple(str(r["id"]) for r in rows if isinstance(r, dict) and r.get("id")) if isinstance(rows, list) else ()
        return Probe(ids, candidate + "/models", candidate, "")
    return Probe(None, base + "/models", base, other)


def flow(ctx: Ctx, files: Files, now: current.Current) -> Flow[bool]:
    """The whole custom endpoint step; True when a model was saved."""
    try:
        return (yield from _flow(ctx, files, now))
    except Stop:
        return False


def _text(label: str, key: str) -> Flow[str]:
    answer = yield from ask(Text(label), key)
    if not isinstance(answer, Typed):
        raise _cancelled()
    return answer.text.strip()


def _cancelled() -> Stop:
    return Stop("Cancelled.")


def _flow(ctx: Ctx, files: Files, now: current.Current) -> Flow[bool]:
    current_url, current_key = now.value("OPENAI_BASE_URL"), now.value("OPENAI_API_KEY")
    ctx.say("Custom OpenAI-compatible endpoint configuration:")
    if current_url:
        ctx.say(f"  Current URL: {current_url}")
    if current_key:
        ctx.say(f"  Current key: {current_key[:8]}...")
    ctx.say()
    try:
        url = yield from _text(f"API base URL [{current_url or 'e.g. https://api.example.com/v1'}]: ", "custom.url")
        shown = current_key[:8] + "..." if current_key else "optional"
        answer = yield from ask(Masked(f"API key [{shown}]: "), "custom.key")
        if not isinstance(answer, Keyed):
            raise _cancelled()
        typed = answer.value.reveal().strip()
    except Stop:
        ctx.say()
        ctx.say("Cancelled.")
        raise
    url = url or current_url
    if not url:
        ctx.say("No URL provided. Cancelled.")
        raise Stop
    if not url.startswith(("http://", "https://")):
        ctx.say(f"Invalid URL: {url} (must start with http:// or https://)")
        raise Stop
    key = typed or (current_key if current_key and _same_origin(current_url or "https://api.openai.com/v1", url)
                    else "")
    if not typed and current_key and not key:
        key = yield from _key_for_new_origin(ctx, current_url or "https://api.openai.com/v1", url)
    lowered = url.rstrip("/").lower()
    if any(mark in lowered for mark in _LOCAL) and not lowered.endswith("/v1"):
        ctx.say()
        ctx.say("  Hint: Did you mean to add /v1 at the end?")
        ctx.say("  Most local model servers (Ollama, vLLM, llama.cpp) require it.")
        ctx.say(f"  e.g. {url.rstrip('/')}/v1")
        if (yield from _text("  Add /v1? [Y/n]: ", "custom.v1")).lower() in {"", "y", "yes"}:
            url = url.rstrip("/") + "/v1"
            ctx.say(f"  Updated URL: {url}")
        ctx.say()
    found = _say_probe(ctx, probe(key, url))
    url = found.base_url if found.models is not None else url
    mode = yield from _mode(ctx, url, now)
    name = yield from _model(ctx, found.models or ())
    raw_length = yield from _text("Context length in tokens [leave blank for auto-detect]: ", "custom.context")
    default_name = display_name(url)
    label = (yield from _text(f"Display name [{default_name}]: ", "custom.name")) or default_name
    length = _context_length(ctx, raw_length)
    if length is None and name:
        _say_context(ctx, name, url)
    variable = ""
    if key:
        variable = key_env(url)
        files.apply(SetKey(env_name(variable), Secret(key)))
        ctx.say(f"  API key saved to .env as {variable}")
    if name:
        files.apply(SetRoute(provider_id("custom"), model_id(name), url, mode,
                             key_env=env_name(variable) if variable else None))
        ctx.say(f"Default model set to: {name} (via {url})")
    else:
        ctx.say("Endpoint saved. Use `/model` in chat or `hermes model` to set a model.")
    if files.apply_endpoint(SaveEndpoint(label, url, variable, name, mode, length)):
        ctx.say(f'  💾 Saved to custom providers as "{label}" (edit in config.yaml)')
    return bool(name)


def _same_origin(a: str, b: str) -> bool:
    pa, pb = urllib.parse.urlparse(a), urllib.parse.urlparse(b)
    return (pa.scheme, pa.hostname, pa.port) == (pb.scheme, pb.hostname, pb.port)


def _key_for_new_origin(ctx: Ctx, key_url: str, url: str) -> Flow[str]:
    """The stored `OPENAI_API_KEY` belongs to its own host: a new host is asked for its own key."""
    old, new = urllib.parse.urlparse(key_url), urllib.parse.urlparse(url)
    origin = f"{new.scheme}://{new.netloc.rpartition('@')[2]}"
    ctx.say(f"  The saved key is for {old.scheme}://{old.netloc.rpartition('@')[2]}; it is not sent to {origin}.")
    answer = yield from ask(Masked(f"API key for {origin} [blank = no key]: "), "custom.key.origin")
    if not isinstance(answer, Keyed):
        ctx.say()
        ctx.say("Cancelled.")
        raise Stop
    return answer.value.reveal().strip()


def _say_probe(ctx: Ctx, found: Probe) -> Probe:
    if found.models is not None and found.base_url != found.probed.removesuffix("/models"):
        ctx.say(f"Warning: endpoint verification worked at {found.base_url}/models, not the exact URL you entered. "
                "Saving the working base URL instead.")
    elif found.models is not None:
        ctx.say(f"Verified endpoint via {found.probed} ({len(found.models)} model(s) visible)")
    else:
        ctx.say(f"Warning: could not verify this endpoint via {found.probed}. Hermes will still save it.")
        if found.suggested.endswith("/v1"):
            ctx.say(f"  If this server expects /v1 in the path, try base URL: {found.suggested}")
        elif found.suggested:
            ctx.say(f"  If /v1 should not be in the base URL, try: {found.suggested}")
    return found


def _mode(ctx: Ctx, url: str, now: current.Current) -> Flow[str]:
    detected = detected_mode(url)
    default = (now.api_mode if now.provider == "custom" else "") or detected
    ctx.say()
    ctx.say("Select API compatibility mode:")
    for index, (value, label, what, _answers) in enumerate(_MODES, 1):
        marks = [m for m, hit in (("detected", bool(detected) and value == detected), ("current", value == default))
                 if hit]
        ctx.say(f"  {index}. {label}{f' [{' / '.join(marks)}]' if marks else ''}")
        ctx.say(f"     {what}")
    raw = (yield from _text("Choice [1-4, Enter to keep current/detected]: ", "custom.mode")).lower()
    if not raw:
        mode = default
    elif raw in _ANSWERS:
        mode = _ANSWERS[raw]
    else:
        ctx.say(f"Invalid API mode choice: {raw}. Falling back to auto-detect.")
        mode = ""
    ctx.say(f"  API mode: {mode}" if mode else "  API mode: auto-detect")
    return mode


def _model(ctx: Ctx, models: tuple[str, ...]) -> Flow[str]:
    manual = "Model name (e.g. gpt-4, llama-3-70b): "
    if len(models) == 1:
        ctx.say(f"  Detected model: {models[0]}")
        if (yield from _text("  Use this model? [Y/n]: ", "custom.model.use")).lower() in {"", "y", "yes"}:
            return models[0]
        return (yield from _text(manual, "custom.model"))
    if len(models) > 1:
        ctx.say("  Available models:")
        for index, name in enumerate(models, 1):
            ctx.say(f"    {index}. {name}")
        pick = yield from _text(f"  Select model [1-{len(models)}] or type name: ", "custom.model")
        return models[int(pick) - 1] if pick.isdigit() and 1 <= int(pick) <= len(models) else pick
    return (yield from _text(manual, "custom.model"))


def _context_length(ctx: Ctx, text: str) -> int | None:
    if not text:
        return None
    try:
        value = int(text.replace(",", "").replace("k", "000").replace("K", "000"))
    except ValueError:
        ctx.say(f"Invalid context length: {text} — will auto-detect.")
        return None
    return value if value > 0 else None


def _say_context(ctx: Ctx, model: str, url: str) -> None:
    from hermes.model import context_window
    from hermes.model.metadata import DEFAULT_CONTEXT

    found = context_window(model, "custom", None, base_url=url)
    if found and found != DEFAULT_CONTEXT:
        ctx.say(f"  Context length auto-detected: {_tokens(found)} tokens")
    else:
        ctx.say(f"  Context length: not detected — using the default {_tokens(DEFAULT_CONTEXT)} tokens "
                "(set model.context_length in config.yaml to override)")


def _tokens(count: int) -> str:
    """`main`'s banner form: 256K, 1M, 1.5M."""
    if count >= 1_000_000:
        value = count / 1_000_000
        return f"{value:g}M"
    if count >= 1_000:
        return f"{round(count / 1_000)}K"
    return str(count)
