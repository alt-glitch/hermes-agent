"""Skills: the catalog, bundled sync into the home, the prompt index, skills_list/skill_view.

- `_manifest`: the one SKILL.md frontmatter reader (`Manifest`, `ManifestError`).
- `_settings`: the `skills:` config and host facts parsed once (`SkillSettings`), offer-time gates.
- `_catalog`: roots, the directory walk, name resolution (`load_catalog`, `Catalog`, `SkillEntry`).
- `sync`: `ensure_bundled(home)` keeps the repo's bundled skills in step with `.bundled_manifest`.
- `index`: `render_index(...)`, the system prompt's skills block.
- `view`: what skill_view adds (linked files, readiness, preprocessing, `deps:`).
- `_usage`: the `.usage.json` counters and the per-conversation repeat-view stub.
- `tools`: the `skills_list` and `skill_view` handlers.
"""

from hermes.tools.skills._catalog import (
    EXCLUDED_DIRS,
    SUPPORT_DIRS,
    TIER_CREATE_DIR,
    TIER_EXTERNAL,
    Catalog,
    SkillEntry,
    load_catalog,
)
from hermes.tools.skills._settings import SkillSettings
from hermes.tools.skills.sync import (
    bundled_by_name,
    bundled_skills_dir,
    ensure_bundled,
    modified_bundled,
    package_files,
    read_manifest_file,
)

__all__ = [
    "EXCLUDED_DIRS", "SUPPORT_DIRS", "TIER_CREATE_DIR", "TIER_EXTERNAL", "Catalog", "SkillEntry", "SkillSettings",
    "bundled_by_name", "bundled_skills_dir", "ensure_bundled", "load_catalog", "modified_bundled", "package_files",
    "read_manifest_file",
]
