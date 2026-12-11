"""Skills: the catalog, bundled sync into the home, the prompt index, skills_list/skill_view.

- `_manifest`: the one SKILL.md frontmatter reader (`Manifest`, `ManifestError`).
- `_settings`: the `skills:` config and host facts parsed once (`SkillSettings`), offer-time gates.
- `_catalog`: roots, the directory walk, name resolution (`load_catalog`, `Catalog`, `SkillEntry`).
- `sync`: `ensure_bundled(home)` keeps the repo's bundled skills in step with `.bundled_manifest`.
- `index`: `render_index(...)`, the system prompt's skills block. `_snapshot`: its cache of parsed
  records in `<home>/.skills_prompt_snapshot.json`, reused while each SKILL.md's stat stamp holds.
- `view`: what skill_view adds (linked files, readiness, preprocessing, `deps:`).
- `_usage`: the `.usage.json` counters and the per-conversation repeat-view stub.
- `tools`: the `skills_list` and `skill_view` handlers.
- `manage`: the `skill_manage` handler (atomic `operations`, the flat replay shape) and `replay` for an
  approved staged write. `_edit`: the six edits; `_batch`: validation, snapshot and rollback;
  `_records`: `.usage.json`, the audit ledger and `pending/skills/`; `_lint`: advisory findings;
  `_guard`: the agent-created scan over `guard_rules.json`.

For settings screens (rpc, cli): the catalog a host lists and switches skills in, read through the
same resolution `skill_view` uses. `sync` imports these modules already, so this costs nothing.
"""

from hermes.tools.skills._catalog import TIER_LOCAL, Ambiguous, Catalog, SkillEntry, load_catalog
from hermes.tools.skills._settings import ESSENTIAL_SKILLS, SkillSettings, string_list

__all__ = [
    "ESSENTIAL_SKILLS", "TIER_LOCAL", "Ambiguous", "Catalog", "SkillEntry", "SkillSettings", "load_catalog",
    "string_list",
]
