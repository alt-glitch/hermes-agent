"""The single-skill edits behind skill_manage: create, full rewrite, patch, write_file, remove_file, delete.

Each answers a result dict (`success` first) and changes at most one skill directory. Names resolve
through the same catalog skill_view uses (TS10: one parser, one precedence); a supporting file must
stay inside its skill after symlinks are followed (TS17); a patch whose old_string is in the file
verbatim splices new_string in byte for byte (TS05, the patch tool's matcher)."""

import contextlib
import difflib
import os
import shutil
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Any

from hermes.core.fs import atomic_write
from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.files.patch import _FUZZY, _closest
from hermes.tools.files.patch import replace as replace_text
from hermes.tools.files.write import line_ending, with_ending
from hermes.tools.knowledge.skills import guard, lint, writes
from hermes.tools.knowledge.skills import records as records
from hermes.tools.knowledge.skills.catalog import Ambiguous, iter_skill_files, load_catalog
from hermes.tools.knowledge.skills.manifest import Manifest, parse_manifest
from hermes.tools.knowledge.skills.settings import ESSENTIAL_SKILLS, SkillSettings, clip_description

MAX_NAME = 64
MAX_DESCRIPTION = 1024
MAX_CONTENT_CHARS = 100_000
MAX_FILE_BYTES = 1_048_576
SUPPORT_DIRS = ("assets", "references", "scripts", "templates")
_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789._-")
_NAME_RULE = "Use lowercase letters, numbers, hyphens, dots, and underscores."
NEEDS_OLD = ("old_string is required for 'patch' and must be the EXACT text currently in the file. Read the target "
             "file first (read_file on the skill's SKILL.md, or the file named by file_path) and copy the snippet "
             "verbatim, then retry 'patch'. Do NOT fall back to action='write_file' — that rewrites the entire file "
             "and destroys unrelated content.")
NEEDS_NEW = "new_string is required for 'patch'. Use an empty string to delete matched text."
EITHER_OR = "Pass EITHER content (full SKILL.md rewrite) OR old_string/new_string (targeted replacement), not both."
_LINT_HINT = ("The write succeeded. These are advisory authoring-convention findings (not blockers) — fix them with "
              "skill_manage(action='patch') to match Hermes skill standards.")

Result = dict[str, Any]


def refuse(message: str, **extra: Any) -> Result:
    return {"success": False, "error": message, **extra}


@dataclass(frozen=True, slots=True)
class Skills:
    """Where this call's skills live: the profile, its settings, and whether new skills are scanned."""

    settings: SkillSettings
    root: Path                         # the Hermes root that holds every profile
    profile: str
    scan: bool                         # skills.guard_agent_created
    autonomous: bool = False          # Always scan a review's own changes, including staged replays.
    owner: ProfileOwner | None = None
    batch_revisions: set[str] | None = None  # Exact bytes a later patch may build on in this batch only.

    @property
    def local(self) -> Path:
        return self.settings.local

    def find(self, name: str) -> Path | None:
        """The skill directory *name* resolves to, as skill_view resolves it. A rejected SKILL.md still
        answers to its directory name, so a broken frontmatter can be repaired in place."""
        catalog = load_catalog(self.settings)
        found = catalog.lookup(name)
        if found is not None and not isinstance(found, Ambiguous):
            return found.skill_dir
        if found is None and (bad := catalog.excluded_for(name)) is not None:
            return bad.root.path / bad.rel
        return None

    def roots(self) -> list[Path]:
        return [*self.settings.project_dirs, self.local,
                *([self.settings.create_dir] if self.settings.create_dir else []), *self.settings.external_dirs]


# --- validation ----------------------------------------------------------------------------------


def _identifier(value: str, label: str, invalid: str) -> str | None:
    if len(value) > MAX_NAME:
        return f"{label} exceeds {MAX_NAME} characters."
    ok = bool(value) and value[0] not in "._-" and set(value) <= _NAME_CHARS
    return None if ok else invalid


def name_error(name: str) -> str | None:
    if not name:
        return "Skill name is required."
    return _identifier(name, "Skill name", f"Invalid skill name '{name}'. {_NAME_RULE} Must start with a letter or "
                       "digit.")


def category_error(category: Any) -> str | None:
    if category is None or (isinstance(category, str) and not category.strip()):
        return None
    if not isinstance(category, str):
        return "Category must be a string."
    category = category.strip()
    invalid = f"Invalid category '{category}'. {_NAME_RULE} Categories must be a single directory name."
    return invalid if "/" in category or "\\" in category else _identifier(category, "Category", invalid)


def manifest_error(content: str) -> str | None:
    """The hard checks on a SKILL.md: frontmatter with name and description, and a body."""
    if not content.strip():
        return "Content cannot be empty."
    text = content.removeprefix("﻿")
    if not text.startswith("---"):
        return "SKILL.md must start with YAML frontmatter (---). See existing skills for format."
    manifest = parse_manifest(text)
    if not isinstance(manifest, Manifest):
        reason = manifest.reason
        if reason.startswith("frontmatter is not closed"):
            return "SKILL.md frontmatter is not closed. Ensure you have a closing '---' line."
        if reason.startswith("invalid YAML frontmatter: "):
            return f"YAML frontmatter parse error: {reason.removeprefix('invalid YAML frontmatter: ')}"
        if reason == "frontmatter must be a YAML mapping":
            return "Frontmatter must be a YAML mapping (key: value pairs)."
        return f"Frontmatter is not valid: {reason}."
    if text.split("\n", 1)[0].rstrip(" \t\r") != "---":
        return "SKILL.md must start with YAML frontmatter (---). See existing skills for format."
    for field in ("name", "description"):
        if field not in manifest.frontmatter:
            return f"Frontmatter must include '{field}' field."
    if len(str(manifest.frontmatter["description"])) > MAX_DESCRIPTION:
        return f"Description exceeds {MAX_DESCRIPTION} characters."
    if not manifest.body.strip():
        return "SKILL.md must have content after the frontmatter (instructions, procedures, etc.)."
    return None


def size_error(content: str, label: str = "SKILL.md") -> str | None:
    if len(content) <= MAX_CONTENT_CHARS:
        return None
    return (f"{label} content is {len(content):,} characters (limit: {MAX_CONTENT_CHARS:,}). Consider splitting into "
            "a smaller SKILL.md with supporting files in references/ or templates/.")


def description(content: str | None) -> str | None:
    manifest = parse_manifest(content or "")
    if not isinstance(manifest, Manifest) or "description" not in manifest.frontmatter:
        return None
    return str(manifest.frontmatter["description"]).strip().strip("'\"")


def _budget_error(content: str, before: str | None, limit: int) -> str | None:
    """A description this write sets must fit the index; an unchanged legacy one stays editable."""
    desc = description(content) or ""
    if len(desc) <= limit or (before is not None and desc == description(before)):
        return None
    return (f"Description is {len(desc)} chars; a skill description must fit the {limit}-char skill index (one "
            "sentence, trigger first, ends with a period, without repeating the category name). The index clips "
            "anything longer. Move detail into the skill body.")


def file_path_error(file_path: str) -> str | None:
    if not file_path:
        return "file_path is required."
    parts = PurePath(file_path).parts
    if ".." in parts:
        return "Path traversal ('..') is not allowed."
    if parts and parts[-1] == "SKILL.md" and len(parts) in (1, 2):
        return None
    if not parts or parts[0] not in SUPPORT_DIRS:
        return f"File must be under one of: {', '.join(SUPPORT_DIRS)}. Got: '{file_path}'"
    if len(parts) < 2:
        return f"Provide a file path, not just a directory. Example: '{parts[0]}/myfile.md'"
    return None


def _inside(skill_dir: Path, file_path: str) -> tuple[Path, None] | tuple[None, Result]:
    """The supporting file, refused when its real path leaves the skill's real directory (TS17)."""
    if err := file_path_error(file_path):
        return None, refuse(err)
    target = skill_dir / file_path
    real, base = Path(os.path.realpath(target)), Path(os.path.realpath(skill_dir))
    try:
        real.relative_to(base)
    except ValueError as exc:
        return None, refuse(f"Path escapes allowed directory: {exc}")
    return target, None


# --- finding the skill ---------------------------------------------------------------------------


def _elsewhere(skills: Skills, name: str) -> list[tuple[str, Path]]:
    """Other profiles holding a skill directory called *name*, to explain a wrong-profile mistake."""
    active = os.path.realpath(skills.local)
    candidates = [("default", skills.root / "skills")]
    profiles = skills.root / "profiles"
    if profiles.is_dir():
        candidates += sorted((p.name, p / "skills") for p in profiles.iterdir() if p.is_dir())
    found = []
    for profile, directory in candidates:
        if os.path.realpath(directory) == active or not directory.is_dir():
            continue
        if hit := next((md.parent for md in iter_skill_files(directory) if md.parent.name == name), None):
            found.append((profile, hit))
    return found


def not_found(skills: Skills, name: str, suffix: str = "") -> str:
    text = f"Skill '{name}' not found in active profile '{skills.profile}'."
    others = _elsewhere(skills, name)
    if len(others) == 1:
        profile, path = others[0]
        text += (f" A skill by that name exists in profile '{profile}' ({path}). To edit it, switch profiles "
                 f"(`hermes -p {profile}`) or edit the file directly (file tools / terminal).")
    elif others:
        names = ", ".join(f"'{p}'" for p, _ in others)
        text += (f" Skills by that name exist in other profiles: {names}. Switch profiles (`hermes -p <name>`) to "
                 "edit there, or edit the files directly (file tools / terminal).")
    else:
        text += " Use skills_list() to see available skills."
    return text + suffix


def _locate(skills: Skills, name: str, suffix: str = "") -> tuple[Path, None] | tuple[None, Result]:
    found = skills.find(name)
    return (found, None) if found is not None else (None, refuse(not_found(skills, name, suffix)))


# --- writing -------------------------------------------------------------------------------------


def _read(path: Path) -> str:
    return path.read_bytes().decode("utf-8", "surrogateescape").removeprefix("﻿")


def _write(skills: Skills, skill_dir: Path, target: Path, content: str) -> Result | None:
    """Review the exact bytes before autonomous publication. Foreground edits keep their whole-package scan."""
    root = skill_dir.resolve() if skills.autonomous else None
    destination = root / target.relative_to(skill_dir) if root else target
    if root and target.resolve() != destination:
        return refuse("The skill file was redirected during review.")
    try:
        if root and not stat.S_ISREG(target.lstat().st_mode):
            return refuse("A skill review may only update regular files.")
        original = target.read_bytes()
    except FileNotFoundError:
        original = None
    if target == skill_dir / "SKILL.md" and (err := _budget_error(
            content, None if original is None else original.decode("utf-8", "replace").removeprefix("﻿"),
            skills.settings.desc_limit)):
        return refuse(err)
    data = content.encode("utf-8", "surrogateescape")

    def verify() -> None:
        if skills.owner:
            skills.owner.check()
        if target.resolve() != destination:
            raise ValueError("The skill file was redirected during review.")
        if original is not None and (not stat.S_ISREG(target.lstat().st_mode) or target.read_bytes() != original):
            raise ValueError("Skill changed during review.")

    if root:
        if blocked := guard.blocked(skill_dir, guard.ReviewScan(target, original, data)):
            return refuse(blocked)
        try:
            verify()
            target.parent.mkdir(parents=True, exist_ok=True)
            verify()
            atomic_write(target, data, mode=None if original is not None else 0o644, follow_symlinks=False,
                         before_replace=verify, create_only=original is None)
        except (OSError, ValueError) as error:
            return refuse(f"Could not save the reviewed skill: {error}")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(target, data, mode=None if original is not None else 0o644)
    if skills.autonomous or not skills.scan or (blocked := guard.blocked(skill_dir)) is None:
        if skills.batch_revisions is not None:
            skills.batch_revisions.add(writes.revision(target, data))
        return None
    if original is not None:
        atomic_write(target, original)
    else:
        Path(os.path.realpath(target)).unlink(missing_ok=True)
    return refuse(blocked)


def _preview(result: Result, content: str, limit: int) -> Result:
    desc = description(content)
    if desc is not None and len(desc) > limit:
        result["system_prompt_preview"] = (f"System prompt will show: \"{clip_description(desc, limit)}\" — shorten "
                                           f"the description to {limit} chars so the index shows all of it.")
    return result


def _attach_lint(result: Result, skill_md: Path, limit: int, before: str | None = None) -> None:
    """Advisory findings; with *before*, only rules this write introduced."""
    try:
        findings = lint.lint(_read(skill_md), limit, skill_md.parent)
        if before is not None:
            standing = {f.rule for f in lint.lint(before, limit, skill_md.parent)}
            findings = [f for f in findings if f.rule not in standing]
    except OSError:
        return
    if findings:
        result["lint_warnings"] = [f.row() for f in findings]
        result["lint_hint"] = _LINT_HINT


def _clip(text: str, n: int, ellipsis: str) -> str:
    return text[:n] + (ellipsis if len(text) > n else "")


# --- the actions ---------------------------------------------------------------------------------


def _adoptable(skill_dir: Path) -> bool:
    """Only an empty real directory (a create that failed before its SKILL.md landed) is reused."""
    try:
        return not skill_dir.is_symlink() and skill_dir.is_dir() and not any(skill_dir.iterdir())
    except OSError:
        return False


def create(skills: Skills, name: str, content: str, category: str | None) -> Result:
    if err := name_error(name) or category_error(category) or manifest_error(content) or size_error(content):
        return refuse(err)
    if (existing := skills.find(name)) is not None:
        return refuse(f"A skill named '{name}' already exists at {existing}.")
    category = category.strip() if isinstance(category, str) and category.strip() else None
    skill_dir = (skills.settings.create_dir or skills.local) / (category or "") / name
    skill_dir.parent.mkdir(parents=True, exist_ok=True)
    try:
        skill_dir.mkdir()
    except FileExistsError:
        if not _adoptable(skill_dir):
            return refuse(f"Cannot create skill '{name}': {skill_dir} already exists (not an empty directory, or "
                          "unreadable). Choose another name, or move/remove that path and retry.")
    skill_md = skill_dir / "SKILL.md"
    if refused := _write(skills, skill_dir, skill_md, content):
        with contextlib.suppress(OSError):
            skill_dir.rmdir()
        return refused
    shown = skill_dir.relative_to(skills.local) if skill_dir.is_relative_to(skills.local) else skill_dir
    result: Result = {
        "success": True, "message": f"Skill '{name}' created.", "path": str(shown), "skill_md": str(skill_md),
        "_change": {"description": _change_description(content)}, **({"category": category} if category else {}),
        "hint": "To add reference files, templates, or scripts, use skill_manage(action='write_file', "
                f"name='{name}', file_path='references/example.md', file_content='...')"}
    _attach_lint(_preview(result, content, skills.settings.desc_limit), skill_md, skills.settings.desc_limit)
    return result


def _change_description(content: str) -> str:
    manifest = parse_manifest(content.removeprefix("﻿"))
    if not isinstance(manifest, Manifest):
        return ""
    return str(manifest.frontmatter.get("description", ""))[:120]


def rewrite(skills: Skills, name: str, content: str) -> Result:
    if err := manifest_error(content) or size_error(content):
        return refuse(err)
    skill_dir, refused = _locate(skills, name)
    if refused is not None or skill_dir is None:
        return refused or refuse(not_found(skills, name))
    if refused := _write(skills, skill_dir, skill_dir / "SKILL.md", content):
        return refused
    result: Result = {"success": True, "message": f"Skill '{name}' updated (full rewrite).", "path": str(skill_dir),
                      "_change": {"description": _change_description(content)}}
    return _preview(result, content, skills.settings.desc_limit)


def _replaced(content: str, old: str, new: str, replace_all: bool) -> tuple[str, int] | str:
    """(new content, replacements) through the patch tool's matcher, or the error with its hint. An
    exact match is a verbatim splice (TS05); a loose match takes the file's line ending."""
    updated, err, strategy = replace_text(content, old, new, replace_all)
    if err is not None or updated is None or strategy is None:
        err = err or "Could not find a match for old_string in the file"
        if err.startswith("Could not find") and (hint := _closest(old, content)):
            err += "\n\nDid you mean one of these sections?\n" + hint
        return err
    if strategy != "exact" and (ending := line_ending(content)):
        updated = with_ending(updated, ending)
    if not replace_all:
        return updated, 1
    return updated, content.count(old) if strategy == "exact" else len(dict(_FUZZY)[strategy](content, old))


def preview(skills: Skills, action: str, name: str, operation: Mapping[str, Any],
            staged: dict[tuple[str, str], str]) -> str:
    """Compare each planned edit with the version the preceding operations would leave."""
    if action == "delete":
        return f"delete skill '{name}'"
    rewrite = action == "edit" or (action == "patch" and operation.get("content"))
    label = "SKILL.md" if rewrite or action == "create" else str(operation.get("file_path") or "SKILL.md")
    if err := file_path_error(label):
        return f"(operation would fail: {err})"
    key = name, Path(label).as_posix()
    if action == "create":
        staged[key] = str(operation.get("content") or "")
        return staged[key]
    if action == "remove_file":
        staged[key] = ""
        return f"remove file: {label} from skill '{name}'"
    current = staged.get(key)
    if current is None:
        folder = skills.find(name)
        if folder is None:
            return "(operation would fail: skill not found)"
        target, refusal = _inside(folder, label)
        if refusal or target is None:
            return "(operation would fail: invalid file path)"
        try:
            info = target.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return "(cannot preview a linked or special file)"
            current = target.read_bytes().decode("utf-8-sig", errors="replace")
        except FileNotFoundError:
            current = ""
    if action == "patch" and not rewrite:
        changed = _replaced(current, str(operation["old_string"]), str(operation["new_string"]),
                            bool(operation.get("replace_all")))
        if isinstance(changed, str):
            return f"(patch would fail: {changed})"
        updated = changed[0]
    else:
        updated = str(operation.get("content" if rewrite else "file_content") or "")
    staged[key] = updated
    lines = difflib.unified_diff(current.splitlines(), updated.splitlines(), f"a/{label}", f"b/{label}", lineterm="")
    return "\n".join(lines) or "(no textual change)"


def patch(skills: Skills, name: str, old: str, new: str, file_path: str | None, replace_all: bool) -> Result:
    if not old:
        return refuse(NEEDS_OLD)
    skill_dir, refused = _locate(skills, name)
    if refused is not None or skill_dir is None:
        return refused or refuse(not_found(skills, name))
    label = file_path or "SKILL.md"
    target: Path | None = skill_dir / "SKILL.md"
    if file_path:
        target, refused = _inside(skill_dir, file_path)
        if refused is not None or target is None:
            return refused or refuse("file_path is required.")
    if not target.exists():
        return refuse(f"File not found: {target.relative_to(skill_dir)}")
    content = _read(target)
    changed = _replaced(content, old, new, replace_all)
    if isinstance(changed, str):
        return refuse(changed, file_preview=_clip(content, 500, "..."))
    updated, count = changed
    if err := size_error(updated, label):
        return refuse(err)
    if not file_path and (err := manifest_error(updated)):
        return refuse(f"Patch would break SKILL.md structure: {err}")
    if refused := _write(skills, skill_dir, target, updated):
        return refused
    result: Result = {"success": True,
                      "message": f"Patched {label} in skill '{name}' ({count} replacement{'s' if count > 1 else ''}).",
                      "_change": {"old": _clip(old, 200, "…"), "new": _clip(new, 200, "…")}}
    if not file_path:
        _attach_lint(result, target, skills.settings.desc_limit, before=content)
    return result


def write_file(skills: Skills, name: str, file_path: str, file_content: str | None) -> Result:
    if err := file_path_error(file_path):
        return refuse(err)
    if file_content is None:
        return refuse("file_content is required.")
    if (size := len(file_content.encode("utf-8", "surrogateescape"))) > MAX_FILE_BYTES:
        return refuse(f"File content is {size:,} bytes (limit: {MAX_FILE_BYTES:,} bytes / 1 MiB). Consider splitting "
                      "into smaller files.")
    if err := size_error(file_content, file_path):
        return refuse(err)
    skill_dir, refused = _locate(skills, name, " Create it first with action='create'.")
    if refused is not None or skill_dir is None:
        return refused or refuse(not_found(skills, name))
    target, refused = _inside(skill_dir, file_path)
    if refused is not None or target is None:
        return refused or refuse("file_path is required.")
    if refused := _write(skills, skill_dir, target, file_content):
        return refused
    result: Result = {"success": True, "message": f"File '{file_path}' written to skill '{name}'.",
                      "path": str(target)}
    if file_path.startswith("references/") and (skill_dir / "SKILL.md").exists():
        _attach_lint(result, skill_dir / "SKILL.md", skills.settings.desc_limit)
    return result


def _rmdir_empty(directory: Path, stop: Path) -> None:
    if directory != stop and directory.is_dir() and not any(directory.iterdir()):
        directory.rmdir()


def remove_file(skills: Skills, name: str, file_path: str) -> Result:
    if err := file_path_error(file_path):
        return refuse(err)
    skill_dir, refused = _locate(skills, name)
    if refused is not None or skill_dir is None:
        return refused or refuse(not_found(skills, name))
    target, refused = _inside(skill_dir, file_path)
    if refused is not None or target is None:
        return refused or refuse("file_path is required.")
    if not target.exists():
        present = sorted(str(f.relative_to(skill_dir)) for d in SUPPORT_DIRS if (skill_dir / d).exists()
                         for f in (skill_dir / d).rglob("*") if f.is_file())
        return refuse(f"File '{file_path}' not found in skill '{name}'.", available_files=present or None)
    target.unlink()
    _rmdir_empty(target.parent, skill_dir)
    return {"success": True, "message": f"File '{file_path}' removed from skill '{name}'."}


def _pinned(skills: Skills, name: str) -> str | None:
    """Essential and pinned skills are never deleted; an unreadable sidecar lets the delete through."""
    if name in ESSENTIAL_SKILLS:
        return (f"Skill '{name}' is essential to Hermes (the agent's own operating manual referenced by the system "
                "prompt) and cannot be deleted. Patches and edits are still allowed.")
    try:
        pinned = records.flag(skills.local, name, "pinned")
    except (OSError, ValueError):
        pinned = False
    if not pinned:
        return None
    return (f"Skill '{name}' is pinned and cannot be deleted by skill_manage. Ask the user to run `hermes curator "
            f"unpin {name}` if they want to delete it. Patches and edits are allowed on pinned skills; only deletion "
            "is blocked.")


def _real_roots(skills: Skills) -> list[Path]:
    return [Path(os.path.realpath(r)) for r in skills.roots()]


def _unsafe(skills: Skills, skill_dir: Path) -> str | None:
    """The last check before a recursive delete: a real directory strictly inside a skills root."""
    if skill_dir.is_symlink():
        return (f"Refusing to delete '{skill_dir}': the skill directory is a symlink/junction. Remove the link target "
                "manually if intended.")
    real = Path(os.path.realpath(skill_dir))
    for root in _real_roots(skills):
        if real == root:
            return (f"Refusing to delete '{skill_dir}': resolves to the skills root itself, which would remove every "
                    "installed skill.")
        if real.is_relative_to(root):
            return None
    return f"Refusing to delete '{skill_dir}': path does not resolve inside any known skills root."


def delete(skills: Skills, name: str, absorbed_into: Any) -> Result:
    skill_dir, refused = _locate(skills, name)
    if refused is not None or skill_dir is None:
        return refused or refuse(not_found(skills, name))
    if err := _pinned(skills, name):
        return refuse(err)
    absorbed = absorbed_into.strip() if isinstance(absorbed_into, str) else ""
    if absorbed == name:
        return refuse(f"absorbed_into='{absorbed}' cannot equal the skill being deleted.")
    if absorbed and skills.find(absorbed) is None:
        return refuse(f"absorbed_into='{absorbed}' does not exist. Create or patch the umbrella skill first, then "
                      "retry the delete.")
    if err := _unsafe(skills, skill_dir):
        return refuse(err)
    real = Path(os.path.realpath(skill_dir))
    root = next((r for r in _real_roots(skills) if real.is_relative_to(r)), skills.local)
    shutil.rmtree(skill_dir)
    _rmdir_empty(Path(os.path.realpath(skill_dir.parent)), root)
    note = f" Content absorbed into '{absorbed}'." if absorbed else ""
    return {"success": True, "message": f"Skill '{name}' deleted.{note}"}

