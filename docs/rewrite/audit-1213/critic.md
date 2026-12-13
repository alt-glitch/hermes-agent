# Critic: cross-check of the seven area audits (key `critic`), 2026-12-13

Rewrite: `/home/dev/workspaces/hermes-agent`, branch `rewrite/first-principles`, HEAD `1c755887ac`. Original: `_refs/hermes-baseline` at `770108ef16`.
I left the checkout, its 26 uncommitted files and the baseline alone. My scratch is `_refs/tmp/audit-1213/critic/`:
- `head/`: a `git archive HEAD` export of `src sdk scripts locales skills plugins pyproject.toml contracts`.
- `h.sh`: runs the HEAD export's `hermes` through `_refs/n.sh`, with `PYTHONPATH` pointed at the export.
- `homes/h1`: an empty home. `homes/h2`: a home with one dummy custom endpoint at `127.0.0.1:9`.

None of the private homes was copied. I counted 2 things in them (below); no name or value from them appears in this report.

Labels: **V** = verified (I ran it or read the code just now). **R** = reported (from a document or log; path given). **I** = inferred.

## Verdict

The seven reports are mostly accurate, and their headline numbers reproduce. I checked 12 claims; 9 held as stated. The problems:
- **Three attributions or counts are wrong:**
  - The resume refusal predates the last commit.
  - The gateway answers 23 chat commands, not 26.
  - `/branch` and `/agents` do work in the default terminal UI.
- **Several "verified" labels rest only on documents.** The main case is the main-to-rewrite upgrade bridge: it was proven once, in a modified sandbox, and is skipped at HEAD.
- **RELEASE.md is contradicted at HEAD.** It lists "Resume copied history" as verified, but the copied-home battery now refuses it in 15 of 16 cases (V code, R run).
- **Nobody owned some areas of main:**
  - security and redaction
  - CLI, gateway and terminal-UI localization
  - telemetry consent
  - Windows and macOS runtime behaviour (as opposed to packaging)
  - accessibility
  - voice mode end to end
  - egress, peer, migrate and cloud as features rather than help pages

Combined, the area reports classify 317 capability rows:

| State | Rows | Share |
|---|---:|---:|
| verified | 143 | 45% |
| built-unverified | 45 | |
| partial | 55 | |
| stubbed | 23 | |
| missing | 41 | |
| out of scope or intentionally different | 9 | |
| cannot test | 1 | |

Rows differ widely in size, and many "verified" rows are verified only against local stand-ins (fake platforms and providers). So read that as "about half the capabilities have some passing evidence", not "half done". By the operator's rule 7 (one integrated revision passing everything) the rewrite is not releasable. No revision has passed, and HEAD has not had a full run.

## 1. Spot checks (the 12 claims that matter most)

| # | Claim (report) | Result |
|---|---|---|
| 1 | 397/397 leaf commands exist, 297 have handlers, 100 only print help and exit 69 (cli_tui, ship_quality) | **Holds.** V: I reran `cli_tui/scripts/new_tree.py` against the HEAD export: `397 leaves, Counter({'handler': 291, 'no-handler': 100, 'handler-with-notbuilt-branch': 6})`, 1,238 leaf flags (main 1,233 plus 5 extra). Caveat: "has a handler" means only that the handler function body has no `NotBuilt`; helpers it calls can still refuse. |
| 2 | Stubbed commands exit 69 (cli_tui, ship_quality, agent_store, gateway) | **Holds.** V, `critic/h.sh <cmd>` on `homes/h1`: `uninstall --dry-run`, `sessions repair`, `moa list`, `doctor --fix` and `usage` each print "... is not in this build of Hermes yet." with rc=69. Piped `echo hi \| hermes` on `homes/h2` gives rc=69, "`hermes (the chat REPL) without a terminal` is not in this build". On an unconfigured home it exits 1 with the setup hint first. |
| 3 | 54 of 84 slash commands answer "not in this build" in the default UI; `/q` quits and `/compact` toggles density (cli_tui) | **Holds.** V: `git show HEAD:apps/tui/src/run/app.ts` lines 608-660: `case 'q': return this.quit(0)` and `case 'compact': ... density`. V, through the UI's own RPC path (`rpc_slash.py` against the HEAD export, client `tui`): `/compress /status /queue /undo /retry /yolo /goal /btw /rollback /bg` all NOT-BUILT; `/model` and `/help` answered. |
| 4 | `/branch` and `/agents` are unreachable in the terminal (agent_store A17) | **Wrong for both.** V: `/branch` is handled by `src/hermes/rpc/handlers/capabilities.py:428` (`_OWN = {"title","branch","model"}`); without a session it answers "/branch needs a session", not "not built". `/agents` is drawn by the OpenTUI itself (`run/app.ts:617`, `case 'agents': return this.openWork('agents')`). cli_tui's table is right. |
| 5 | The endpoint-change refusal on resume was "added by cbb551a86e, the last commit" (agent_store) | **Misattributed; substance holds.** V: `git log -S"This chat's endpoint changed"` → `9d63675eec` (2026-12-12 15:13, "sessions: keep the selected custom provider and check its destination on resume"). It is an ancestor of `35a360e64a`, so it was in the last full suite run. `cbb551a86e` changed only `RouteProblem.INVALID` to `CHANGED`, made the message user-visible, and **added a differential test asserting the refusal** (`test_original_custom_chat_can_resume_only_on_its_own_address`). So this is a deliberate, tested design: history is never sent to a different destination. It has no REASONS or DECISIONS row (V: grep). It needs an operator decision, not just a revert. R: 15 refusals in `agent_store/compat-read.out` (4 resume, 4 compaction, 4 session_search, 3 continue), PASS 534 of 554. |
| 6 | API server puts the raw model error into the reply and the `X-Hermes-Error` header, and takes `X-Hermes-Session-Id` unvalidated (gateway) | **Error leak holds; session-id risk unconfirmed.** V: `gateway/api/openai.py:236` `f"The model call failed: {error}"` and `:244` `("X-Hermes-Error", error or "error")`. The text is `str(error)` from `rpc/live/sessions.py:715` and `engine.py:202`, with no masking on this path. V: the fixes `c987a1dd7d` and `150101d42f` are not ancestors of HEAD. I found no place where HEAD builds a file path from the session id (grep). Sessions live in SQLite, so the path-escape risk main fixed probably does not apply (I). |
| 7 | 36 of 63 gateway chat commands are stubbed, 26 answer (gateway) vs 23 answer, 40 stubbed (cli_tui) | **cli_tui is right: 23 answer, 40 do not.** V: script `critic/gw_slash.py` against the HEAD export. It counts the gateway `match` arms plus the shared handlers whose host needs `GatewayHost` meets. `/retry`, `/undo`, `/usage` and `/context` have shared handlers, but they need `rewind`, `facts` or `context_breakdown`, which `GatewayHost` lacks (`gateway/inbound/slash_host.py:28-62`). So they also answer "not in this build". The gateway report counted them as working. |
| 8 | Agent sessions always get `NoProvisioner`, so Modal, Daytona, Vercel, local TTS, whisper and skill deps fail even when installed (tools_plugins) | **Holds.** V: `agent/session.py:230,286` `packages or NoProvisioner()`. None of the 8 `Session.open` / `Session.resume` callers passes `packages=`: `rpc/live/engine.py:279,379,412`, `cli/repl/conversation.py:108,118`, `cron/run.py:85`, `services/kanban/worker.py:189`, `services/curation.py:84`. `pm.Extras` is used only by the voice RPC, gateway voice delivery, setup speech and vault. |
| 9 | Ratchets: 25 slop counters and 24 type counters over baseline at HEAD (ship_quality, intent) | **Holds.** V: `cd critic/head && PYTHONPATH=src:sdk/python/src .venv/bin/python scripts/lint/py_types.py --check` → 24 rows "> baseline", rc=1. `slop.py --check` ran (by accident) on the working tree, not the export: 26 rows, rc=1. The one extra is `tests.integration: ruff 5 > baseline 4`, from the uncommitted test files, which is consistent with 25 at HEAD. |
| 10 | `monkeypatch.setattr` grew from 6 to 324 since the handoff; 862 of 862 Codex commits have no body (intent) | **Holds, with a caveat.** V: `git grep -c 'monkeypatch\.setattr'` gives 6 in 5 files at `beefe6c19f` and 324 in 107 files at HEAD. `git log beefe6c19f..HEAD`: 862 commits, 0 with a body. Caveat: about 43 of the 324 patch stdlib or third-party objects directly (`os`, `sys`, `httpx`, `Path`, ...), so "own code" is about 280, not 324. |
| 11 | Desktop: 138/138 Portal E2E and 581 main-process tests pass; 6 of 120 Portal captures match; minimize-to-tray has no control; Starmap is a stub (desktop) | **Holds (log-checked, not rerun).** R/V: `desktop/e2e-batch1.log` "49 pass / 0 fail", `e2e-batch2.log` "89 pass / 0 fail", `desktop-prop-int.log` "581 pass, 2 skip, 0 fail", `judge-compare.log` "MATCH: 12 of 250". V: `minimizeToTray` appears only in `ipc/`, the locale strings and `judge/fake-bridge.ts`, with no renderer component. `starmap/starmap-page.tsx:3` "has no graph read yet". |
| 12 | Speed: the rewrite is 2 to 6 times faster warm; `--version` 32-44 ms vs main's 190-275 ms (cli_tui, ship_quality) | **Rewrite side holds.** V, `critic/h.sh` on an empty home, 4 warm runs: `--version` 31-38 ms, `status` 175-183 ms, `sessions list` 123-126 ms, load 0.8. I did not run main: that writes into `_refs/baseline-home/installs`, as ship_quality disclosed. The two reports measured main independently and agree. The comparison is not like for like: main's `--version` runs an update check that the rewrite's skips (R ship_quality). |

Also checked:
- **Bundled skills** (tools_plugins): V `diff -rq` shows 3 lines (main's `skills/AGENTS.md` absent, 2 intended edits). Holds.
- **No release pipeline**: V, the rewrite has 0 files under `.github`; main has 57 workflows.
- **macOS dmg/zip arm64 only**: V `apps/desktop/packaging/config.ts:105-106`.
- **Unmerged gateway work**: V `git cherry`: `rw/gateway` has 15 patch-unique commits and `rw/gateway-parity` 33. The Telegram python-telegram-bot port `3720a75493` is not in HEAD.
- **Three interactive terminal UIs** (cli_tui): V. `apps/tui/scripts/build.ts:11-35` still builds `hermes-tui.js` next to `hermes-terminal.js`, and `cli/commands/tui/__init__.py:321` selects the old bundle with `HERMES_TERMINAL=0`. The Python REPL makes a third. intent says "two", which is an undercount.
- **No newer main checkout**: V. Every worktree and checkout under `_refs/tmp` whose HEAD descends from `770108ef16` is a rewrite commit: each is contained in rewrite branches (`git branch --contains`), or is a merge commit whose subject names rewrite branches. The baseline `770108ef16` holds the Portal redesign (`apps/desktop/src/app/redesign/`) and is the right reference for desktop, as desktop and intent said.
- **Gateway event hooks and `message_agent` missing**: V by grep. In the 4 private homes: 0 `HOOK.yaml` files, and 1 `config.yaml` naming an external memory provider (counts only).

## 2. Corrections to the reports

1. **agent_store, A17 and gap 3:** `/branch` and `/agents` work in the default terminal UI (spot check 4). The list of agent actions unreachable from the terminal is `/compress`, `/rollback`, `/bg` and `/btw`. `/agents` is missing from the RPC dispatcher and the classic REPL only.
2. **agent_store, gap 1:** the endpoint refusal came from `9d63675eec`, not `cbb551a86e`, and it is a deliberate, tested behaviour (spot check 5). The 11 failures of the last full run at `35a360e64a` already contained it. Several of those 6 "resume ..." CLI and RPC e2e failures are probably this change (I). `cbb551a86e` then rewrote 5 e2e files and added a test that asserts the refusal. That is a change to tests made with the behaviour it tests, and it should get the cross-review WORK_SPEC §5 asks for.
3. **gateway_models:** 23 of 63 gateway chat commands answer, not 26; 40 answer "not in this build", not 36. Add `/retry`, `/undo`, `/usage` and `/context` to the stubbed list (spot check 7).
4. **cli_tui, gap 9 ("output drift"):**
   - The 28 `config check` rows it omits are the QQ platform's settings. QQ arrives through main's unattended default plugin `qqbot`, which the rewrite intentionally does not install. That difference is recorded at `contracts/intended/REASONS.md:75` and `:107`, so it is not drift.
   - The missing provider on the `status` line is likewise a consequence of not loading old-API plugins (REASONS 103, 107).
   - So the real drift is `auth list`, `insights` costs and `prompt-size` bytes.
5. **intent:** "Two interactive terminal UIs remain" should say three: the Python REPL, the old `hermes-tui.js` bundle (still built and selectable) and the OpenTUI.
6. **intent, headline:** "tests that patch the project's own code grew from 6 to 324". About 43 of the 324 patch stdlib or third-party objects, so it is about 280 own-code patches. The trend stands.
7. **ship_quality, row 11 (upgrade bridge) "verified (R)":** this rests on one supervisor run at `35a360e64a`. That run first went 2 fail / 4 pass, then 6/6 with a modified fixture (`fixture.diff`). It is skipped in the suite and was not run at HEAD. The honest state is built-unverified at HEAD. Rows 1, 2, 8, 9 and 13 are also "verified (R)". Rows 1, 2, 8 and 9 do have script-level evidence at head (190 passed in ship_quality's rerun). Row 13 (setup wizard) has none at head: its 104 + 45 passes are from `35a360e64a`.
8. **tools_plugins, row 35 (15 desktop UI tools) "verified":** the evidence is a test docstring the auditor did not run. That is reported, not verified.
9. **desktop, "mature libraries are used throughout":** this conflicts with the same report's own finding of a home-made 326-line schema parser (`apps/desktop/ipc/schema.ts`). The summary should not say "throughout".
10. **gateway_models, quality item 1, "12 adapters":** V. 11 adapter packages construct the hand-written `Web` transport: a2a, bluebubbles, buzz, line, mattermost, ntfy, photon, signal, sms, whatsapp, whatsapp_cloud. Telegram's `bot_api.py` is a separate hand-written client. Slack, Discord, Matrix, Teams and Google Chat import only error types from `http_client.py`.
11. **agent_store, K1 (kanban, 53 verbs) "verified":** only 9 of 53 verbs are compared with main. It should be partial-verified; the count of 30 verified rows overstates.
12. **Minor number differences** (counting scope, not substance): Tern frontend 2.4k / 2.7k / 2,364 (cli_tui) vs 3,401 (ship_quality, `loc.py` scope). REPL 6,319 lines / 21 modules (cli_tui) vs 6,947 / 39 files (intent, including `display/` and `skins/`). `NotBuilt` sites 73 (cli_tui) vs 75 (intent).

## 3. Contradictions

1. **RELEASE.md vs HEAD:** RELEASE.md "User actions → Chat and history → Verified: Resume copied history". At HEAD, resume, continue, compaction and the model's session search are refused on copied history whose custom endpoint changed: 15 of 16 cases in agent_store's battery, after `9d63675eec` (V code, R run). RELEASE's measured checkpoint `4ce4e89c1d` is 594 commits old (R intent).
2. **RELEASE.md, Bots:** "confirm deletion in both shells". The Classic shell is retired, so this row is stale.
3. **agent_store vs cli_tui** on `/branch` and `/agents` in the terminal: cli_tui is right (spot check 4).
4. **gateway_models vs cli_tui** on gateway chat commands (26/36 vs 23/40): cli_tui is right (spot check 7).
5. **intent vs cli_tui** on the number of interactive UIs (2 vs 3): cli_tui is right.
6. **desktop's verdict vs its own quality list:** "mature libraries throughout" vs the home-made schema parser.
7. **tools_plugins vs gateway_models on pm wiring:** both are right but describe different paths. The gateway's voice delivery passes `pm.Extras`; agent sessions opened by the gateway (through `rpc/live/engine.py`) do not. So a gateway user's agent also cannot use Edge TTS, local whisper or the cloud terminal backends.
8. **Inventory and ledger figures vs code:**
   - `PARITY.json` lists `/api/sessions` as absent; it exists (R gateway).
   - `INVENTORY-GENERATED.md` maps "21 of 48" desktop operation groups; the desktop auditor's own mapping gives 40.
   - REASONS.md:123 says the kanban, video, x_search, a2a and discord toolsets are missing; they exist (V tools_plugins).
   - REASONS.md:61 says attachments do not reach the model (desktop thinks this is stale; I).

   None of these generated counts should be quoted to the operator.

### Claims labelled verified that rest only on documents
- ship_quality: rows 1, 2, 7 (behaviour), 8, 9, 11 and 13 are marked "verified (R)". Row 11 is the important one (correction 7).
- tools_plugins row 35 (correction 8).
- desktop: row 46 HUD/Quick Entry "verified (partly)" (the quick-entry/HUD e2e were not run; RELEASE says verified). Rows 15, 22, 23, 25, 31, 32 and 35 are correctly labelled "built-unverified (R verified)".
- gateway_models: the Nous Portal live sign-in, and the 125-row capability harness (unmerged branch). Both are labelled R, correctly.
- agent_store A3 and A16 lean on replays reported in `_refs/notes/plans/agent.md`, but their tests were rerun, so the "verified" label stands.

## 4. Capability areas of main that no report covered

Each item below was checked only briefly by me; the evidence label is given.

1. **Security and redaction.** Main has 20 `agent/redact*.py` modules (4,007 lines: phone policy, Discord, connection strings, DB URLs, vault values, partial keys, headers, credential stores, and more). The rewrite has `src/hermes/core/redact/` at 2,016 lines (V, `wc`). The property tests pass: `pytest tests/property/test_core_redact.py test_gateway_secret.py test_gateway_egress.py` gives 64 passed, 0 failed (V). They cite some main fixes (5a75ee30e4, a62cb1a61e). No differential test compares the rewrite's redaction with main's on a shared corpus (V: no `tests/differential/*redact*`). Unknown: how many of main's 20 redaction rules have a counterpart.
2. **Egress firewall** (`hermes egress`, 9 commands, all help-only) **and API-key and secret hygiene in outputs.** cli_tui counted only the help-only commands. Nobody judged whether the egress firewall feature exists. `tests/property/test_gateway_egress.py` exists (V), so some gateway egress policy is built.
3. **Localization outside the desktop.**
   - Main ships 17 CLI/gateway catalogs (`locales/*.yaml`) and 16 terminal-UI catalogs (`*.tui.yaml`). The rewrite carries the files, but they differ from main's (V `diff -q`).
   - CLI and gateway use `hermes.core.i18n` in about 25 call sites (V).
   - The OpenTUI loads no `*.tui.yaml` (V: no reference in `apps/tui/src`).
   - `hermes config set display.language` raises NotBuilt (`cli/commands/config/write.py:123-124`, V).
   - Desktop has 11 catalogs (desktop report). Main's Portal has 9 language sets.
4. **Telemetry and shared-metrics consent.**
   - desktop flagged the settings as missing.
   - In the CLI, only the classic REPL asks the consent question (`cli/repl/consent.py`), and its docstring says "This build collects and sends no metrics: recording the user's answer is the whole feature here" (V).
   - The default OpenTUI path was not checked for the question (I: probably not asked).
   - Asking "Share with Nous?" while sending nothing needs a REASONS row or an operator decision. I found none (V: grep "telemetry|shared.metrics" in REASONS.md and DECISIONS.md, 0 hits).
5. **Windows and macOS runtime behaviour** (beyond installers):
   - Main has Windows-specific modules: `hermes_dir_acl.py` (DACL repair for elevated processes), `gateway_windows*.py`, the Windows update paths and `hermes_platform`.
   - About 160 main files branch on Windows against about 38 in the rewrite (V, rough grep).
   - Only 5 rewrite test sites are Windows-gated, and none has ever run.
   - macOS launchd and keychain specifics are likewise unexercised.
6. **Accessibility.** Main's Portal has an accessibility-floor test (`apps/desktop/src/app/redesign/a11y-floor.test.ts`, HADESK-322: target sizes, labels, focus ring read from the shipped CSS). The rewrite has no counterpart test (V: no a11y file in `apps/desktop`), although its components carry about 1,236 `aria-` attributes (V). RELEASE.md's Projects worker lists "keyboard and accessibility" but records no evidence.
7. **Voice mode end to end** (wake word, push-to-talk, live voice conversation across CLI, desktop and gateway). tools covered TTS/STT vendors; desktop listed voice as built-unverified; cli_tui found voice missing from the OpenTUI. Nobody owned the cross-surface workflow or main's streaming TTS consumer.
8. **Features that cli_tui counted only as help-only commands, never judged as capabilities:**

   | Command | Commands | What it is |
   |---|---:|---|
   | `migrate` | 8 | importers from Claude Code, Codex, Cursor, OpenClaw and others |
   | `peer` | 7 | agent-to-agent peers |
   | `portal` | 5 | Nous Portal |
   | `cloud` | 3 | list, transfer, undo |
   | `proxy` | 3 | |
   | `journey` | 3 | learning and memory graph; ties to the Starmap stub |
   | `monitoring`, `verify`, `console`, `clipboard`, `webapp` | 1-2 each | |

   desktop's session import from other tools is untested (desktop row 22). Nobody checked whether these features exist anywhere else in the rewrite.
9. **Desktop "move to cloud" page:** listed in the desktop numbers as having no view (`app/pages.tsx`), but it is not a capability row. Main wires it from `app/contrib/surfaces.tsx` and `settings/backup-palette.ts` (V).
10. **Startup recovery and watchdog.** Main has `hermes_startup_watchdog.py`, `session_rescue.py` and `_early_recovery*.py`. agent_store covered the missing `sessions repair/recover`, but nobody covered start-up self-repair.
11. **Gateway Webapp and `hermes serve`** (the headless backend for desktop and remote use): raised as scope questions by gateway and cli_tui, owned by neither.
12. **Mobile app connector:** the official plugin `hermes-mobile-app-connector`, one of main's 4 default plugins. tools listed it as unported; nobody assessed the phone workflow (desktop row 53 notes "Phone presence is unsupported").

## 5. Top risks to a complete, correct v1.0

1. **Interactive commands do not work on the main surfaces.**
   - The default terminal UI answers "not in this build" for 54 of 84 slash commands.
   - The gateway answers it for 40 of 63, including `/model`, `/compress`, `/retry` and `/undo`.
   - The cause is one mechanism: `slash/dispatch.py:84-86` turns any capability a host lacks into "not built" (`hasattr(host, need)`).
   - The classic REPL has more commands than the default UI, so users get different products depending on how they launch.
   - Size: L.
2. **Existing users' first upgrade.**
   - The main-to-rewrite bridge is skipped at HEAD and was proven once, in a modified sandbox.
   - Resume of copied history is refused after an endpoint change. This is deliberate, but has no REASONS row.
   - External memory providers are not ported.
   - Old-API plugins and main's 4 default plugins do not load.
   - `sessions repair/recover` are missing.

   Each of these hits on day one, which breaks rule 5 ("existing users upgrade seamlessly"). Size: L.
3. **No shippable artifact or release path.**
   - No AppImage, dmg or MSIX has been produced.
   - No Docker image has been built at head; Nix was never evaluated.
   - macOS, Windows and signing were never run.
   - There are 0 release workflows.
   - `hermes uninstall` is a stub, and `hermes update` ignores 3 flags.
   - The operator has not said whether "CI deferred" also covers having no release pipeline.

   Size: XL.
4. **Finished work stranded off the branch, including security fixes.**
   - 48 branches hold 1,008 patch-unique commits (R ship_quality).
   - The API error masking fix, Telegram on python-telegram-bot, the 125-row gateway capability comparison, `hermes moa` and the store and kanban fix guards are all unmerged (V for the gateway ones).
   - A raw provider error, which can carry a key, still goes into API replies and headers at HEAD.

   Size: M.
5. **No integrated green revision, and checks that do not gate.**
   - The last full run (`35a360e64a`) had 11 Python, 1 desktop and 1 Electron failures.
   - HEAD is 41 commits later and has had no full run.
   - 24 type and 25 slop counters are over baseline (V), plus 16 oxlint errors.
   - About 1,700 leaked test processes are still on the host (V: `ps` shows 1,707 `hermes-req-probe` lines and 18 `gateway --ensure` lines), which skews timings and makes tests flaky.

   Size: M.
6. **Whole workflows missing with no scope decision:**
   - `/goal`, `/loop`, `/plan`, `/moa`, `/review`, `/refine`
   - LSP diagnostics (on by default in main)
   - Bot Mode's `message_agent`
   - local models on the desktop
   - Vertex and Azure Entra auth
   - Discord voice
   - gateway hooks
   - user-device execution
   - real-profile browsing
   - 25 of 28 official plugins

   Each needs "build" or "drop with a REASONS row". Silent scope cuts break rule 7. Size: XL in total.
7. **Optional packages never reach agent sessions.** This one-line wiring gap (`NoProvisioner` in all 8 session openers, spot check 8) silently disables several features in every client: cloud terminal backends, Edge and local TTS, local whisper and skill dependencies. No test catches it, because the tests inject fakes. Size: S, but it affects many features.
8. **The desktop Portal does not look like main's.**
   - 114 of 120 captures differ, and all 15 routes differ in structure.
   - Non-chat pages keep the Chats panel.
   - 62 of 74 renderer E2E files have no run at HEAD.

   The operator named Portal fidelity explicitly. Size: L.

## 6. Numbers and sources

| Number | Value | Source |
|---|---|---|
| Capability rows across the 6 area reports (intent has none) | 317. Verified 143, built-unverified 45, partial 55, stubbed 23, missing 41, out of scope 3, different 6, cannot test 1 | sum of the reports' own counts (R) |
| CLI leaves / handlers / help-only | 397 / 297 / 100 | V, spot check 1 |
| Default-UI slash commands answered | 28 of 84 (54 not built, 2 refused) | R cli_tui; V for 14 commands |
| Gateway chat commands answered | 23 of 63 | V, spot check 7 |
| Ratchet counters over baseline | py_types 24 (HEAD), slop 26 (working tree) / 25 (HEAD, R) | V |
| `monkeypatch.setattr` | 6 at handoff → 324 at HEAD (about 43 on stdlib or third-party objects) | V |
| Codex commits without a body | 862 of 862 | V |
| Copied-home read and session battery | 534 of 554 pass; 15 endpoint refusals | R `agent_store/compat-read.out` |
| Desktop tests | 138/138 E2E (12 of 74 files), 581 pass + 2 skip property/integration; judge 12 of 250 match | R logs in `audit-1213/desktop/` |
| Redaction and egress property tests | 64 passed, 0 failed | V |
| Warm timings, rewrite | `--version` 31-38 ms, `status` 175-183 ms, `sessions list` 123-126 ms (empty home) | V |
| Leaked processes on the host | 2,720 processes in total; 1,707 `hermes-req-probe` lines; 18 `gateway --ensure` | V `ps` at about 05:41 UTC |

## 7. Open questions for the operator (collected; each blocks a "build or drop" call)

1. Endpoint-change refusal on resume: keep it as a privacy guard (then record it and give one-step recovery) or restore main's behaviour?
2. Does "CI redesign deferred" also defer having any release pipeline, given that v1.0 cannot ship without one?
3. Are these in scope for v1.0: `/goal`, `/loop`, `/plan`, `/moa`, `/review`, `/refine`; LSP; external memory providers; local models; Gateway Webapp; `hermes serve`; the Codex runtime; Vertex and Entra; Discord voice; Hermes-Setup; docker-compose; `uninstall`; telemetry?
4. Should `/compact` and `/q` keep main's meanings?
5. Should red quality ratchets block integration?

## Not checked

- I reran no long suite: no desktop E2E, no differential batch, no copied-home battery. Those numbers are the area auditors' logs, which I read.
- Main's CLI timings myself: running it writes to `_refs/baseline-home/installs`.
- Whether redaction covers each of main's 20 rule families: no corpus comparison was done.
- Whether the OpenTUI asks the telemetry question.
- The contents of the 1,008 patch-unique branch commits.
- macOS, Windows and packaged artifacts (no hardware here). The accessibility floor was checked only by file search.
- The `slop.py` run used the working tree, not the HEAD export (explained in spot check 9).
- The 15 copied-home refusals: I read the auditor's output and the code, but did not rerun them.
