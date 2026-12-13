# Brief: desktop-v1-feat2 (helper of W4)

Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

You are a helper of workstream W4 (desktop parity with main's Portal redesign). Build missing desktop features end to end:
user action -> renderer state -> typed wire method (packages/wire, generated from src/hermes/rpc/methods.py by
`python -m hermes.rpc.typescript`) -> backend service -> persistence -> events -> rendered state -> survives a restart.

Repos
- main (read-only): /home/dev/workspaces/_refs/hermes-baseline (commit 770108ef16). Desktop at apps/desktop/src, gateway
  methods in tui_gateway/, plugins/.
- Make your worktree with `/home/dev/workspaces/_refs/mkwt.sh desktop-v1-feat2` -> /home/dev/workspaces/_refs/wt2/desktop-v1-feat2
  on branch rw/desktop-v1-feat2. Then merge rw/desktop-v1 into it first (`git merge rw/desktop-v1`), it carries the latest desktop.
- JS deps are pnpm: `pnpm install --frozen-lockfile --offline --store-dir /home/dev/workspaces/_refs/tmp/pnpm-store/v11`
  (runtime binaries under /home/dev/workspaces/_refs/baseline-runtime), then
  `ELECTRON_CACHE=/home/dev/workspaces/_refs/tmp/cache/electron node apps/desktop/node_modules/electron/install.js`. NEVER `bun install`.
- Your checklist: /home/dev/workspaces/_refs/notes/plans/desktop-v1-feat2.md (create it; it is your memory).

Features, in order (each: read main's code AND its git fix history first, write the fix-derived edge cases into the checklist,
each edge case gets a test):
1. Vault (12 ops; rewrite has vault.add/list/remove/update): lock, unlock, unlock_prompt, sources, source.set, preview.fill,
   code, save_login. main: tui_gateway vault methods, apps/desktop/src/app/settings/vault*, preview vault picker.
2. Billing (11 ops; rewrite has billing.state): auto_reload, charge, charge_status, keep_going_on_credits, step_up,
   step_up.verification, subscription.state/preview/change/resume. main: apps/desktop/src/app/settings/billing/**.
   Network calls go to Nous endpoints: test against a local stand-in server, never the real service; never use the
   operator's Nous login or OpenRouter key.
3. Pets (17 ops; rewrite has pets.list/read/select/studio): generate (+progress, status, cancel), hatch (+progress), disable,
   export, remove, rename, scale, thumb, gallery, info.meta, pet.changed event.
4. Session YOLO: main lib/yolo-session.ts, tui_gateway/methods_config_set.py _set_yolo, hermes_cli/cli_session_mixin.py
   _toggle_yolo/_restore_session_yolo. Session-scoped flag persisted on the session row and restored on resume; draft arms it
   for create.yolo; global scope flips approvals.mode off<->manual; HERMES_YOLO_MODE frozen -> "locked" not "off";
   `/yolo` slash (src/hermes/slash/dispatch.py has it not built); desktop palette row "Toggle yolo" (apps/desktop/src/commands/table.ts
   yolo.toggle, currently disabled) shows live on/off and runs; status-bar zap when active (main PortalStatusBar).

Rules (the whole bar):
- Reuse main's markup, Tailwind classes, design tokens, copy (apps/desktop/locales) and libraries. Do not carry main's
  coupled stores; keep the rewrite's typed wire and stores. No hand-rolled replacement for a mature library.
- Never weaken an assertion, raise a baseline, add a lint suppression, or delete a hard comparison.
- Tests: Python integration tests on real files (tests/integration), differential tests against main where main can run
  (tests/differential, see existing ones), renderer property tests (apps/desktop/src/tests/property), renderer E2E in the real
  app against the real backend (apps/desktop/src/tests/e2e, world.ts harness), main-process tests where the main process changes.
- Checks before you finish: `just typecheck`, `just lint`, `just fmt-check`, scripts/checks.sh for Python you touched.
- Local commits only; every commit message has a body (what changed, why, main behaviour/commit preserved). Stage paths by
  name. Never git stash/reset/rebase/checkout -- <path>/clean/add -A. Never push.
- Never read or write /home/dev/.hermes. HERMES_HOME must be a fresh dir under /home/dev/workspaces/_refs/tmp/.
- At most 6 processes of your own. The disk is shared and nearly full: E2E worlds stay under DESKTOP_UI_TEST_TMP; point it
  at /home/dev/workspaces/_refs/tmp/desktop-v1-feat2/e2e and clear it between runs.
- Do not start helper agents of your own.
- Do not touch apps/desktop/src/shell/portal/**, composer/**, menus/model-*, ui/page/** beyond what a feature needs
  (W4's lead is porting those); if a feature needs a change there, keep it small and say so in your report.

Report at the end: commits, features done with their tests, edge cases covered, what is left.
