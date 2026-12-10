"""`hermes config show` and `hermes config get`: read one profile's configuration and print it.

Every value is read from the files of `ctx.home` and from `ctx.environ`, never from `os.environ`
or another profile: the old CLI loaded `<home>/.env` into the process environment before any
command ran; here that load is a pure function (`_apply_dotenv`) whose result only these commands
see. Corners still only the old code covers raise `Decline` before any output, and the old code runs. Secrets are masked unless `config get --raw` (or the profile turned redaction off).
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core import paths
from hermes.core.config import layers, schema
from hermes.core.config.env import EnvFile
from hermes.core.config.store import ConfigStore, Unreadable

from hermes.cli.context import NotBuilt

TYPE_CHECKING = False
if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.home import Home

RESET, BOLD, DIM, YELLOW, CYAN = "\033[0m", "\033[1m", "\033[2m", "\033[33m", "\033[36m"
_MISSING = object()

# Names only the launch environment may set; a `.env` line naming one is ignored.
_LAUNCH_ONLY = frozenset({"GATEWAY_STATUS_REPORT_URL", "HERMES_HOME", "HERMES_INSTALL_STATE_DIR",
                          "HERMES_MANAGED_DIR", "HERMES_POOL_CLAIM_SECRET"})
# Provider-routing names a parent process injects; dropped when the profile's `.env` lacks them,
# so a child launched from another profile does not inherit its provider path.
_PROFILE_ROUTING = frozenset({"COPILOT_ACP_BASE_URL", "COPILOT_CLI_PATH", "HERMES_ACP_AUTH_METHOD",
                              "HERMES_ACP_AUTO_APPROVE", "HERMES_COPILOT_ACP_ARGS",
                              "HERMES_COPILOT_ACP_COMMAND"})
# `terminal.<key>` -> the variable the terminal tools read; `config get TERMINAL_*` sees the bridge.
_TERMINAL_ENV = {k: "TERMINAL_" + k.upper() for k in (
    "modal_mode", "degraded_mode", "cwd", "temp_dir", "timeout", "lifetime_seconds", "docker_image",
    "docker_forward_env", "modal_image", "daytona_image", "vercel_runtime", "vercel_image", "ssh_host",
    "ssh_user", "ssh_port", "ssh_key", "container_cpu", "container_memory", "container_disk",
    "container_persistent", "docker_volumes", "docker_env", "docker_mount_cwd_to_workspace",
    "docker_network", "docker_extra_args", "docker_shm_size", "docker_run_as_host_user",
    "docker_snap_compat", "docker_persist_across_processes", "docker_shared_container_key",
    "docker_orphan_reaper", "sandbox_dir", "persistent_shell", "home_mode")} | {"backend": "TERMINAL_ENV"}


@dataclass(frozen=True, slots=True)
class Profile:
    """One profile's configuration as these commands read it."""

    home: Home
    env: dict[str, str]          # the environment after the profile's `.env` and the terminal bridge
    dotenv: dict[str, str]       # `.env` as written (`${VAR}` unexpanded)
    user: dict[str, Any]         # config.yaml's own tree, or its last good copy when it does not parse
    written: dict[str, Any]      # config.yaml's own tree, `{}` when it does not parse
    config: dict[str, Any]       # the effective config
    managed_dir: Path | None
    managed: dict[str, Any]
    managed_env: dict[str, str]
    redact: bool
    color: bool

    def env_value(self, name: str) -> str | None:
        value = self.env.get(name)
        return self.dotenv.get(name) if value is None else value

    def paint(self, text: str, *codes: str) -> str:
        return "".join(codes) + text + RESET if self.color else text


# --- reading --------------------------------------------------------------------------------


def load(ctx: Context) -> Profile:
    home, environ = ctx.home, ctx.environ
    if os.path.lexists(home.root / "profiles_run_elsewhere"):
        raise NotBuilt("hermes config (this case)")  # a plugin may run this profile elsewhere: its .env is then not read here
    store = ConfigStore(home.path)
    env_file = store.env() if store.env_path.exists() else None
    managed_dir = _managed_dir(environ)
    managed, managed_env_file = _managed_files(managed_dir)
    env, notes = _apply_dotenv(dict(environ), (store.env_path, env_file),
                               (managed_dir / ".env" if managed_dir else None, managed_env_file))
    if (env_file or managed_env_file) and any(
            name.endswith(("_API_KEY", "_TOKEN", "_SECRET", "_KEY")) and not value.isascii()
            for name, value in env.items()):
        raise NotBuilt("hermes config (this case)")  # the old loader strips non-ASCII from credentials and explains it on stderr
    sys.stderr.write("".join(notes))
    user, failed = _user_tree(store)
    config = layers.effective(user, lookup=env.get, managed=managed)
    redact = _redact_enabled(env, None if failed or not store.config_path.exists() else config)
    written = {} if failed else user
    _bridge_terminal(env, written, config)
    color = environ.get("NO_COLOR") is None and environ.get("TERM") != "dumb" and sys.stdout.isatty()
    return Profile(home, env, env_file.raw if env_file else {}, user, written, config, managed_dir, managed,
                   managed_env_file.raw if managed_env_file else {}, redact, color)


def _apply_dotenv(env: dict[str, str], own: tuple[Path, EnvFile | None],
                  managed: tuple[Path | None, EnvFile | None]) -> tuple[dict[str, str], list[str]]:
    """The environment as the old process held it after its dotenv pass (the profile's `.env`
    overrides the launch values, then the administrator's managed `.env` overrides both), and the
    warnings that pass printed."""
    launch, notes = dict(env), []
    for (path, layer), base in ((own, launch), (managed, env)):
        if layer is None:
            continue
        for name, value in layer.resolve(dict(base)).items():
            if name.upper() not in _LAUNCH_ONLY:
                env[name] = value
            else:
                notes.append(f"dotenv {path}: ignoring launch-only key {name} — only the launch environment "
                             "may set it\n")
    env_file = own[1]
    if env_file is not None:
        defined = {a.name for a in env_file.assignments if a.value is not None}
        for name in _PROFILE_ROUTING - defined:
            env.pop(name, None)
    return env, notes


def _user_tree(store: ConfigStore) -> tuple[dict[str, Any], bool]:
    """config.yaml's tree; for a file that does not parse, a warning and the newest good backup
    the old CLI left (else nothing). True as second item when the file failed."""
    try:
        return dict(store.user()), False
    except Unreadable as error:
        _warn_unreadable(store.config_path, error.error)
    backups = store.config_path.parent / "backups" / "config"
    prefix = store.config_path.name + ".good."
    try:
        newest = max((p for p in backups.iterdir() if p.name.startswith(prefix) and p.is_file()),
                     key=lambda p: p.name, default=None)
        good = ConfigStore.file(newest).user() if newest is not None else {}
    except (OSError, Unreadable):
        good = {}
    return dict(good), True


def _warn_unreadable(path: Path, error: BaseException) -> None:
    cause = error.__cause__ or error
    mark = getattr(cause, "problem_mark", None) or getattr(cause, "context_mark", None)
    where = f"line {mark.line + 1}" if isinstance(getattr(mark, "line", None), int) else ""
    problem = getattr(cause, "problem", None)
    details = " ".join((f"{problem}" if problem else str(cause).strip()).split())
    defaults = "Hermes is running on default settings until it is fixed, so none of your saved settings are applied."
    if isinstance(error, OSError):
        fix = ("Fix the file permissions or move it aside first." if isinstance(error, PermissionError)
               else "Try again; run `hermes config check` if it keeps failing.")
        message = f"Your settings file ({path}) could not be read. {defaults} {fix}"
    else:
        message = (f"Your settings file ({path}) has a formatting error{f' at {where}' if where else ''}. "
                   f"{defaults} Open it with `hermes config edit`, fix {where or 'the problem'}, then run "
                   "`hermes config check`.")
    sys.stderr.write(f"{message} Details: {details}\n⚠️  hermes config: {message}\n    Details: {details}\n")


def _managed_dir(environ: Mapping[str, str]) -> Path | None:
    override = environ.get("HERMES_MANAGED_DIR", "").strip()
    path = Path(override) if override else (None if os.name == "nt" else Path("/etc/hermes"))
    return path if path is not None and path.is_dir() else None


def _managed_files(managed_dir: Path | None) -> tuple[dict[str, Any], EnvFile | None]:
    """The administrator's config tree and `.env`; an unreadable or malformed one is ignored, as
    the old reader did (it logged and went on)."""
    if managed_dir is None:
        return {}, None
    try:
        managed = dict(ConfigStore(managed_dir).user())
    except Unreadable:
        managed = {}
    env_path = managed_dir / ".env"
    try:
        env_file = EnvFile.parse(env_path.read_bytes()) if env_path.exists() else None
    except OSError:
        env_file = None
    return managed, env_file


def _redact_enabled(env: Mapping[str, str], config: Mapping[str, Any] | None) -> bool:
    """`HERMES_REDACT_SECRETS` from the environment, else `security.redact_secrets` of an existing
    config file, else on."""
    raw = env.get("HERMES_REDACT_SECRETS")
    if raw is None and config is not None:
        security = config.get("security")
        value = security.get("redact_secrets") if isinstance(security, dict) else None
        raw = None if value is None else str(value).lower()
    return (raw or "true").lower() in {"1", "true", "yes", "on"}


def _bridge_terminal(env: dict[str, str], user: Mapping[str, Any], config: Mapping[str, Any]) -> None:
    """Mirror `terminal.*` into the variables the terminal tools read: keys written in the file win
    over the environment, defaults only fill gaps (the old startup bridge)."""
    raw = user.get("terminal")
    written = raw if isinstance(raw, dict) else {}
    terminal = config.get("terminal")
    if not isinstance(terminal, dict):
        return
    sources = (terminal.get("backend"), env.get("TERMINAL_ENV"))
    first, second = sources if "backend" in written else sources[::-1]
    backend = str(first or second or "")
    if isinstance(raw, dict) and "docker_image" in written:
        env["TERMINAL_DOCKER_IMAGE_PINNED"] = "1"
    elif "TERMINAL_DOCKER_IMAGE_PINNED" not in env:
        env["TERMINAL_DOCKER_IMAGE_PINNED"] = "1" if "TERMINAL_DOCKER_IMAGE" in env else "0"
    for key, name in _TERMINAL_ENV.items():
        if key not in terminal:
            continue
        value = terminal[key]
        if key == "cwd":
            text = str(value or "").strip()
            if text in {".", "auto", "cwd"}:
                continue
            ssh_tilde = backend.strip().lower() == "ssh" and (text == "~" or text.startswith("~/"))
            if isinstance(value, str) and not ssh_tilde:
                value = paths.expand_user(value, env)
        if (isinstance(raw, dict) and key in written) or name not in env:
            env[name] = json.dumps(value) if isinstance(value, (list, dict)) else str(value)


def install_root() -> Path:
    """The folder that holds `src/hermes/` (what `Install:` shows)."""
    return Path(os.path.realpath(__file__)).parents[4]


def mask_secret(value: str, empty: str = "") -> str:
    """`sk-p...7890`; `***` under 12 characters. A copy of `hermes.core.redact.vocab.mask_secret`:
    importing that package loads the whole redaction engine (11 ms), which these commands never use."""
    value = re.sub(r"[\x00-\x1f\x7f\x80-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064]", "", value) if value else value
    if not value:
        return empty
    return "***" if len(value) < 12 else f"{value[:4]}...{value[-4:]}"


# --- config show ----------------------------------------------------------------------------

_API_KEYS = (("OPENROUTER_API_KEY", "OpenRouter"), ("VOICE_TOOLS_OPENAI_KEY", "OpenAI (STT/TTS)"),
             ("EXA_API_KEY", "Exa"), ("PARALLEL_API_KEY", "Parallel"), ("FIRECRAWL_API_KEY", "Firecrawl"),
             ("TAVILY_API_KEY", "Tavily"), ("PERPLEXITY_API_KEY", "Perplexity"),
             ("BROWSERBASE_API_KEY", "Browserbase"), ("BROWSER_USE_API_KEY", "Browser Use"), ("FAL_KEY", "FAL"))
_ANTHROPIC_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")
_PERSONALITIES = frozenset({"catgirl", "concise", "creative", "helpful", "hype", "kawaii", "noir",
                            "philosopher", "pirate", "shakespeare", "surfer", "teacher", "technical", "uwu"})
_NEUTRAL = frozenset({"", "default", "neutral", "none"})
_SANDBOX_IMAGE = "nousresearch/hermes-sandbox:desktop"
_VERCEL_IMAGE = "vercel/sandbox/universal:latest"


def show(ctx: Context) -> int:
    p = load(ctx)
    c = p.config
    lines = ["", p.paint("┌─────────────────────────────────────────────────────────┐", CYAN),
             p.paint("│              ☤ Hermes Configuration                    │", CYAN),
             p.paint("└─────────────────────────────────────────────────────────┘", CYAN)]
    lines += _managed_banner(p)
    lines += _section(p, "Paths", [f"  Config:       {p.home.path / 'config.yaml'}",
                                   f"  Secrets:      {p.home.path / '.env'}", f"  Install:      {install_root()}"])
    keys = [f"  {name:<14} {mask_secret(p.env_value(var) or '', p.paint('(not set)', DIM))}" for var, name in _API_KEYS]
    anthropic = next((v for v in (p.dotenv.get(n) or p.env.get(n) or "" for n in _ANTHROPIC_KEYS) if v), "")
    keys.append(f"  {'Anthropic':<14} {mask_secret(anthropic, p.paint('(not set)', DIM))}")
    lines += _section(p, "API Keys", keys)
    lines += _model_lines(p) + _display_lines(p) + _terminal_lines(p)
    lines += _section(p, "Timezone", [f"  Timezone:     {c.get('timezone', '') or p.paint('(server-local)', DIM)}"])
    lines += _compression_lines(p) + _aux_lines(p)
    platforms = [f"  {label + ':':<13} {'configured' if p.env_value(var) else p.paint('not configured', DIM)}"
                 for label, var in (("Telegram", "TELEGRAM_BOT_TOKEN"), ("Discord", "DISCORD_BOT_TOKEN"))]
    lines += _section(p, "Messaging Platforms", platforms) + _skill_lines(p)
    lines += ["", p.paint("─" * 60, DIM), p.paint("  hermes config edit     # Edit config file", DIM),
              p.paint("  hermes config set <key> <value>", DIM),
              p.paint("  hermes setup           # Run setup wizard", DIM), ""]
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def _section(p: Profile, title: str, body: list[str]) -> list[str]:
    return ["", p.paint(f"◆ {title}", CYAN, BOLD), *body]


def _mapping(config: Mapping[str, Any], *keys: str) -> dict[str, Any]:
    """A section, `{}` when absent or not a mapping (the old reader crashed on `display: 5`)."""
    node: Any = config
    for key in keys:
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else {}


def _flatten(tree: Mapping[str, Any], prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for k, v in tree.items():
        dotted = f"{prefix}.{k}" if prefix else str(k)
        keys |= _flatten(v, dotted) if isinstance(v, dict) and v else {dotted}
    return keys


def _managed_banner(p: Profile) -> list[str]:
    keys, env = _flatten(p.managed), p.managed_env
    if not keys and not env:
        return []
    lines = ["", p.paint(f"  ⚷ Some settings are managed by your administrator ({p.managed_dir}) and cannot be changed",
                         YELLOW, BOLD)]
    lines += [p.paint(f"    Managed {label} keys: {', '.join(sorted(names))}", YELLOW)
              for label, names in (("config", keys), ("env", env)) if names]
    return lines


def _model_lines(p: Profile) -> list[str]:
    c = p.config
    max_turns = _mapping(c, "agent").get("max_turns")
    lines = [f"  Model:        {redact_value(c.get('model', 'not set'))}", f"  Max turns:    {max_turns}"]
    ghost = p.dotenv.get("HERMES_MAX_ITERATIONS")
    if ghost is not None and ghost.strip() != str(max_turns).strip():
        lines.append(p.paint(f"                ⚠ .env has stale HERMES_MAX_ITERATIONS={ghost} "
                             "(run 'hermes doctor --fix' to remove)", YELLOW))
    return _section(p, "Model", lines)


def _personality(config: Mapping[str, Any]) -> str:
    display = _mapping(config, "display")
    name = str(display.get("personality") or "").strip().lower()
    if name in _NEUTRAL:
        return "none"
    known = set(_PERSONALITIES)
    for user in (config.get("personalities"), _mapping(config, "agent").get("personalities")):
        if isinstance(user, dict):
            known |= {k for k in (str(n).strip().lower() for n in user) if k and k not in _NEUTRAL}
    return name if name in known else "none"


def _display_lines(p: Profile) -> list[str]:
    display = _mapping(p.config, "display")
    on = {True: "on", False: "off"}
    preview = display.get("user_message_preview")
    preview = preview if isinstance(preview, dict) else {}
    return _section(p, "Display", [
        f"  Personality:  {_personality(p.config)}",
        f"  Reasoning:    {on[bool(display.get('show_reasoning', True))]}",
        f"  Bell:         complete={on[bool(display.get('bell_on_complete', False))]}, "
        f"prompt={on[bool(display.get('bell_on_prompt', False))]}",
        f"  User preview: first {preview.get('first_lines', 2)} line(s), last {preview.get('last_lines', 2)} line(s)"])


def _terminal_lines(p: Profile) -> list[str]:
    t = _mapping(p.config, "terminal")
    default_timeout = layers.get(schema.defaults(), "terminal", "timeout")
    lines = [f"  Backend:      {t.get('backend', 'local')}", f"  Working dir:  {t.get('cwd', '.')}",
             f"  Timeout:      {t.get('timeout', default_timeout)}s"]

    def configured(*names: str) -> str:
        return "configured" if all(p.env_value(n) for n in names) else "(not set)"

    image = t.get("vercel_runtime") or t.get("vercel_image") or _VERCEL_IMAGE
    vercel = p.env_value("VERCEL_OIDC_TOKEN") or configured("VERCEL_TOKEN", "VERCEL_PROJECT_ID", "VERCEL_TEAM_ID") == "configured"
    extra = {
        "docker": [f"  Docker image: {t.get('docker_image', _SANDBOX_IMAGE)}"],
        "modal": [f"  Modal image:  {t.get('modal_image', _SANDBOX_IMAGE)}",
                  f"  Modal token:  {configured('MODAL_TOKEN_ID')}"],
        "daytona": [f"  Daytona image: {t.get('daytona_image', _SANDBOX_IMAGE)}",
                    f"  API key:      {configured('DAYTONA_API_KEY')}"],
        "vercel_sandbox": [f"  Vercel image:   {image}", f"  Vercel auth:    {'configured' if vercel else '(not set)'}"],
        "ssh": [f"  SSH host:     {p.env_value('TERMINAL_SSH_HOST') or '(not set)'}",
                f"  SSH user:     {p.env_value('TERMINAL_SSH_USER') or '(not set)'}"]}
    backend = t.get("backend")
    return _section(p, "Terminal", lines + (extra.get(backend, []) if isinstance(backend, str) else []))


def _percent(value: Any) -> str:
    """`value * 100` as a whole percent; a non-number is shown as written (the old line crashed)."""
    return f"{value * 100:.0f}" if isinstance(value, (int, float)) else str(value)


def _compression_lines(p: Profile) -> list[str]:
    comp = _mapping(p.config, "compression")
    enabled = comp.get("enabled", True)
    lines = [f"  Enabled:      {'yes' if enabled else 'no'}"]
    if enabled:
        lines.append(f"  Threshold:    {_percent(comp.get('threshold', 0.50))}%")
        tokens = comp.get("threshold_tokens")
        try:
            if tokens is not None and int(tokens) > 0:
                lines.append(f"  Token cap:    {int(tokens):,} tokens (takes lower of ratio vs absolute)")
        except (TypeError, ValueError):
            pass
        aux = _mapping(p.config, "auxiliary", "compression")
        lines += [f"  Target ratio: {_percent(comp.get('target_ratio', 0.20))}% of threshold preserved",
                  f"  Protect last: {comp.get('protect_last_n', 20)} messages",
                  f"  Protect first: {comp.get('protect_first_n', 3)} non-system head messages",
                  f"  Model:        {aux.get('model', '') or '(auto)'}"]
        provider = aux.get("provider", "auto")
        if provider and provider != "auto":
            lines.append(f"  Provider:     {provider}")
    return _section(p, "Context Compression", lines)


def _aux_lines(p: Profile) -> list[str]:
    vision = _mapping(p.config, "auxiliary", "vision")
    provider, model = vision.get("provider", "auto"), vision.get("model", "")
    if provider == "auto" and not model:
        return []
    parts = ", ".join([f"provider={provider}"] + ([f"model={model}"] if model else []))
    return _section(p, "Auxiliary Models (overrides)", [f"  {'Vision':12s}  {parts}"])


# --- skill settings (`metadata.hermes.config` declared by installed skills) -----------------

_SKIP_DIRS = frozenset((".git", ".github", ".hub", ".archive", ".curator_backups", ".locks", ".hermes-dist",
                        ".venv", "venv", "node_modules", "site-packages", "__pycache__", ".tox", ".nox",
                        ".pytest_cache", ".mypy_cache", ".ruff_cache"))
_SUPPORT_DIRS = frozenset(("references", "templates", "assets", "scripts"))
_OS_NAMES = {"macos": "darwin", "linux": "linux", "windows": "win32"}


def _skill_roots(p: Profile) -> list[Path]:
    """The profile's skills dir, then `skills.create_dir`, then `skills.external_dirs`."""
    skills = _mapping(p.user, "skills")

    def resolve(entry: str) -> Path:
        path = Path(paths.expand_user(paths.expand_vars(entry, p.env, nt=False), p.env))
        return (path if path.is_absolute() else p.home.path / path).resolve()

    local = (p.home.path / "skills").resolve()
    roots = [p.home.path / "skills"]
    create = skills.get("create_dir")
    if isinstance(create, str) and create.strip() and resolve(create.strip()) != local:
        roots.append(resolve(create.strip()))
    external = skills.get("external_dirs")
    for entry in [external] if isinstance(external, str) else external if isinstance(external, list) else []:
        text = str(entry).strip()
        path = resolve(text) if text else local
        if path != local and path not in roots and path.is_dir():
            roots.append(path)
    return [r for r in roots if r.is_dir()]


def _skill_files(root: Path) -> list[str]:
    """Every SKILL.md below *root*, links followed; a link back to a directory on the current
    branch is not entered again (a symlink loop would otherwise never end)."""
    found: list[str] = []
    chains = {str(root): (os.path.realpath(root),)}
    for top, dirs, files in os.walk(root, followlinks=True):
        chain, has_skill, keep = chains.pop(top, ()), "SKILL.md" in files, []
        for name in dirs:
            if name in _SKIP_DIRS or (has_skill and name in _SUPPORT_DIRS):
                continue
            child = os.path.join(top, name)
            real = os.path.realpath(child)
            if not any(real == seen or seen.startswith(real + os.sep) for seen in chain):
                chains[child] = (*chain, real)
                keep.append(name)
        dirs[:] = keep
        if has_skill:
            found.append(os.path.join(top, "SKILL.md"))
    return sorted(found)


def _frontmatter(text: str) -> dict[str, Any]:
    from hermes.core.config.yaml import YamlError, parse

    text = text.removeprefix("\ufeff")
    end = re.search(r"\n---\s*\n", text[3:]) if text.startswith("---") else None
    if end is None:
        return {}
    block = text[3:end.start() + 3]
    try:
        return parse(block)
    except YamlError:
        return {k.strip(): v.strip() for k, _, v in (ln.partition(":") for ln in block.strip().split("\n") if ":" in ln)}


def _skill_vars(p: Profile) -> list[dict[str, Any]]:
    skills = _mapping(p.user, "skills")
    disabled = _names(skills.get("disabled"))
    platform = p.env.get("HERMES_PLATFORM") or p.env.get("HERMES_SESSION_PLATFORM")
    by_platform = skills.get("platform_disabled") or {}
    if platform and isinstance(by_platform, dict) and by_platform.get(platform) is not None:
        disabled |= _names(by_platform[platform])
    disabled.discard("hermes-agent")
    found: dict[str, dict[str, Any]] = {}
    for root in _skill_roots(p):
        for path in _skill_files(root):
            try:
                front = _frontmatter(Path(path).read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeDecodeError):
                continue
            name = str(front.get("name") or Path(path).parent.name)
            if name in disabled or not _matches_os(front.get("platforms")):
                continue
            meta = front.get("metadata")
            declared = _mapping(meta, "hermes").get("config") if isinstance(meta, dict) else None
            for item in [declared] if isinstance(declared, dict) else declared if isinstance(declared, list) else []:
                key = str(item.get("key", "")).strip() if isinstance(item, dict) else ""
                if key and key not in found and str(item.get("description", "")).strip():
                    found[key] = {"key": key, "skill": name, "default": item.get("default")}
    return list(found.values())


def _names(value: Any) -> set[str]:
    if isinstance(value, str) and value.strip().startswith("["):
        import ast

        try:
            value = ast.literal_eval(value.strip())
        except (ValueError, SyntaxError):
            pass
    items = [value] if isinstance(value, str) else value if isinstance(value, (list, tuple, set)) else []
    return {str(v).strip() for v in items if str(v).strip()}


def _matches_os(platforms: Any) -> bool:
    if not platforms:
        return True
    items = platforms if isinstance(platforms, list) else [platforms]
    return any(sys.platform.startswith(_OS_NAMES.get(str(x).lower().strip(), str(x).lower().strip())) for x in items)


def _skill_lines(p: Profile) -> list[str]:
    declared = _skill_vars(p)
    if not declared:
        return []
    lines = []
    for var in declared:
        value = layers.get(p.user, "skills", "config", *var["key"].split("."))
        if value is None or (isinstance(value, str) and not value.strip()):
            value = "" if var["default"] is None else var["default"]
        if isinstance(value, str) and ("~" in value or "$" in value):
            value = paths.expand_user(paths.expand_vars(value, p.env, nt=False), p.env)
        shown = str(value) if value else p.paint("(not set)", DIM)
        tag = p.paint("[" + var["skill"] + "]", DIM)
        lines.append(f"  {var['key']:<20s} {shown}  {tag}")
    return _section(p, "Skill Settings", lines)


# --- config get -----------------------------------------------------------------------------

# Bare names `config set` routes to `.env` through the credential lifecycle.
_ENV_CONFIG_KEYS = frozenset({
    "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "VOICE_TOOLS_OPENAI_KEY", "EXA_API_KEY",
    "PARALLEL_API_KEY", "FIRECRAWL_API_KEY", "FIRECRAWL_API_URL", "FIRECRAWL_GATEWAY_URL", "TOOL_GATEWAY_URL",
    "CONNECTOR_GATEWAY_URL", "TOOL_GATEWAY_DOMAIN", "TOOL_GATEWAY_SCHEME", "TOOL_GATEWAY_USER_TOKEN",
    "TAVILY_API_KEY", "PERPLEXITY_API_KEY", "API_SERVER_KEY", "BROWSERBASE_API_KEY", "BROWSERBASE_PROJECT_ID",
    "BROWSER_USE_API_KEY", "FAL_KEY", "TELEGRAM_BOT_TOKEN", "DISCORD_BOT_TOKEN", "TERMINAL_SSH_HOST",
    "TERMINAL_SSH_USER", "TERMINAL_SSH_KEY", "SUDO_PASSWORD", "SLACK_BOT_TOKEN", "SLACK_APP_TOKEN", "GITHUB_TOKEN"})
_ENV_SHAPE = re.compile(r"^[A-Z][A-Z0-9_]*$")
# Leaf names whose value is a credential (exact match, so `token_count` stays visible).
_SECRET_LEAVES = frozenset({"api_key", "apikey", "key", "token", "access_token", "refresh_token", "id_token",
                            "secret", "client_secret", "password", "passwd", "authorization", "private_key",
                            "bearer", "jwt"})
_SECRET_SUFFIXES = ("_api_key", "_token", "_secret", "_password", "_key", "_access_key")
_PUBLIC_SUFFIXES = ("_url", "_host", "_user", "_id", "_domain", "_scheme")
_PLACEHOLDER = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*\}$")
# Per-platform display settings `platforms.<name>.<key>` reads from `display.platforms`.
_DISPLAY_KEYS = frozenset({
    "busy_ack_detail", "busy_steer_ack_enabled", "cleanup_progress", "interim_assistant_messages", "live_status",
    "long_running_notifications", "reasoning_style", "show_reasoning", "streaming",
    "suppress_warning_notifications", "tool_preview_length", "tool_progress", "tool_progress_grouping"})
# Roots the runtime reads that the defaults leave out, and roots whose sub-keys are user-named.
_EXTRA_ROOTS = frozenset({
    "allow_all_users", "always_log_local", "custom_providers", "fallback_model", "filter_silence_narration",
    "group_sessions_per_user", "image_gen", "known_builtin_toolsets", "known_plugin_toolsets", "mcp_servers",
    "multiplex_profiles", "platform_toolsets", "platforms", "plugins", "profile_routes", "require_mention",
    "reset_triggers", "signal", "smart_model_routing", "stt_echo_transcripts", "thread_sessions_per_user",
    "timeouts", "tool_gateway_declined_tools", "unauthorized_dm_behavior", "video_gen"})
_OPEN_ROOTS = frozenset({
    "bluebubbles", "channel_prompts", "checkpoints", "command_allowlist", "credential_pool_strategies",
    "custom_providers", "discord", "email", "goals", "hooks", "loops", "matrix", "mattermost", "mcp_servers",
    "model_catalog", "personalities", "plugins", "providers", "quick_commands", "secrets", "server_actions",
    "sessions", "signal", "slack", "sms", "telegram", "whatsapp"})
# Unseeded paths a reader uses: backend selection keys, then core keys covering their subtree.
_SELECTION_KEYS = frozenset(
    [f"{area}.{k}" for area in ("image_gen", "stt", "tts", "video_gen") for k in ("backend", "cloud_provider",
                                                                                  "provider", "use_gateway")]
    + ["browser.cloud_provider", "browser.use_gateway", "web.backend", "web.extract_backend",
       "web.search_backend", "web.use_gateway"])
_RUNTIME_TREES = ("computer_use.backend", "dashboard.kanban", "agent.personalities", "dashboard.sessions")
_PRESET_FIELDS = frozenset({"reference_models", "aggregator", "reference_temperature", "aggregator_temperature",
                            "reference_timeout", "degraded_reference_policy", "fanout", "enabled"})
_USAGE = ("Usage: hermes config get <key> [--json] [--raw]\n\nExamples:\n  hermes config get model\n"
          "  hermes config get terminal.backend\n  hermes config get skills.config --json\n")


def get(ctx: Context) -> int:
    key = getattr(ctx.args, "key", None)
    if key and "." not in key and not _ENV_SHAPE.match(key) and not _is_env_key(key) and key not in _roots():
        raise NotBuilt("hermes config (this case)")  # a bare name may be a registered env setting (`discord_home_channel`): old code knows them
    p = load(ctx)  # before the usage text: its warnings came first in the old startup too
    if not key:
        sys.stdout.write(_USAGE)
        return 1
    key, value = _lookup(p, key)
    if value is _MISSING:
        sys.stderr.write(f"Config key not set: {key}\n")
        return 1
    if not getattr(ctx.args, "raw", False) and p.redact:
        text = _maskable(value)
        if text:
            value = mask_secret(text) if is_secret_key(key) and not _PLACEHOLDER.match(text) else value
        else:
            value = redact_value(value, secret=is_secret_key(key))
    sys.stdout.write(_format(value, as_json=bool(getattr(ctx.args, "json", False))) + "\n")
    sys.stdout.flush()
    if split_key(key)[0] in _roots():
        known, suggestion = _validate(key)
        if not known:
            sys.stderr.write(p.paint(f"⚠ '{key}' is not a recognized config key — Hermes may not read it; the value "
                                     "printed above comes from your config file.", YELLOW) + "\n")
            if suggestion:
                sys.stderr.write(p.paint(f"  Did you mean: {suggestion}", YELLOW) + "\n")
    return 0


def _is_env_key(key: str) -> bool:
    upper = key.upper()
    return "." not in key and (upper in _ENV_CONFIG_KEYS or upper.endswith(("_API_KEY", "_TOKEN", "_SECRET"))
                               or upper.startswith("TERMINAL_SSH"))


def _lookup(p: Profile, key: str) -> tuple[str, Any]:
    """The key as resolved (a per-platform display key moves under `display.platforms`) and its value."""
    if _is_env_key(key) or ("." not in key and _ENV_SHAPE.match(key)):
        value = p.env_value(key.upper())
        if value is None and not _is_env_key(key):
            value = p.written.get(key)
            if value is not None:
                sys.stderr.write(f"  (note: {key} is a stale top-level config.yaml copy; `hermes config set {key} "
                                 f"<value>` moves it to .env, `hermes config unset {key}` removes it)\n")
        return key, _MISSING if value is None else value
    segs = split_key(key)
    legacy = ".".join(segs) if len(segs) >= 3 and segs[:2] == ["gateway", "platforms"] else None
    if legacy is not None:
        segs = segs[1:]
        key = ".".join(segs)
    if len(segs) == 3 and segs[0] == "platforms" and segs[2] in _DISPLAY_KEYS:
        key = f"display.platforms.{segs[1]}.{segs[2]}"
    value = _nested(p.config, split_key(key))
    if value is _MISSING and legacy is not None:
        value = _nested(p.config, split_key(legacy))
    return key, value


def split_key(key: str) -> list[str]:
    """A dotted key's segments; `\\.` is a literal dot."""
    return [part.replace("\0", ".") for part in key.replace("\\.", "\0").split(".")]


def _nested(tree: Any, parts: list[str]) -> Any:
    """The value at *parts*, preferring the longest existing literal dotted key at each mapping
    (`models.grok-4.6.context_length` reads the `grok-4.6` entry)."""
    i = 0
    while i < len(parts):
        if isinstance(tree, list):
            try:
                tree, i = tree[int(parts[i])], i + 1
            except (ValueError, IndexError):
                return _MISSING
        elif isinstance(tree, dict):
            n = next((n for n in range(len(parts) - i, 0, -1) if ".".join(parts[i:i + n]) in tree), 0)
            if not n:
                return _MISSING
            tree, i = tree[".".join(parts[i:i + n])], i + n
        else:
            return _MISSING
    return tree


def is_secret_key(key: str) -> bool:
    """Whether the last segment of *key* names a credential value."""
    leaf = key.rsplit(".", 1)[-1].lower().replace("-", "_")
    if _is_env_key(key):
        return not leaf.endswith(_PUBLIC_SUFFIXES)
    return leaf in _SECRET_LEAVES or leaf.endswith(_SECRET_SUFFIXES)


def _maskable(value: Any) -> str:
    """The text a scalar under a secret key shows masked; numbers count (YAML reads `1234` as int)."""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    return value if isinstance(value, str) else ""


def redact_value(value: Any, depth: int = 0, secret: bool = False) -> Any:
    """A copy of *value* with every scalar at or below a credential-named key masked. The old
    reader masked only a scalar directly under such a key, so `api_key: [sk-...]` printed in clear."""
    if depth > 20:
        return value
    if isinstance(value, dict):
        return {k: redact_value(v, depth + 1, secret or (isinstance(k, str) and is_secret_key(k)))
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact_value(v, depth + 1, secret) for v in value]
    text = _maskable(value)
    return mask_secret(text) if secret and text and not _PLACEHOLDER.match(text) else value


def _format(value: Any, *, as_json: bool) -> str:
    if as_json:
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (dict, list)):
        return _yaml_block(value).rstrip()
    return str(value)


def _yaml_block(value: Any) -> str:
    """Block YAML as the old CLI printed it (ruamel's safe emitter, YAML 1.1 quoting, no sort)."""
    import io

    from ruamel.yaml import YAML
    from ruamel.yaml.resolver import VersionedResolver

    class Yaml11(VersionedResolver):
        @property
        def processing_version(self) -> tuple[int, int]:
            return (1, 1)

    yaml = YAML(typ="safe", pure=True)
    yaml.Resolver = Yaml11
    yaml.default_flow_style, yaml.allow_unicode, yaml.width = False, True, 80
    yaml.sort_base_mapping_type_on_output = False
    yaml.indent(mapping=2, sequence=4, offset=2)
    out = io.StringIO()
    yaml.dump(value, out)
    return out.getvalue()


def _roots() -> frozenset[str]:
    return frozenset(schema.defaults()) | _EXTRA_ROOTS | _OPEN_ROOTS


def _validate(key: str) -> tuple[bool, str | None]:
    """Whether the schema (or a known runtime reader) knows *key*, and a near-miss suggestion."""
    known, suggestion = _schema_knows(key)
    if known or not key:
        return known, suggestion
    parts = split_key(key)
    dotted = ".".join(parts)
    preset = (len(parts) in (4, 5) and parts[:2] == ["moa", "presets"] and parts[3] in _PRESET_FIELDS
              and bool(parts[2]) and parts[2] == parts[2].strip()
              and (len(parts) == 4 or (parts[3] == "aggregator" and parts[4] in {"provider", "model", "reasoning_effort"})))
    runtime = dotted in _SELECTION_KEYS or any(dotted == t or dotted.startswith(t + ".") for t in _RUNTIME_TREES)
    return (True, None) if preset or runtime else (False, suggestion)


def _schema_knows(key: str) -> tuple[bool, str | None]:
    import difflib

    def closest(word: str, names: set[str]) -> str | None:
        return next(iter(difflib.get_close_matches(word, sorted(names), n=1, cutoff=0.6)), None)

    if not key:
        return False, None
    segs = split_key(key)
    top, defaults = segs[0], schema.defaults()
    if top.startswith("_") or top == "platforms" or key == "terminal.singularity_image":
        return True, None
    roots = set(_roots())
    if top not in roots:
        near = closest(top, roots)
        rest = ".".join(segs[1:])
        return False, None if near is None else f"{near}.{rest}" if rest else near
    if top in _OPEN_ROOTS:
        return True, None
    node, consumed = defaults.get(top), [top]
    for seg in segs[1:]:
        if seg == "platforms" or not isinstance(node, dict) or not node:
            return True, None
        if seg not in node:
            rest = ".".join(segs[len(consumed):])
            if split_key(rest)[0] in set(defaults) | _OPEN_ROOTS and _validate(rest)[0]:
                return False, rest
            sibling = closest(seg, set(node))
            return False, None if sibling is None else ".".join([*consumed, sibling])
        consumed.append(seg)
        node = node[seg]
    return True, None
