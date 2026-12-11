"""`hermes config show` and `hermes config get`: one profile's configuration, read and printed.

Secrets are masked unless `config get --raw` (or the profile turned redaction off).
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes.cli.commands.config.keys import (
    MISSING,
    PLACEHOLDER,
    display_platform_key,
    format_value,
    is_env_config_key,
    is_env_setting_key,
    is_secret_key,
    mask_secret,
    maskable,
    nested,
    redact_value,
    roots,
    split_key,
    validate,
)
from hermes.cli.commands.config.read import BOLD, CYAN, DIM, YELLOW, Profile, install_root, load
from hermes.core import paths
from hermes.core.config import layers, schema

TYPE_CHECKING = False
if TYPE_CHECKING:
    from hermes.cli.context import Context

_API_KEYS = (
    ("OPENROUTER_API_KEY", "OpenRouter"),
    ("VOICE_TOOLS_OPENAI_KEY", "OpenAI (STT/TTS)"),
    ("EXA_API_KEY", "Exa"),
    ("PARALLEL_API_KEY", "Parallel"),
    ("FIRECRAWL_API_KEY", "Firecrawl"),
    ("TAVILY_API_KEY", "Tavily"),
    ("PERPLEXITY_API_KEY", "Perplexity"),
    ("BROWSERBASE_API_KEY", "Browserbase"),
    ("BROWSER_USE_API_KEY", "Browser Use"),
    ("FAL_KEY", "FAL"),
)
_ANTHROPIC_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")
_PERSONALITIES = frozenset(
    {
        "catgirl",
        "concise",
        "creative",
        "helpful",
        "hype",
        "kawaii",
        "noir",
        "philosopher",
        "pirate",
        "shakespeare",
        "surfer",
        "teacher",
        "technical",
        "uwu",
    }
)
_NEUTRAL = frozenset({"", "default", "neutral", "none"})
_SANDBOX_IMAGE = "nousresearch/hermes-sandbox:desktop"
_VERCEL_IMAGE = "vercel/sandbox/universal:latest"


def show(ctx: Context) -> int:
    p = load(ctx)
    c = p.config
    lines = [
        "",
        p.paint("┌─────────────────────────────────────────────────────────┐", CYAN),
        p.paint("│              ☤ Hermes Configuration                    │", CYAN),
        p.paint("└─────────────────────────────────────────────────────────┘", CYAN),
    ]
    lines += _managed_banner(p)
    lines += _section(
        p,
        "Paths",
        [
            f"  Config:       {p.home.path / 'config.yaml'}",
            f"  Secrets:      {p.home.path / '.env'}",
            f"  Install:      {install_root()}",
        ],
    )
    keys = [f"  {name:<14} {mask_secret(p.env_value(var) or '', p.paint('(not set)', DIM))}" for var, name in _API_KEYS]
    anthropic = next((v for v in (p.dotenv.get(n) or p.env.get(n) or "" for n in _ANTHROPIC_KEYS) if v), "")
    keys.append(f"  {'Anthropic':<14} {mask_secret(anthropic, p.paint('(not set)', DIM))}")
    lines += _section(p, "API Keys", keys)
    lines += _model_lines(p) + _display_lines(p) + _terminal_lines(p)
    lines += _section(p, "Timezone", [f"  Timezone:     {c.get('timezone', '') or p.paint('(server-local)', DIM)}"])
    lines += _compression_lines(p) + _aux_lines(p)
    platforms = [
        f"  {label + ':':<13} {'configured' if p.env_value(var) else p.paint('not configured', DIM)}"
        for label, var in (("Telegram", "TELEGRAM_BOT_TOKEN"), ("Discord", "DISCORD_BOT_TOKEN"))
    ]
    lines += _section(p, "Messaging Platforms", platforms) + _skill_lines(p)
    lines += [
        "",
        p.paint("─" * 60, DIM),
        p.paint("  hermes config edit     # Edit config file", DIM),
        p.paint("  hermes config set <key> <value>", DIM),
        p.paint("  hermes setup           # Run setup wizard", DIM),
        "",
    ]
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
    lines = [
        "",
        p.paint(
            f"  ⚷ Some settings are managed by your administrator ({p.managed_dir}) and cannot be changed", YELLOW, BOLD
        ),
    ]
    lines += [
        p.paint(f"    Managed {label} keys: {', '.join(sorted(names))}", YELLOW)
        for label, names in (("config", keys), ("env", env))
        if names
    ]
    return lines


def _model_lines(p: Profile) -> list[str]:
    c = p.config
    max_turns = _mapping(c, "agent").get("max_turns")
    lines = [f"  Model:        {redact_value(c.get('model', 'not set'))}", f"  Max turns:    {max_turns}"]
    ghost = p.dotenv.get("HERMES_MAX_ITERATIONS")
    if ghost is not None and ghost.strip() != str(max_turns).strip():
        lines.append(
            p.paint(
                f"                ⚠ .env has stale HERMES_MAX_ITERATIONS={ghost} (run 'hermes doctor --fix' to remove)",
                YELLOW,
            )
        )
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
    return _section(
        p,
        "Display",
        [
            f"  Personality:  {_personality(p.config)}",
            f"  Reasoning:    {on[bool(display.get('show_reasoning', True))]}",
            f"  Bell:         complete={on[bool(display.get('bell_on_complete', False))]}, "
            f"prompt={on[bool(display.get('bell_on_prompt', False))]}",
            f"  User preview: first {preview.get('first_lines', 2)} line(s), "
            f"last {preview.get('last_lines', 2)} line(s)",
        ],
    )


def _terminal_lines(p: Profile) -> list[str]:
    t = _mapping(p.config, "terminal")
    default_timeout = layers.get(schema.defaults(), "terminal", "timeout")
    lines = [
        f"  Backend:      {t.get('backend', 'local')}",
        f"  Working dir:  {t.get('cwd', '.')}",
        f"  Timeout:      {t.get('timeout', default_timeout)}s",
    ]

    def configured(*names: str) -> str:
        return "configured" if all(p.env_value(n) for n in names) else "(not set)"

    image = t.get("vercel_runtime") or t.get("vercel_image") or _VERCEL_IMAGE
    vercel = (
        p.env_value("VERCEL_OIDC_TOKEN")
        or configured("VERCEL_TOKEN", "VERCEL_PROJECT_ID", "VERCEL_TEAM_ID") == "configured"
    )
    extra = {
        "docker": [f"  Docker image: {t.get('docker_image', _SANDBOX_IMAGE)}"],
        "modal": [
            f"  Modal image:  {t.get('modal_image', _SANDBOX_IMAGE)}",
            f"  Modal token:  {configured('MODAL_TOKEN_ID')}",
        ],
        "daytona": [
            f"  Daytona image: {t.get('daytona_image', _SANDBOX_IMAGE)}",
            f"  API key:      {configured('DAYTONA_API_KEY')}",
        ],
        "vercel_sandbox": [
            f"  Vercel image:   {image}",
            f"  Vercel auth:    {'configured' if vercel else '(not set)'}",
        ],
        "ssh": [
            f"  SSH host:     {p.env_value('TERMINAL_SSH_HOST') or '(not set)'}",
            f"  SSH user:     {p.env_value('TERMINAL_SSH_USER') or '(not set)'}",
        ],
    }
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
        except TypeError, ValueError:
            pass
        aux = _mapping(p.config, "auxiliary", "compression")
        lines += [
            f"  Target ratio: {_percent(comp.get('target_ratio', 0.20))}% of threshold preserved",
            f"  Protect last: {comp.get('protect_last_n', 20)} messages",
            f"  Protect first: {comp.get('protect_first_n', 3)} non-system head messages",
            f"  Model:        {aux.get('model', '') or '(auto)'}",
        ]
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

_SKIP_DIRS = frozenset(
    (
        ".git",
        ".github",
        ".hub",
        ".archive",
        ".curator_backups",
        ".locks",
        ".hermes-dist",
        ".venv",
        "venv",
        "node_modules",
        "site-packages",
        "__pycache__",
        ".tox",
        ".nox",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    )
)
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
    block = text[3 : end.start() + 3]
    try:
        return parse(block)
    except YamlError:
        return {
            k.strip(): v.strip() for k, _, v in (ln.partition(":") for ln in block.strip().split("\n") if ":" in ln)
        }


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
            except OSError, UnicodeDecodeError:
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

        with contextlib.suppress(ValueError, SyntaxError):
            value = ast.literal_eval(value.strip())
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

_GET_USAGE = (
    "Usage: hermes config get <key> [--json] [--raw]\n\nExamples:\n  hermes config get model\n"
    "  hermes config get terminal.backend\n  hermes config get skills.config --json\n"
)


def get(ctx: Context) -> int:
    key = getattr(ctx.args, "key", None)
    p = load(ctx)  # its warnings come before the usage text
    if not key:
        sys.stdout.write(_GET_USAGE)
        return 1
    key, value = _lookup(p, key)
    if value is MISSING:
        sys.stderr.write(f"Config key not set: {key}\n")
        return 1
    if not getattr(ctx.args, "raw", False) and p.redact:
        text = maskable(value)
        if text:
            value = mask_secret(text) if is_secret_key(key) and not PLACEHOLDER.match(text) else value
        else:
            value = redact_value(value, secret=is_secret_key(key))
    sys.stdout.write(format_value(value, as_json=bool(getattr(ctx.args, "json", False))) + "\n")
    sys.stdout.flush()
    if split_key(key)[0] in roots():
        known, suggestion = validate(key)
        if not known:
            sys.stderr.write(
                p.paint(
                    f"⚠ '{key}' is not a recognized config key — Hermes may not read it; the value "
                    "printed above comes from your config file.",
                    YELLOW,
                )
                + "\n"
            )
            if suggestion:
                sys.stderr.write(p.paint(f"  Did you mean: {suggestion}", YELLOW) + "\n")
    return 0


def _lookup(p: Profile, key: str) -> tuple[str, Any]:
    """The key as resolved (a per-platform display key moves under `display.platforms`) and its value.
    An environment setting reads `.env` first, then a top-level copy an older `config set` left in
    config.yaml (and says it is stale)."""
    if is_env_config_key(key):
        value = p.env_value(key.upper())
        return key, MISSING if value is None else value
    if is_env_setting_key(key):
        value = p.env_value(key.upper())
        if value is None:
            value = p.written.get(key)
            if value is not None:
                sys.stderr.write(
                    f"  (note: {key} is a stale top-level config.yaml copy; `hermes config set {key} "
                    f"<value>` moves it to .env, `hermes config unset {key}` removes it)\n"
                )
        return key, MISSING if value is None else value
    segs, legacy = display_platform_key(split_key(key))
    key = ".".join(segs)
    value = nested(p.config, segs)
    if value is MISSING and legacy is not None:
        value = nested(p.config, split_key(legacy))
    return key, value

__all__ = ["TYPE_CHECKING", "check", "get", "locations", "show", "write"]
