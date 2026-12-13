"""What skill_view returns besides SKILL.md itself: linked files, one linked file, readiness
(required env vars and credential files), template and inline-shell preprocessing, `deps:`.
"""

import json
import logging
import re
from collections.abc import Iterator, Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from hermes.core.config.env import NAME, EnvFile, write_denied
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.fs import read_regular_bytes
from hermes.core.paths import is_within
from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.exec.environment import grant
from hermes.tools.exec.grants import permitted
from hermes.tools.knowledge.skills import hub
from hermes.tools.knowledge.skills.hub_sources import relative_path
from hermes.tools.knowledge.skills.settings import SkillSettings
from hermes.tools.knowledge.skills.writes import document
from hermes.tools.questions.types import Secret, SecretReply
from hermes.tools.registry.types import Provisioner, ToolContext
from pm import InstallError

logger = logging.getLogger(__name__)

SUPPORT_DIRS = ("references", "templates", "assets", "scripts")
_SKILL_FILE_EXTS = {".md", ".py", ".yaml", ".yml", ".json", ".tex", ".sh"}
INJECTION_PATTERNS = (
    "ignore previous instructions", "ignore all previous", "you are now", "disregard your",
    "forget your instructions", "new instructions:", "system prompt:", "<system>", "]]>")
# (support dir, globs, recursive, files only): the order is the linked_files key order.
_LINKED = (
    ("references", ("*.md",), False, False),
    ("templates", ("*.md", "*.py", "*.yaml", "*.yml", "*.json", "*.tex", "*.sh"), True, False),
    ("assets", ("*",), True, True),
    ("scripts", ("*.py", "*.sh", "*.bash", "*.js", "*.ts", "*.rb"), False, False))
_TEMPLATE = re.compile(r"\$\{(HERMES_SKILL_DIR|HERMES_SESSION_ID)\}")
_INLINE_SHELL = re.compile(r"!`([^`\n]+)`")
_INLINE_SHELL_MAX = 4000
_REMOTE_BACKENDS = frozenset({"docker", "modal", "ssh", "daytona", "vercel_sandbox"})
# Surfaces whose user sits at this host and can be prompted for a secret.
_LOCAL_SURFACES = frozenset({"cli", "tui", "desktop", "acp", ""})


def dumps(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def fail(error: str, **extra: Any) -> str:
    return dumps({"success": False, "error": error, **extra})


def read_text(path: Path, reviewed: set[str] | None = None) -> str:
    """utf-8-sig with replacement: a user's SKILL.md may carry a BOM or stray bytes, and the result
    must not depend on the host locale."""
    if reviewed is not None:
        text, revision = document(path, errors="replace")
        reviewed.add(revision)
    else:
        text = read_regular_bytes(path).decode("utf-8-sig", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def lookup_path_error(name: object) -> str | None:
    """Error when *name* could escape the roots it is joined onto (a drive path too: its ``:`` would
    read as a plugin namespace)."""
    if not isinstance(name, str):
        return "Skill name must be a string."
    candidate = name.strip()
    win = PureWindowsPath(candidate)
    if PurePosixPath(candidate).is_absolute() or win.is_absolute() or win.drive:
        return "Skill name must be a relative path within the skills directory."
    if ".." in Path(candidate).parts:
        return "Skill name cannot contain '..' path traversal components."
    return None


def linked_files(skill_dir: Path) -> dict[str, list[str]]:
    files: dict[str, list[str]] = {}
    for sub, globs, recursive, files_only in _LINKED:
        base = skill_dir / sub
        found = [f.relative_to(skill_dir).as_posix() for g in globs if base.exists()
                 for f in (base.rglob(g) if recursive else base.glob(g)) if not files_only or f.is_file()]
        if found:
            files[sub] = found
    return files


def _available_files(skill_dir: Path) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for f in skill_dir.rglob("*"):
        if not f.is_file() or f.name == "SKILL.md":
            continue
        rel = f.relative_to(skill_dir).as_posix()
        top = rel.split("/", 1)[0] if "/" in rel else None
        if top in SUPPORT_DIRS or f.suffix in _SKILL_FILE_EXTS:
            groups.setdefault(top if top in SUPPORT_DIRS else "other", []).append(rel)
    return {k: groups[k] for k in (*SUPPORT_DIRS, "other") if k in groups}


def serve_file(skill_dir: Path, file_path: str, label: str, reviewed: set[str] | None = None) -> str:
    """One linked file of a skill, contained in its directory."""
    hint = {"hint": "Use a relative path within the skill directory"}
    if ".." in Path(file_path).parts:
        return fail("Path traversal ('..') is not allowed.", **hint)
    target = skill_dir / file_path
    if not is_within(target, skill_dir):
        try:
            shown = f"'{target.resolve()}' is not in the subpath of '{skill_dir.resolve()}'"
        except (OSError, ValueError) as exc:
            shown = str(exc)
        return fail(f"Path escapes allowed directory: {shown}", **hint)
    if not target.is_file():  # a bare directory takes the not-found branch too
        return fail(f"File '{file_path}' not found in skill '{label}'.", available_files=_available_files(skill_dir),
                    hint="Use one of the available file paths listed above")
    try:
        content = read_text(target, reviewed)
    except UnicodeDecodeError:
        return dumps({"success": True, "name": label, "file": file_path, "is_binary": True,
                      "content": f"[Binary file: {target.name}, size: {target.stat().st_size} bytes]"})
    return dumps({"success": True, "name": label, "file": file_path, "content": content,
                  "file_type": target.suffix})


def required_env_vars(frontmatter: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The secrets a skill declares, one row per valid variable name, the first declaration of a
    name winning. Declarations come from `required_environment_variables`, then
    `setup.collect_secrets`, then the older `prerequisites.env_vars` list."""
    setup = frontmatter.get("setup")
    setup = setup if isinstance(setup, dict) else {}
    rows: dict[str, dict[str, Any]] = {}
    for declared in _secret_declarations(frontmatter, setup):
        name = str(declared.get("name") or declared.get("env_var") or "").strip()
        if name and name not in rows and NAME.fullmatch(name):
            rows[name] = _secret_row(name, declared, _text_or_none(setup.get("help")))
    return list(rows.values())


def _secret_declarations(frontmatter: Mapping[str, Any], setup: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    for item in _mappings_or_list(frontmatter.get("required_environment_variables")):
        if isinstance(item, str):
            yield {"name": item}
        elif isinstance(item, dict):
            yield item
    for item in _mappings_or_list(setup.get("collect_secrets")):
        if isinstance(item, dict):  # `provider_url` doubles as the help text
            yield {"name": item.get("env_var"), "prompt": item.get("prompt"),
                   "url": str(item.get("provider_url") or item.get("url") or "").strip() or None}
    prerequisites = frontmatter.get("prerequisites")
    older = (prerequisites.get("env_vars") if isinstance(prerequisites, dict) else None) or []
    for value in [older] if isinstance(older, str) else older:
        if str(value).strip():
            yield {"name": str(value)}


def _secret_row(name: str, declared: Mapping[str, Any], setup_help: str | None) -> dict[str, Any]:
    row: dict[str, Any] = {"name": name, "prompt": str(declared.get("prompt") or f"Enter value for {name}").strip()}
    if help_text := _text_or_none(declared.get("help") or declared.get("provider_url") or declared.get("url")
                                  or setup_help):
        row["help"] = help_text
    if required_for := _text_or_none(declared.get("required_for")):
        row["required_for"] = required_for
    if declared.get("optional"):
        row["optional"] = True
    return row


def _mappings_or_list(raw: Any) -> list[Any]:
    """A YAML field that may hold one mapping or a list of them."""
    return [raw] if isinstance(raw, dict) else raw if isinstance(raw, list) else []


def _text_or_none(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _env_present(name: str, dotenv: EnvFile | None, environ: Mapping[str, str]) -> bool:
    """The profile's ``.env`` wins (an empty value there means unset); else the process scope."""
    value = dotenv.get(name) if dotenv is not None else None
    return bool(value) if value is not None else bool(environ.get(name))


def _missing_credential_files(raw: Any, home: Path) -> list[str]:
    """Credential files a skill names relative to the home: those not present (or outside it)."""
    missing = []
    for entry in raw if isinstance(raw, list) else []:
        entry = (entry.get("path") or entry.get("name") or "") if isinstance(entry, dict) else entry
        rel = entry.strip() if isinstance(entry, str) else ""
        if rel and (Path(rel).is_absolute() or not is_within(home / rel, home) or not (home / rel).is_file()):
            missing.append(rel)
    return missing


def _read_env(store: ConfigStore) -> EnvFile | None:
    try:
        return store.env()
    except Unreadable:
        return None


def _capture(ctx: ToolContext, store: ConfigStore, required: list[dict[str, Any]]) -> None:
    """Ask only through the local secret overlay. No lock spans the human input."""
    if ctx.ask is None:
        return
    for entry in required:
        if ctx.cancel.is_set:
            break
        name = entry["name"]
        if write_denied(name):
            continue
        prompt = "\n".join(filter(None, (entry["prompt"], entry.get("help"))))
        reply = ctx.ask(Secret(name, prompt))
        if not isinstance(reply, SecretReply) or not reply.value or ctx.cancel.is_set:
            continue
        try:
            if _save_missing(store, name, reply.value):
                ctx.progress(f"  ✓ Stored secret in {ctx.home.path}/.env as {name}")
        except (OSError, ValueError, Unreadable):
            logger.warning("Could not save the skill setting %s", name)


def _save_missing(store: ConfigStore, name: str, value: str) -> bool:
    """Another session may have supplied this setting while the prompt was open."""
    def save(env: EnvFile) -> bool:
        if env.get(name):
            return False
        env.set(name, value)
        return bool(env.get(name))

    return store.update_env(save)


def _grant(ctx: ToolContext, required: list[dict[str, Any]], dotenv: EnvFile | None) -> list[str]:
    """Only the declared names in this profile, only for this conversation."""
    if not required or dotenv is None or ctx.cancel.is_set:
        return []

    available = [e["name"] for e in required if _env_present(e["name"], dotenv, ctx.environ)]
    accepted = permitted(available, ctx.config)
    # A manifest alone cannot grant access to arbitrary variables inherited
    # from the host. Explicit terminal grants handle those separately.
    values = dotenv.resolve(ctx.environ)
    grant(ctx.state, {name: values[name] for name in accepted if values.get(name) and "\0" not in values[name]})
    return [name for name in available if name not in accepted]


def readiness(frontmatter: Mapping[str, Any], settings: SkillSettings, ctx: ToolContext) -> tuple[dict, dict]:
    """Return the skill's readiness after any interactive setup. Only names go to the model."""
    platform = ctx.platform
    required = required_env_vars(frontmatter)
    store = ConfigStore(settings.home)
    dotenv = _read_env(store)
    needed = [e for e in required if not e.get("optional") and not _env_present(e["name"], dotenv, settings.environ)]
    prompt = (bool(needed) and dotenv is not None and ctx.ask is not None
              and platform in {"cli", "tui", "desktop"} and not ctx.oneshot)
    if prompt:
        _capture(ctx, store, needed)
        dotenv = _read_env(store)
    remaining = [e["name"] for e in needed if not _env_present(e["name"], dotenv, settings.environ)]
    missing_files = _missing_credential_files(frontmatter.get("required_credential_files", []), settings.home)
    setup_needed = bool(remaining) or bool(missing_files)
    fields = {
        "required_environment_variables": required, "required_commands": [],
        "missing_required_environment_variables": remaining, "missing_credential_files": missing_files,
        "missing_required_commands": [], "setup_needed": setup_needed, "setup_skipped": prompt and bool(remaining),
        "readiness_status": "setup_needed" if setup_needed else "available"}
    extras: dict[str, Any] = {}
    setup_help = next((e["help"] for e in required if e.get("help")), None)
    if setup_help:
        extras["setup_help"] = setup_help
    interactive = settings.environ.get("HERMES_INTERACTIVE", "").strip().lower() in {"1", "true", "yes", "on"}
    if remaining and platform not in _LOCAL_SURFACES and not interactive:
        extras["gateway_setup_hint"] = (
            "Secure secret entry is not available. Load this skill in the local CLI to be prompted, "
            f"or add the key to {settings.home}/.env manually.")
    if refused := _grant(ctx, required, dotenv):
        extras["env_passthrough_refused"] = (
            f"{', '.join(refused)} is a Hermes-managed credential and is never passed to the "
            "terminal or execute_code; commands in this skill that need it will not see it.")
    if setup_needed:
        missing = [f"env ${n}" for n in remaining] + [f"file {p}" for p in missing_files]
        note = f"Setup needed before using this skill: missing {', '.join(missing)}."
        note = f"{note} {setup_help}" if setup_help else note
        backend = str(settings.environ.get("TERMINAL_ENV", "local")).strip().lower() or "local"
        if backend in _REMOTE_BACKENDS:
            note += (f" {backend.upper()}-backed skills need these requirements available inside the remote "
                     "environment as well.")
        extras["setup_note"] = note
    return fields, extras


def _elide(text: str, limit: int) -> str:
    """The context compressor's elision marker, so a copied cut is recognizable everywhere."""
    if len(text) <= limit:
        return text

    def marker(omitted: int, total: int) -> str:
        return (f"⟪HERMES-CONTEXT-COMPRESSION: {omitted:,} of {total:,} chars omitted here by Hermes's "
                "context compressor.⟫")
    head = limit - len(marker(len(text), len(text)))
    if head <= 0:
        return marker(len(text), len(text))
    kept = text[:head].rstrip()
    return kept + marker(len(text) - len(kept), len(text))


def _shell_snippet(command: str, cwd: Path, timeout: int, environ: Mapping[str, str]) -> str:
    """What a `!`cmd`` snippet becomes: its stdout (else its stderr), elided, or a bracketed note
    when it did not run or printed nothing while failing."""
    from hermes.tools.exec import child_environ, run_text

    try:
        code, stdout, stderr, late = run_text(["bash", "-c", command], cwd=str(cwd), env=child_environ(environ),
                                              timeout=max(1, int(timeout)), merge=False)
    except FileNotFoundError:
        return "[inline-shell error: bash not found]"
    except OSError as exc:
        return f"[inline-shell error: {exc}]"
    if late:
        return f"[inline-shell timeout after {timeout}s: {command}]"
    printed = next((text for text in (stdout.rstrip("\n"), stderr.rstrip("\n")) if text), "")
    if not printed and code != 0:
        # Indistinguishable from an empty answer unless said: the command most likely never ran.
        return f"[inline-shell exit {code} with no output: {command}]"
    return _elide(printed, _INLINE_SHELL_MAX)


def _community_hub_skill(skill_dir: Path, skills_root: Path) -> bool:
    """Check the installation owning a nested document, including external and linked skills.
    An absent lock means no hub installs. Unreadable provenance leaves snippets literal."""
    try:
        targets = {skill_dir, skill_dir.resolve(), (skill_dir / "SKILL.md").resolve().parent}
        roots = {skills_root, skills_root.resolve()}
        roots.update(root for target in targets for root in target.parents if root.name == "skills")
        for root in roots:
            if not any(target.is_relative_to(root) for target in targets):
                continue
            for entry in hub.installed(root).values():
                if entry.get("trust_level") == "community":
                    folder = root / relative_path(entry.get("install_path"))
                    if any(target.is_relative_to(folder) or target.is_relative_to(folder.resolve())
                           for target in targets):
                        return True
    except (OSError, ValueError, RuntimeError):
        return True
    return False


def preprocess(content: str, skill_dir: Path, ctx: ToolContext, settings: SkillSettings) -> str:
    """Expand template variables, then inline shell for explicitly enabled and trusted sources."""
    if settings.template_vars:
        values = {"HERMES_SKILL_DIR": str(skill_dir), "HERMES_SESSION_ID": ctx.session_id or None}
        content = _TEMPLATE.sub(lambda m: values[m.group(1)] or m.group(0), content)
    if not settings.inline_shell or "!`" not in content:
        return content

    owner = ctx.state.profile_owner or ProfileOwner.bind(ctx.home.path)

    def refusal() -> str | None:
        ctx.cancel.check()
        if ctx.state.profile_owner is None:
            return owner.problem()
        ctx.check_profile()
        return None

    def expand(match: re.Match[str]) -> str:
        if _community_hub_skill(skill_dir, settings.local):
            return match.group(0)
        command = match.group(1).strip()
        if not command:
            return ""
        if reason := refusal():
            return f"[inline-shell refused: {reason}]"
        result = _shell_snippet(command, skill_dir, settings.inline_shell_timeout, settings.environ)
        if reason := refusal():
            return f"[inline-shell refused: {reason}]"
        return result

    return _INLINE_SHELL.sub(expand, content)


def ensure_deps(declared: Any, packages: Provisioner) -> str | None:
    """Loading a skill is its activation: ensure each ``deps:`` package now. A failure never blocks
    the skill; the note carries the remedy."""
    declared = [declared] if isinstance(declared, str) else declared
    if not isinstance(declared, list) or not declared:
        return None
    failed = []
    for dep in [str(d).strip() for d in declared if str(d).strip()]:
        try:
            packages.ensure_tool(dep)
        except (InstallError, OSError) as exc:  # a provisioning failure becomes the note, never a failed view
            failed.append(f"{dep}: {exc}")
    if not failed:
        return None
    return ("Tool dependencies could not be installed — " + "; ".join(failed)
            + ". Run `hermes pm install " + " ".join(str(d) for d in declared) + "` and reload.")


def warn_if_suspicious(name: str, skill_md: Path, content: str, roots: list[Path]) -> None:
    """Log (never block) a SKILL.md outside every root or one with prompt-injection phrases."""
    warnings = []
    if not any(is_within(skill_md, r) for r in roots):
        warnings.append(f"skill file is outside the trusted skills directories: {skill_md}")
    if any(p in content.lower() for p in INJECTION_PATTERNS):
        warnings.append("skill content contains patterns that may indicate prompt injection")
    if warnings:
        logger.warning("Skill security warning for '%s': %s", name, "; ".join(warnings))
