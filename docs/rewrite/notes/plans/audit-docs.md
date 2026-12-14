# audit-docs: AUDIT.md and `just audit` for auditing the rewrite from a fresh clone

Worktree `/home/dev/workspaces/_refs/wt2/audit-docs`, branch `rw/audit-docs` (from rewrite/first-principles ce4cc541d0).
Scratch `/home/dev/workspaces/_refs/tmp/audit-docs/`.

## Merge points
(none yet)

## Task (from the lead, 2026-12-14)
1. [ ] AUDIT.md at the repo root: what the rewrite is (GOAL.md paragraph); where the truth lives (code, tests,
   contracts, formal) and reading order (GOAL.md; contracts/intended/REASONS.md; docs/rewrite/notes/SPEC-v1.md;
   docs/rewrite/notes/harness-ledger.md; docs/rewrite/audit-1213 and harness-1213; docs/rewrite/notes/plans;
   decisions.tsv and DECISIONS.md); which root documents are stale and why (audit-1213/intent.md: WORK_SPEC,
   RELEASE, ARCHITECTURE, DECISIONS); exactly how to run every check from a fresh clone.
2. [ ] `just audit` + scripts/audit/run.sh: ty, ruff (project selects), boundaries, patterns, slop --check,
   py_types --check, just typecheck/lint/fmt-check, formal/run.sh; prints how to run the full suite and the parity
   ledger. Port _refs/checks.sh with no path outside the repo.
3. [ ] Comparison tests vs main: document env vars (HERMES_MAIN, HERMES_BASELINE, others) and how to set them for a
   checkout of main at 770108ef16; tests needing them skip cleanly with a clear reason when unset.
4. [ ] Prove it: clone to scratch, follow AUDIT.md literally (uv sync, just install, just audit) with _refs hidden
   (bwrap --tmpfs over _refs), fix every failing step; note network / tools a fresh machine lacks.

## Notes
- docs/rewrite/notes/harness-ledger.md, docs/rewrite/harness-1213/, docs/rewrite/decisions.tsv are not on the
  integration branch yet: the integration worker runs _refs/tmp/sanitize-notes.py before every push (integration.md,
  "one branch holds everything", 09:25). AUDIT.md names those paths; root decisions.tsv exists already.
- Stale-doc claims of intent.md rechecked at ce4cc541d0: ARCHITECTURE.md:22,29,53-57; DECISIONS.md:103-104,131,138;
  RELEASE.md:3 (checkpoint 4ce4e89c1d); WORK_SPEC.md:9,113; decisions.tsv last row 2026-12-11.

## Progress (2026-12-14 ~09:45 UTC)
- 6f2b8d3e41 tooling: scripts/audit/{run.sh,env.sh,main-setup.sh}, `just audit`, shards.py sets HERMES_MAIN_BSH/BIN
  from --main, formal/run.sh defaults to java on PATH + .tools/tla2tools.jar, .gitignore /.tools/.
- b3d39a25cb AUDIT.md draft.
- Sandbox: _refs/tmp/audit-docs/sandbox.sh (bwrap: _refs and the main checkout hidden and read-only, ~/.hermes
  masked, uv cache bound warm). In it: uv sync --frozen --all-extras --group dev (plain `uv sync` installs no dev
  tools: default-groups = []), just install (builds node-pty: needs make/g++; fetches Electron), all static checks ok.
- TLA: v1.7.4 jar fails (-noGenerateSpecTE unknown); v1.8.0 rolling (sha a44d1d01... on 12-14) passes all 15.
- main-setup.sh in sandbox with cold caches: 3 min, provisions main via its setup-hermes.sh; hermes_cli imports.
- Contract check at HEAD: MATCH 484 of 497 (13 differ) -> reported only.
- Running: sandbox full suite without main (queued, results _refs/tmp/audit-docs/run-nomain-1); smoke comparisons
  against sandbox main.
