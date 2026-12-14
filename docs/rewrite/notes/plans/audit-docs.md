# audit-docs: AUDIT.md and `just audit` for auditing the rewrite from a fresh clone

Worktree `/home/dev/workspaces/_refs/wt2/audit-docs`, branch `rw/audit-docs` (from rewrite/first-principles ce4cc541d0).
Scratch `/home/dev/workspaces/_refs/tmp/audit-docs/`.

## Merge points
- **MP1 `ed588bd1e0`** (rw/audit-docs; contains rewrite/first-principles 16912e0521). Supersedes the 7510452421
  entry. Checks at ed588bd1e0: _refs/checks.sh ALL CLEAN (ty, ruff, boundaries, patterns, slop 0 rose, type counts
  0, just typecheck/lint/fmt-check exit 0; tmp/audit-docs/checks-mp1.txt); `just audit` every gated line ok incl.
  formal 15/15 (tmp/audit-docs/audit-mp1.txt).
  Fresh-clone proof (sandbox: _refs, the main checkout and ~/.hermes hidden): literal AUDIT.md steps on a clone of
  7510452421, uv sync / just install / jar curl / just audit rc=0 (literal-final.out). main-setup.sh: 3 min cold.
  Without main: tests/differential + host-path files, 0 failures after f13cf3de15 (all comparisons skip with
  reasons). With --main and no extras, 36 extras files + slash + session_rows (run-y, TMPDIR=/tmp): 536 passed,
  189 skipped with reasons, 3 main-home errors (fixed after: skip naming SDK sites), 8 differ (computer_use in the
  rewrite's banner only; handed to plans/slash.md). TS: desktop 608/0, tui 196/0 with DESKTOP_TEST_TMP and
  HERMES_TUI_JUDGE_ROOT.
  Host (work machine) with host main, every edited differential file (run-host): 410 passed, 0 skipped,
  10 failed; rerun alone via n.sh: 7 pass, 3 test_services_setup cases differ "9/11 vs 8/11 tool categories" =
  venv extras (main checkout .venv 235 packages passes, --all-extras worktree venv 518 fails; no src diff vs base
  16912e0521; the edit there is a skipif that is false on this host). REPL slash cases on host hit the
  main-store/runtime/facts.json race (own_store) in all runs.
  Not run: a full suite in the sandbox (queue busy), Electron E2E.
  For the lead: formal/run.sh no longer defaults to _refs/_tools java and jar: set JAVA and TLA2TOOLS (COMMON.md
  form) or put the jar at .tools/tla2tools.jar.

## Task (from the lead, 2026-12-14)
1. [x] AUDIT.md at the repo root: what the rewrite is (GOAL.md paragraph); where the truth lives (code, tests,
   contracts, formal) and reading order (GOAL.md; contracts/intended/REASONS.md; docs/rewrite/notes/SPEC-v1.md;
   docs/rewrite/notes/harness-ledger.md; docs/rewrite/audit-1213 and harness-1213; docs/rewrite/notes/plans;
   decisions.tsv and DECISIONS.md); which root documents are stale and why (audit-1213/intent.md: WORK_SPEC,
   RELEASE, ARCHITECTURE, DECISIONS); exactly how to run every check from a fresh clone.
2. [x] `just audit` + scripts/audit/run.sh: ty, ruff (project selects), boundaries, patterns, slop --check,
   py_types --check, just typecheck/lint/fmt-check, formal/run.sh; prints how to run the full suite and the parity
   ledger. Port _refs/checks.sh with no path outside the repo.
3. [x] Comparison tests vs main: document env vars (HERMES_MAIN, HERMES_BASELINE, others) and how to set them for a
   checkout of main at 770108ef16; tests needing them skip cleanly with a clear reason when unset.
4. [x] Prove it: clone to scratch, follow AUDIT.md literally (uv sync, just install, just audit) with _refs hidden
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
- 09:50 650e385deb..65f62e62a1: --python 3.14.9 (sandbox uv picked 3.14.10: test_cli_version differs on the patch);
  env.sh gives main's tool store when HERMES_MAIN is prepared (sandbox context/oneshot differed by 34 tokens: ours
  named system python3 3.12 in the prompt); ts-types info line; TS tests need DESKTOP_TEST_TMP and
  HERMES_TUI_JUDGE_ROOT on another machine (608/0, 196/0 with them). Base problems (one line each): tern 24/1
  ("a low disk reminder stays in the dock", same on host); just check stops at `types` (desktop-main lintDisable
  32 > 20, tui filesOver800 1 > 0); contract check MATCH 484 of 497.
- Literal AUDIT.md run in sandbox clone2 (650e385deb): uv sync, just install, curl jar, just audit -> all ok once
  Java is on PATH (without Java: formal NOT RUN, exit 1, as designed).
- 10:05 smoke against sandbox-provisioned main (env.sh fix, clone2 on 3.14.9): context_files, context, oneshot,
  cli_version: 72 passed, nothing left running. accbeca33f/f3af500ed5 AUDIT.md polish + operator-prompts pointer.
  a0383b18e8 merged rewrite/first-principles 51fcf3f27c: every path AUDIT.md names now exists (notes scrub landed).
- Running: no-main sandbox run of tests/differential + host-path files (nomain-diff.out); small shards run for the
  parity ledger command (run-small).
- 10:20 no-main sandbox run of tests/differential + host-path files (472 skipped): failures fixed in f13cf3de15:
  slash (8) and session_rows (6) lacked requires_main; metrics_consent/telemetry read main's schema from this
  host (now contracts/telemetry/, byte-identical); test_stock_cli_surface needs cua-driver (now from
  HERMES_RUNTIME_DIR, skip naming it). main-setup.sh writes HERMES_RUNTIME_DIR. ad879ebb06: main-setup.sh +x
  (fresh clone got Permission denied).
- Host with host main, edited files: 29 passed, 10 failed, all from a host race (main-store/runtime/facts.json
  briefly missing while another process converts the store; FileNotFoundError in own_store) + 1 OSError EINVAL
  in telemetry rejected-oneshot; rerunning --lf (host-edited2.out).

## From integration (W0, 2026-12-14 ~12:15 UTC): landed in batch 11
rewrite/first-principles = 271bfe5017 (pushed) holds your merge point/candidate. Merge it before your next merge
point. Fixes at the merge: terminal's harness-33 TUI test entries carry core's per-input `held` (818d07597b);
tokens' imports/REASONS combined with core's; desktop's new @xterm/addon-serialize needs `pnpm install`. Full run
12 (queued) covers it. Integration is frozen until the item-5 set at 271bfe5017 ends (except item-5 fixes).
