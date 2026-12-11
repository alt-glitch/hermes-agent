"""`hermes dump`: a plain-text summary of this setup to paste into a support thread: the install,
the profile and its model, which API keys are set (never their values unless `--show-keys`, and then
masked), and a few feature counts and settings that differ from the defaults.

It reads only. Forms whose lines this build cannot state yet raise `NotBuilt` before any output: keys
held in the credential pool or borrowed from other tools' logins (main reads its pool for those
rows), a running gateway (its manager and pid), a gateway service unit (its scope), containers,
macOS and Windows, and `fallback_providers` (main's support redaction of them).
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.commands._config_read import Profile
    from hermes.cli.context import Context

# (env var, row label) in main's order.
API_KEYS = (
    ("OPENROUTER_API_KEY", "openrouter"), ("OPENAI_API_KEY", "openai"), ("ANTHROPIC_API_KEY", "anthropic"),
    ("ANTHROPIC_TOKEN", "anthropic_token"), ("NOUS_API_KEY", "nous"), ("GOOGLE_API_KEY", "google/gemini"),
    ("GEMINI_API_KEY", "gemini"), ("GLM_API_KEY", "glm/zai"), ("ZAI_API_KEY", "zai"), ("KIMI_API_KEY", "kimi"),
    ("MINIMAX_API_KEY", "minimax"), ("DEEPSEEK_API_KEY", "deepseek"), ("DASHSCOPE_API_KEY", "dashscope"),
    ("HF_TOKEN", "huggingface"), ("NVIDIA_API_KEY", "nvidia"), ("AI_GATEWAY_API_KEY", "ai_gateway"),
    ("OPENCODE_ZEN_API_KEY", "opencode_zen"), ("OPENCODE_GO_API_KEY", "opencode_go"),
    ("COMMANDCODE_API_KEY", "commandcode"), ("KILOCODE_API_KEY", "kilocode"), ("FIRECRAWL_API_KEY", "firecrawl"),
    ("TAVILY_API_KEY", "tavily"), ("PERPLEXITY_API_KEY", "perplexity"), ("KEENABLE_API_KEY", "keenable"),
    ("BROWSERBASE_API_KEY", "browserbase"), ("FAL_KEY", "fal"), ("ELEVENLABS_API_KEY", "elevenlabs"),
    ("GITHUB_TOKEN", "github"),
)
PLATFORMS = (("telegram", "TELEGRAM_BOT_TOKEN"), ("discord", "DISCORD_BOT_TOKEN"), ("slack", "SLACK_BOT_TOKEN"),
             ("whatsapp", "WHATSAPP_ENABLED"), ("signal", "SIGNAL_HTTP_URL"), ("email", "EMAIL_ADDRESS"),
             ("sms", "TWILIO_ACCOUNT_SID"), ("matrix", "MATRIX_HOMESERVER_URL"), ("mattermost", "MATTERMOST_URL"))
# The settings whose value main reports when it differs from the default.
OVERRIDES = (
    ("agent", "max_turns"), ("agent", "gateway_timeout"), ("agent", "session_stall_timeout"),
    ("agent", "sanitizer_heal_escalation_threshold"), ("agent", "tool_use_enforcement"),
    ("agent", "execution_guidance"), ("terminal", "backend"), ("terminal", "docker_image"),
    ("terminal", "persistent_shell"), ("browser", "allow_private_urls"), ("compression", "enabled"),
    ("compression", "threshold"), ("compression", "in_place"), ("display", "streaming"),
    ("display", "skin"), ("display", "show_reasoning"), ("privacy", "redact_pii"), ("tts", "provider"),
)


def main(ctx: Context) -> int:
    from hermes.cli.commands._config_read import load
    from hermes.cli.commands.profile import active_name

    p = load(ctx)
    config = p.config
    if config.get("fallback_providers"):
        raise NotBuilt("hermes dump (with fallback_providers: main's support redaction)")
    keys = _key_rows(p, show=bool(getattr(ctx.args, "show_keys", False)))
    gateway = _gateway(ctx)
    model, provider = _model(config)
    toolsets = config.get("toolsets", ["hermes-cli"])
    platforms = [name for name, var in PLATFORMS if p.env.get(var)]
    lines = [
        "--- hermes dump ---",
        f"version:          {_version(ctx)}",
        f"os:               {platform.system()} {platform.release()} {platform.machine()}",
        f"python:           {sys.version.split()[0]}",
        f"openai_sdk:       {_openai()}",
        f"profile:          {active_name(ctx.home)}",
        f"hermes_home:      {_shown(ctx)}",
        f"model:            {model}",
        f"provider:         {provider}",
        f"terminal:         {_terminal(p)}",
        "", "api_keys:", *keys,
        "", "features:",
        f"  toolsets:           {', '.join(map(str, toolsets)) if toolsets else '(default)'}",
        f"  mcp_servers:        {len(_section(config, 'mcp').get('servers') or {})}",
        f"  memory_provider:    {_section(config, 'memory').get('provider', '') or 'built-in'}",
        f"  gateway:            {gateway}",
        f"  platforms:          {', '.join(platforms) if platforms else 'none'}",
        f"  cron_jobs:          {_cron(ctx.home.path)}",
        f"  skills:             {_skills(ctx.home.path)}",
    ]
    overrides = _overrides(config)
    if overrides:
        lines += ["", "config_overrides:", *(f"  {key}: {value}" for key, value in overrides.items())]
    print("\n".join([*lines, "--- end dump ---"]))
    return 0


def _section(config: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    value = config.get(name)
    return value if isinstance(value, Mapping) else {}


def _model(config: Mapping[str, Any]) -> tuple[str, str]:
    section = config.get("model", "")
    if isinstance(section, Mapping):
        name = section.get("default") or section.get("model") or section.get("name") or "(not set)"
        return str(name), str(section.get("provider") or "(auto)")
    return (section if isinstance(section, str) else "") or "(not set)", "(auto)"


def _terminal(p: Profile) -> str:
    """The backend a terminal tool uses: `TERMINAL_ENV` (shell or `.env`) over `terminal.backend`."""
    configured = _section(p.config, "terminal").get("backend", "local")
    env = (p.env.get("TERMINAL_ENV") or "").strip().lower()
    if env and env != str(configured).strip().lower():
        return f"{env}  (TERMINAL_ENV overrides config.yaml terminal.backend={configured})"
    return str(configured)


def _key_rows(p: Profile, *, show: bool) -> list[str]:
    from hermes.core.redact import mask_secret

    _refuse_pooled(p)
    in_dotenv = {name for name, value in p.dotenv.items() if str(value).strip().strip("'\"")}
    rows = []
    for var, label in API_KEYS:
        value = p.env.get(var, "")
        shown = mask_secret(value) if show and value else ("set" if value else "not set")
        if value and var not in in_dotenv:
            shown += " (shell only — not in .env; managed/desktop backend may not see it)"
        rows.append(f"  {label:<20} {shown}")
    return rows


def _refuse_pooled(p: Profile) -> None:
    """main answers "set (auth pool)" for a key its credential pool holds, which it also seeds from
    other tools' logins: those homes are not reported here yet."""
    from hermes.cli.commands import _status_facts
    from hermes.model import AuthStore

    try:
        _status_facts.refuse_borrowed(p.env)
    except NotBuilt:
        raise NotBuilt("hermes dump (keys signed in through other tools' credential files)") from None
    snapshot = AuthStore.at(p.home.path).read()
    if snapshot.pools or snapshot.data.get("providers") or snapshot.corrupt:
        raise NotBuilt("hermes dump (keys held in the credential pool)")


def _gateway(ctx: Context) -> str:
    from hermes.cli.commands import _status_facts
    from hermes.core.platform import is_container, is_termux, is_wsl

    try:
        running, _ = _status_facts.gateway(ctx.home)
    except NotBuilt:
        raise NotBuilt("hermes dump (a gateway this build cannot identify)") from None
    if running:
        raise NotBuilt("hermes dump (with a running gateway: its manager and pid)")
    if is_termux(ctx.environ):
        return "stopped (Termux / manual process)"
    if sys.platform != "linux" or is_container():
        raise NotBuilt("hermes dump (the gateway line here: launchd, Windows tasks, containers)")
    systemctl = shutil.which("systemctl", path=ctx.environ.get("PATH"))
    if systemctl is None or (is_wsl() and not _systemd_running(systemctl)):
        return "stopped (manual process)"
    account = Path(_account(ctx))
    units = [account / ".config" / "systemd" / "user", Path("/etc/systemd/system")]
    if any(any(folder.glob("hermes-gateway*.service")) for folder in units if folder.is_dir()):
        raise NotBuilt("hermes dump (with a gateway service unit installed: its scope)")
    return "stopped (systemd (user))"


def _systemd_running(systemctl: str) -> bool:
    try:
        done = subprocess.run([systemctl, "is-system-running"], capture_output=True, text=True, timeout=5,
                              check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.stdout.strip().lower() in {"running", "degraded", "starting", "initializing"}


def _cron(home: Path) -> str:
    import json

    jobs_file = home / "cron" / "jobs.json"
    if not jobs_file.exists():
        return "0"
    try:
        jobs = json.loads(jobs_file.read_text(encoding="utf-8-sig")).get("jobs", [])
        return f"{sum(1 for job in jobs if job.get('enabled', True))} active / {len(jobs)} total"
    except Exception:  # main's words for any file it cannot read as jobs
        return "(error reading)"


def _skills(home: Path) -> int:
    from hermes.cli.commands._profile_manage import skill_count

    return skill_count(home)


def _overrides(config: Mapping[str, Any]) -> dict[str, str]:
    from hermes.core.config.layers import effective

    defaults = effective({}, lookup=lambda _name: None)
    found: dict[str, str] = {}
    for section, key in OVERRIDES:
        default, user = defaults.get(section, {}), config.get(section, {})
        if not isinstance(default, Mapping) or not isinstance(user, Mapping):
            continue
        value = user.get(key)
        if value is not None and value != default.get(key):
            found[f"{section}.{key}"] = str(value)  # Python's spelling, as main prints it: True, ['a']
    if config.get("toolsets", []) != defaults.get("toolsets", []):
        found["toolsets"] = str(config.get("toolsets", []))
    return found


def _version(ctx: Context) -> str:
    from hermes.cli import install

    root = str(Path(__file__).resolve().parents[4])
    facts, _stamp = install.read(root, ctx.home, ctx.environ)
    derived, commit = install.version(facts)
    short = _git(root, "rev-parse", "--short=8", "HEAD") or (commit[:8] if commit else "(unknown)")
    date = _git(root, "log", "-1", "--format=%cd", "--date=short", "HEAD")
    return f"{derived} [{short}] ({date})" if date else f"{derived} [{short}]"


def _git(root: str, *args: str) -> str:
    if not os.path.exists(os.path.join(root, ".git")) or shutil.which("git") is None:
        return ""
    try:
        done = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=5, cwd=root, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def _openai() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("openai")
    except PackageNotFoundError:
        return "not installed"


def _account(ctx: Context) -> str:
    from hermes.core import paths

    return paths.user_home(ctx.environ) or os.path.expanduser("~")


def _shown(ctx: Context) -> str:
    try:
        return "~/" + ctx.home.path.relative_to(_account(ctx)).as_posix()
    except ValueError:
        return str(ctx.home.path)
