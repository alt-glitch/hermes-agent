"""Skills: the catalog, bundled sync into the home, the prompt index, skills_list/skill_view.

- `manifest`: the one SKILL.md frontmatter reader (`Manifest`, `ManifestError`).
- `settings`: the `skills:` config and host facts parsed once (`SkillSettings`), offer-time gates.
- `catalog`: roots, the directory walk, name resolution (`load_catalog`, `Catalog`, `SkillEntry`).
- `sync`: `ensure_bundled(home)` keeps the repo's bundled skills in step with `.bundled_manifest`.
- `index`: `render_index(...)`, the system prompt's skills block. `snapshot`: its cache of parsed
  records in `<home>/.skills_prompt_snapshot.json`, reused while each SKILL.md's stat stamp holds.
- `view`: what skill_view adds (linked files, readiness, preprocessing, `deps:`).
- `usage`: the `.usage.json` counters and the per-conversation repeat-view stub.
- `tools`: the `skills_list` and `skill_view` handlers.
- `manage`: the `skill_manage` handler (atomic `operations`, the flat replay shape) and `replay` for an
  approved staged write. `edits`: the six edits; `batch`: validation, snapshot and rollback;
  `records`: `.usage.json`, the audit ledger and `pending/skills/`; `lint`: advisory findings;
  `guard`: the agent-created scan over `guard_rules.json`.

For settings screens (rpc, cli): the catalog a host lists and switches skills in, read through the
same resolution `skill_view` uses. `sync` imports these modules already, so this costs nothing.
"""

from hermes.tools.knowledge.skills.catalog import (
    EXCLUDED_DIRS,
    SUPPORT_DIRS,
    TIER_CREATE_DIR,
    TIER_EXTERNAL,
    TIER_LOCAL,
    TIER_PROJECT,
    Ambiguous,
    Catalog,
    SkillEntry,
    SkillSetting,
    declared_settings,
    load_catalog,
)
from hermes.tools.knowledge.skills.settings import ESSENTIAL_SKILLS, SkillSettings, string_list
from hermes.tools.knowledge.skills.sync import (
    bundled_by_name,
    bundled_skills_dir,
    ensure_bundled,
    modified_bundled,
    package_files,
    read_manifest_file,
)

__all__ = [
    "ESSENTIAL_SKILLS",
    "EXCLUDED_DIRS",
    "SUPPORT_DIRS",
    "TIER_CREATE_DIR",
    "TIER_EXTERNAL",
    "TIER_LOCAL",
    "TIER_PROJECT",
    "Ambiguous",
    "Catalog",
    "SkillEntry",
    "SkillSetting",
    "SkillSettings",
    "bundled_by_name",
    "bundled_skills_dir",
    "declared_settings",
    "ensure_bundled",
    "load_catalog",
    "modified_bundled",
    "package_files",
    "read_manifest_file",
    "string_list",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "bundled",
    "curator",
    "curator_backup",
    "curator_ledger",
    "curator_library",
    "curator_purge",
    "curator_restore",
    "guard",
    "hub",
    "hub_index",
    "hub_sources",
    "index",
    "manage",
    "manifest",
    "optional",
    "preload",
    "project",
    "publish",
    "sync",
    "tools",
    "view",
]
