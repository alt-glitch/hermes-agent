"""The doctor's API Connectivity section: main's 43 probes, run in parallel while the status line
shows, results printed in submission order.

A probe whose credential is absent prints nothing (main skips it). The rest make the same request
main makes (one GET per key; the IPv6 route a TCP connect), with the standard library's HTTP client;
an unreachable network answers as main does, with the error text in the detail. Probes that need
parts this build does not have (the AWS SDK, Azure identity, the Anthropic gateway and OAuth paths,
Google's key header) raise `NotBuilt` before any output when their credential is present.
"""

import concurrent.futures
import errno
import socket
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial

from hermes.cli.commands.doctor.facts import Facts
from hermes.cli.commands.doctor.report import Kind, Line, Probed, Report
from hermes.cli.context import NotBuilt

OPENROUTER_MODELS = "https://openrouter.ai/api/v1/models"
GITHUB_PROBE = "https://api.github.com/rate_limit"
# (label, key variables, models URL, base URL variable, has a models endpoint): main's table, as data.
KEYED = (
    ("Z.AI / GLM", ("GLM_API_KEY", "ZAI_API_KEY", "Z_AI_API_KEY"), "https://api.z.ai/api/paas/v4/models",
     "GLM_BASE_URL", True),
    ("Kimi / Moonshot", ("KIMI_API_KEY",), "https://api.moonshot.ai/v1/models", "KIMI_BASE_URL", True),
    ("StepFun Step Plan", ("STEPFUN_API_KEY",), "https://api.stepfun.ai/step_plan/v1/models", "STEPFUN_BASE_URL",
     True),
    ("Kimi / Moonshot (China)", ("KIMI_CN_API_KEY",), "https://api.moonshot.cn/v1/models", None, True),
    ("Arcee AI", ("ARCEEAI_API_KEY",), "https://api.arcee.ai/api/v1/models", "ARCEE_BASE_URL", True),
    ("GMI Cloud", ("GMI_API_KEY",), "https://api.gmi-serving.com/v1/models", "GMI_BASE_URL", True),
    ("DeepSeek", ("DEEPSEEK_API_KEY",), "https://api.deepseek.com/v1/models", "DEEPSEEK_BASE_URL", True),
    ("Hugging Face", ("HF_TOKEN",), "https://router.huggingface.co/v1/models", "HF_BASE_URL", True),
    ("NVIDIA NIM", ("NVIDIA_API_KEY",), "https://integrate.api.nvidia.com/v1/models", "NVIDIA_BASE_URL", True),
    ("Alibaba/DashScope", ("DASHSCOPE_API_KEY",), "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/models",
     "DASHSCOPE_BASE_URL", True),
    ("MiniMax", ("MINIMAX_API_KEY",), "https://api.minimax.io/v1/models", "MINIMAX_BASE_URL", True),
    ("MiniMax (China)", ("MINIMAX_CN_API_KEY",), "https://api.minimaxi.com/v1/models", "MINIMAX_CN_BASE_URL", False),
    ("Vercel AI Gateway", ("AI_GATEWAY_API_KEY",), "https://ai-gateway.vercel.sh/v1/models", "AI_GATEWAY_BASE_URL",
     True),
    ("Kilo Code", ("KILOCODE_API_KEY",), "https://api.kilo.ai/api/gateway/models", "KILOCODE_BASE_URL", True),
    ("OpenCode Zen", ("OPENCODE_ZEN_API_KEY",), "https://opencode.ai/zen/v1/models", "OPENCODE_ZEN_BASE_URL", True),
    ("OpenCode Go", ("OPENCODE_GO_API_KEY",), None, "OPENCODE_GO_BASE_URL", False),
    ("Actual Computer", ("ACTUAL_API_KEY",), "https://api.actual.inc/v1/models", None, True),
    ("Alibaba Cloud DashScope (China)", ("DASHSCOPE_API_KEY",),
     "https://dashscope.aliyuncs.com/compatible-mode/v1/models", "DASHSCOPE_CN_BASE_URL", True),
    ("Alibaba Cloud (Token Plan)", ("ALIBABA_TOKEN_PLAN_API_KEY",),
     "https://token-plan.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1/models", "ALIBABA_TOKEN_PLAN_BASE_URL",
     True),
    ("Alibaba Cloud (Token Plan, China)", ("ALIBABA_TOKEN_PLAN_CN_API_KEY", "ALIBABA_TOKEN_PLAN_API_KEY"),
     "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/models", "ALIBABA_TOKEN_PLAN_CN_BASE_URL",
     True),
    ("Alibaba Cloud (Coding Plan)", ("ALIBABA_CODING_PLAN_API_KEY", "DASHSCOPE_API_KEY"),
     "https://coding-intl.dashscope.aliyuncs.com/v1/models", "ALIBABA_CODING_PLAN_BASE_URL", True),
    ("Alibaba Cloud (Coding Plan, China)", ("ALIBABA_CODING_PLAN_CN_API_KEY", "ALIBABA_CODING_PLAN_API_KEY",
                                            "DASHSCOPE_API_KEY"),
     "https://coding.dashscope.aliyuncs.com/v1/models", "ALIBABA_CODING_PLAN_CN_BASE_URL", True),
    ("Azure Foundry", ("AZURE_FOUNDRY_API_KEY",), None, "AZURE_FOUNDRY_BASE_URL", True),
    ("CommandCode", ("COMMANDCODE_API_KEY",), "https://api.commandcode.ai/provider/v1/models", "COMMANDCODE_BASE_URL",
     True),
    ("CommandCode (Anthropic)", ("COMMANDCODE_API_KEY",), "https://api.commandcode.ai/provider/v1/models",
     "COMMANDCODE_ANTHROPIC_BASE_URL", True),
    ("DeepInfra", ("DEEPINFRA_API_KEY",), "https://api.deepinfra.com/v1/openai/models", "DEEPINFRA_BASE_URL", True),
    ("Fireworks AI", ("FIREWORKS_API_KEY",), "https://api.fireworks.ai/inference/v1/models", None, True),
    ("LM Studio", ("LM_API_KEY",), None, "LM_BASE_URL", False),
    ("Meta Model API", ("MODEL_API_KEY", "META_API_KEY", "META_MODEL_API_KEY"), "https://api.meta.ai/v1/models",
     "META_BASE_URL", True),
    ("Nebius Token Factory", ("NEBIUS_API_KEY", "NEBIUS_TOKEN_FACTORY_API_KEY"),
     "https://api.tokenfactory.nebius.com/v1/models?verbose=true", "NEBIUS_BASE_URL", True),
    ("NovitaAI", ("NOVITA_API_KEY",), "https://api.novita.ai/openai/v1/models", "NOVITA_BASE_URL", True),
    ("ollama-cloud", ("OLLAMA_API_KEY",), "https://ollama.com/v1/models", None, True),
    ("Ramp Router", ("RAMP_ROUTER_API_KEY", "ROUTER_API_KEY"), "https://api.router.com/v1/models",
     "RAMP_ROUTER_BASE_URL", True),
    ("Tencent TokenHub", ("TOKENHUB_API_KEY",), None, "TOKENHUB_BASE_URL", False),
    ("Upstage Solar", ("UPSTAGE_API_KEY",), "https://api.upstage.ai/v1/models", "UPSTAGE_BASE_URL", True),
    ("xai", ("XAI_API_KEY",), "https://api.x.ai/v1/models", None, True),
    ("xiaomi", ("XIAOMI_API_KEY",), "https://api.xiaomimimo.com/v1/models", None, False),
)
ANTHROPIC_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")
AWS_SOURCES = ("AWS_BEARER_TOKEN_BEDROCK", "AWS_ACCESS_KEY_ID", "AWS_PROFILE", "AWS_WEB_IDENTITY_TOKEN_FILE",
               "AWS_CONTAINER_CREDENTIALS_FULL_URI", "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI")
OPENROUTER_STATUS = {
    401: ("(invalid API key)", "Check OPENROUTER_API_KEY in .env"),
    402: ("(out of credits — payment required)",
          "OpenRouter account has insufficient credits. Fix: run 'hermes config set model.provider <provider>' to "
          "switch providers, or fund your OpenRouter account at https://openrouter.ai/settings/credits"),
    429: ("(rate limited)", "OpenRouter rate limit hit — consider switching to a different provider or waiting"),
}


@dataclass(frozen=True, slots=True)
class Answer:
    status: int | None = None  # the HTTP status, None when the request failed
    error: str = ""
    body: str = ""             # an HTTP error's body (its start)


def refuse_unbuilt(f: Facts) -> None:
    if any(f.env_value(name) for name in AWS_SOURCES):
        raise NotBuilt("hermes doctor (with AWS credentials: the Bedrock probe)")
    model = f.section("model")
    if [str(model.get(k) or "").strip().lower() for k in ("provider", "auth_mode")] == ["azure-foundry", "entra_id"]:
        raise NotBuilt("hermes doctor (with Azure Entra ID sign-in: its probe)")
    anthropic_base = f.env_value("ANTHROPIC_BASE_URL") or (
        str(model.get("base_url") or "") if str(model.get("provider") or "").strip().lower() == "anthropic" else "")
    if anthropic_base.strip():
        raise NotBuilt("hermes doctor (with an Anthropic gateway: its probe)")
    for _label, names, _url, base_env, _models in KEYED:
        base = f.env_value(base_env) if base_env else ""
        if any(f.env_value(n) for n in names) and ("googleapis.com" in base or base.rstrip("/").endswith("/anthropic")
                                                   or (base_env == "AZURE_FOUNDRY_BASE_URL")):
            raise NotBuilt("hermes doctor (a provider probe on an Anthropic, Azure or Google surface)")


def connectivity(r: Report, f: Facts) -> None:
    r.section("API Connectivity")
    probes = probe_plan(f)
    r.defer(f"Running {len(probes)} connectivity checks in parallel…", partial(run, probes))


def probe_plan(f: Facts) -> list[Callable[[], Probed]]:
    http = Http(f.env)
    force_ipv4 = bool(f.section("network").get("force_ipv4"))
    return [partial(_ipv6, force_ipv4), partial(_openrouter, f, http), partial(_anthropic, f, http),
            *(partial(_keyed, f, http, *row) for row in KEYED), _skipped, _skipped, partial(_github, f, http)]


def run(probes: list[Callable[[], Probed]]) -> list[Probed]:
    with concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="doctor-probe") as pool:
        return [future.result() for future in [pool.submit(probe) for probe in probes]]


def _row(kind: Kind, label: str, detail: str = "", issues: tuple[str, ...] = ()) -> Probed:
    return Probed((Line(kind, label, detail),), issues)


def _skipped() -> Probed:
    return Probed(())


class Http:
    """GET with the proxies the environment names, answering a status or the error's text."""

    def __init__(self, env: Mapping[str, str]) -> None:
        proxies = {k.lower().removesuffix("_proxy"): v for k, v in env.items()
                   if k.lower() in ("http_proxy", "https_proxy") and v}
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))

    def get(self, url: str, headers: Mapping[str, str]) -> Answer:
        request = urllib.request.Request(url, headers={"User-Agent": _agent(), **headers})
        try:
            with self.opener.open(request, timeout=10) as response:
                return Answer(response.status)
        except urllib.error.HTTPError as error:
            try:
                body = error.read(4096).decode("utf-8", "replace")
            except OSError:
                body = ""
            return Answer(error.code, body=body)
        except urllib.error.URLError as error:
            return Answer(None, str(error.reason))
        except (OSError, ValueError) as error:
            return Answer(None, str(error))


def _agent() -> str:
    from importlib.metadata import PackageNotFoundError, version

    from hermes.model.routing import USER_AGENT

    try:
        return f"{USER_AGENT}/{version('hermes-agent')}"
    except PackageNotFoundError:
        return USER_AGENT


def _ipv6(force_ipv4: bool) -> Probed:
    """A dead IPv6 route stalls every IPv6-first connect: name the remedy instead."""
    name, host = "IPv6 route", "openrouter.ai"
    if force_ipv4:
        return _skipped()
    try:
        infos = socket.getaddrinfo(host, 443, socket.AF_INET6, socket.SOCK_STREAM)
    except OSError:
        infos = []
    if not infos:
        return _skipped()
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock:
            sock.settimeout(2.0)
            sock.connect(infos[0][4])
    except TimeoutError:
        remedy = "set `network.force_ipv4: true` in config.yaml (or fix the IPv6 route)"
        return _row(Kind.WARN, name, f"(IPv6 route to {host} advertised but dead: connect timed out after 2s — "
                                     f"{remedy})",
                    (f"Dead IPv6 route: every IPv6-first connect stalls before IPv4 answers. Fix: {remedy}",))
    except OSError as error:
        if error.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EADDRNOTAVAIL):
            return _row(Kind.OK, name, "(no IPv6 route — IPv4 only)")
    return _row(Kind.OK, name, f"(IPv6 path to {host} reachable)")


def _openrouter(f: Facts, http: Http) -> Probed:
    """A key not of OpenRouter's shape (`sk-or-`) counts as none and never shadows a pooled one
    (main's resolution, a87d314e44)."""
    from hermes.model.credentials.singletons import usable_secret

    name = "OpenRouter API"
    candidates = (f.env_value("OPENROUTER_API_KEY"), *(row.secret.reveal() for row in f.auth.rows("openrouter")))
    key = next((k.strip() for k in candidates if usable_secret(k) and k.strip().startswith("sk-or-")), "")
    if not key:
        return _row(Kind.WARN, name, "(not configured)")
    answer = http.get(OPENROUTER_MODELS, {"Authorization": f"Bearer {key}"})
    if answer.status is None:
        return _row(Kind.FAIL, name, f"({answer.error})", ("Check network connectivity",))
    if answer.status == 200:
        return _row(Kind.OK, name)
    detail, issue = OPENROUTER_STATUS.get(answer.status, (f"(HTTP {answer.status})", None))
    return _row(Kind.FAIL, name, detail, (issue,) if issue else ())


def _anthropic(f: Facts, http: Http) -> Probed:
    name = "Anthropic API"
    key = next((f.env_value(n) for n in ANTHROPIC_KEYS if f.env_value(n)), "")
    if not key:
        return _skipped()
    from hermes.model.wire import anthropic

    token = anthropic.oauth_key(key)
    headers = ({"anthropic-version": "2023-06-01", "Authorization": f"Bearer {key}",
                "anthropic-beta": ",".join((*anthropic.BETAS, *anthropic.OAUTH_BETAS))}
               if token else {"anthropic-version": "2023-06-01", "x-api-key": key})
    answer = http.get("https://api.anthropic.com/v1/models", headers)
    if token and answer.status == 400 and "long context beta" in answer.body.lower() \
            and "not yet available" in answer.body.lower():
        # main asks once more without the 1M-context beta, which its list for this probe never holds
        answer = http.get("https://api.anthropic.com/v1/models", headers)
    if answer.status is None:
        return _row(Kind.WARN, name, f"({answer.error})")
    if answer.status == 200:
        return _row(Kind.OK, name)
    if answer.status == 401:
        return _row(Kind.FAIL, name, "(invalid API key)")
    return _row(Kind.WARN, name, "(couldn't verify)")


def _keyed(f: Facts, http: Http, name: str, names: tuple[str, ...], default: str | None, base_env: str | None,
           has_models: bool) -> Probed:
    key = next((f.env_value(n) for n in names if f.env_value(n)), "")
    if not key:
        return _skipped()
    label = name.ljust(20)
    if not has_models:
        return Probed((Line(Kind.OK, label, "(key configured)"),))
    base = f.env_value(base_env) if base_env else ""
    if not base and key.startswith("sk-kimi-"):
        base = KIMI_CODE   # a Kimi Code key is asked on its own OpenAI-compatible surface (main's _apikey_request)
    kimi = _host_is(base, "api.kimi.com")
    if kimi and base.rstrip("/").endswith("/coding"):
        base = base.rstrip("/") + "/v1"   # /coding alone has no /models
    url = base.rstrip("/") + "/models" if base else default
    headers = {"Authorization": f"Bearer {key}", **({"User-Agent": "claude-code/0.1.0"} if kimi else {})}
    answer = http.get(url or "", headers)
    if name == "Alibaba/DashScope" and not base and answer.status == 401:
        answer = http.get("https://dashscope.aliyuncs.com/compatible-mode/v1/models", headers)
    if answer.status is None:
        return Probed((Line(Kind.WARN, label, f"({answer.error})"),))
    if answer.status == 401:
        return Probed((Line(Kind.FAIL, label, "(invalid API key)"),), (f"Check {names[0]} in .env",))
    if answer.status == 200:
        return Probed((Line(Kind.OK, label),))
    return Probed((Line(Kind.WARN, label, f"(HTTP {answer.status})"),))


KIMI_CODE = "https://api.kimi.com/coding/v1"


def _host_is(url: str, domain: str) -> bool:
    """main's base_url_host_matches: the URL's host is *domain* or under it."""
    host = (urllib.parse.urlsplit(url if "://" in url else f"//{url}").hostname or "").rstrip(".")
    return bool(host) and (host == domain or host.endswith("." + domain))


def _github(f: Facts, http: Http) -> Probed:
    name = "GitHub token"
    var = next((v for v in ("GITHUB_TOKEN", "GH_TOKEN") if f.env_value(v)), None)
    if var is None:
        return _skipped()
    where = f"{f.shown}/.env" if var in f.dotenv else "the environment"
    answer = http.get(GITHUB_PROBE, {"Authorization": f"Bearer {f.env_value(var)}",
                                     "Accept": "application/vnd.github+json"})
    if answer.status is None:
        return _row(Kind.FAIL, name, f"({answer.error})", ("Check network connectivity",))
    if answer.status == 200:
        return _row(Kind.OK, name, f"({var} from {where} accepted by api.github.com)")
    if answer.status == 401:
        return _row(Kind.FAIL, name, f"({var} in {where} rejected by api.github.com — expired or revoked)",
                    (f"{var} in {where} is expired or revoked: remove it (gh CLI login is used instead) or paste a "
                     "fresh token",))
    return _row(Kind.FAIL, name, f"(HTTP {answer.status} from api.github.com)")
