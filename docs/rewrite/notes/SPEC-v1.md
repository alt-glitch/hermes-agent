# Hermes v1.0: the work that has to land

Written 2026-12-13 by the overall lead (Claude) from the operator's 88 prompts and 12 messages to the Codex
supervisor (ledger: `_refs/tmp/audit-1213/intent.md`, 82 rows), and from a read-only audit of HEAD `1c755887ac` by
seven auditors and a critic (`_refs/tmp/audit-1213/{desktop,cli_tui,gateway_models,tools_plugins,agent_store,
ship_quality,critic}.md`). The repo's `GOAL.md` states the goal well and stays the goal. This file is the work list.
Every claim below carries the audit's evidence in those reports; recheck before acting on any of it.

## 1. The goal, in one paragraph

Rebuild Hermes as the codebase an excellent team would write today, knowing everything the original (`main`,
frozen at `770108ef16` in `_refs/hermes-baseline`) taught: every in-scope feature present and working 1-to-1 for an
existing user with their existing `~/.hermes`, one coherent product across desktop, terminal, gateway and plugins,
and code that a strong maintainer, human or agent, would be glad to inherit and would copy the patterns of.

## 2. The rules (operator's, in force)

1. **Full parity, equal weight.** Every in-scope capability must work. No area compensates for another. Sequencing
   is free; completeness is not. ("I don't want weighted parity on each specific feature.")
2. **Intent first.** For each subsystem, recover what must exist and why from `main`'s code, tests, user surface and
   git history (log, -S/-G, blame, fix commits), then design the clean version. The parity inventory is a discovery
   aid, not the definition of done.
3. **Clean, idiomatic code is part of the product.** Reference repos (`_refs/repos`, `_refs/REFS.md`) are templates.
   Use the library `main` uses for the same job unless the reason it is there is dumb. Never hand-write a protocol, a
   parser of outside input, an editor, a highlighter, a markdown/math renderer or a terminal. Dependency count and
   line count are not goals.
4. **The patterns that must not exist** (operator's slop list, `_refs/notes/operator-slop-list.md`): imports inside
   functions as a start-up trick or cycle dodge; module paths in strings; module `__getattr__` lazy roots; untyped
   `dict[str, Any]`/`Mapping` travelling inward and checked by `isinstance` far from the boundary; strings or regex
   standing in for types (notice text, error classes matched by message, status strings); capabilities probed with
   `hasattr`; broad excepts that swallow; threads and tasks with no owner; module-level mutable state; environment
   reads above the kernel; duplicated implementations of one behaviour; tests that patch the project's own code;
   sleeps in tests.
5. **Existing users keep working.** Their homes, sessions, config, credentials, profiles and workflows survive the
   upgrade; `main` can still open a home the rewrite wrote. Internals, the wire protocol, the plugin SDK (clean break
   with working ports) and the terminal UI may change.
6. **Prove it.** Differential comparison with `main` for anything with an observable output; property tests mined
   from `main`'s fix history; real integration and E2E tests; formal models for critical state machines. No new
   implementation-coupled unit tests. Per subsystem pass: five real `main` fix commits replayed (the old behaviour
   re-introduced, a test goes red), branch coverage reported against 75%, three shuffled single-process runs with no
   failures and no leaks. Reproduce before fixing. Never weaken an assertion, raise a baseline or delete a hard
   comparison to get green. Counts are smells, not scores.
7. **Finish.** Implementation, integration, verification, packaging, release readiness. Never silently cut scope or
   call partial work done.

**Out of scope or changed by the operator:** Classic desktop (Portal is the only layout; Classic users' data and
preferences migrate), the web dashboard (but the desktop's use of its REST features is in), encrypted Matrix rooms,
documentation overhaul, CI redesign, ACP (frozen as built), the per-file optional-skills count (`hermes skills
install` stays in), 100x speed and half the LOC (aspirations), the 60/25/15 split (withdrawn).

## 3. Where it stands at HEAD `1c755887ac` (audit, 2026-12-13)

| Area | Works and is evidenced | What blocks parity |
|---|---|---|
| Agent core, store, compat | 1,427 tests pass, 1,113 against `main`; 15/15 formal models as expected; `main` reopens a home the rewrite wrote | Resume/continue/compaction refused after a custom-endpoint change (9d63675eec, no REASONS row; 15 of 16 copied-home session cases); /goal /loop /plan /review /refine /moa missing; 12 of 25 `sessions` verbs unbuilt |
| Tools | 68/68 tools, 49/49 toolsets; 408 differential cases pass, 0 fail; skills byte-equal | Every agent session gets `NoProvisioner` (agent/session.py:230,286): cloud terminal backends, local/Edge TTS, local whisper, skill deps fail even when installed; LSP diagnostics tier, Bot Mode `message_agent`, user-device execution missing; real-profile browsing stubbed; MCP still hand-written (4,971 lines; the SDK swap `rw/tools` ea2a4be3af never landed) |
| Plugins and SDK | API 1 exists; 4 ports | 25 of 28 official plugins and the 4 default plugins unported; 8 memory providers unported; catalog refuses all entries; 13 hook events vs 51 hooks; about 11 of 36 registration kinds; 3 of 4 backend families never bound; plugin dependency install stubbed |
| Gateway and models | 25/25 platforms have adapters, 37/37 providers; 1,236 tests pass, 388 against `main` | 40 of 63 chat commands say "not in this build" (/model, /compress, /retry, /undo...); finished work stranded on `rw/gateway` and `rw/gateway-parity` (python-telegram-bot, API error masking, a 125-row capability comparison); raw provider error leaks into replies and the `X-Hermes-Error` header (api/openai.py:236,244); 11 adapters on a hand-written `http.client`; 21 API routes, gateway event hooks, Discord voice, Telegram depth (webhooks, albums, stickers), Vertex and Entra auth missing |
| Command line | 397/397 leaves and 1,233/1,233 flags exist; 297 have handlers; 13 of 24 everyday commands byte-equal to `main` on a copied home, 2 to 6x faster | 100 leaves only print help and exit 69 (secrets 13, sessions maintenance 12, egress 9, migrate 8, peer 7, lsp 6, gateway 5, portal 5, send, usage, debug share, uninstall, serve); doctor `--fix`/`--live` missing; about 30 conditional NotBuilt refusals |
| Terminal UI | OpenTUI opens on bare `hermes`, fast; 125/125 tests | 54 of 84 slash commands "not in this build"; `/compact` and `/q` mean different things from `main`; three interactive UIs still ship (OpenTUI, Python REPL 6.9k lines, old Ink bundle); piped `hermes` exits 69 instead of the line fallback; no voice, skins, `!cmd`, in-session search, help overlay, localization; designs for process and delegation views only partly live |
| Desktop (Portal) | 138/138 Portal E2E and 581 property/integration tests at HEAD (12 of 74 E2E files run); 40 of 48 backend groups have a counterpart | Looks unlike `main`: 6 of 120 Portal captures match, all 15 routes differ in structure, non-chat pages keep the Chats panel; local models missing; bots advanced features missing (13 vs 47 methods); MCP, vault, billing, pets, voice and toolset panels partial; Starmap stub; tray has no control; onboarding differs; 47 dead Classic branches, 47 swallowed errors, a home-made 326-line schema parser |
| Shipping | Script-level tests pass (190) | No AppImage, dmg or MSIX ever produced; Docker not rebuilt; Nix never evaluated; macOS, Windows, signing never run; `hermes uninstall` stubbed; `hermes update` ignores 3 flags, no pre-update backup; desktop auto-update partial; upgrade bridge from `main` unproven at HEAD; Hermes-Setup installer and docker-compose missing |
| Integration and checks | Last full run (35a360e64a, 41 commits before HEAD): 7,219 pass, 11 fail, 23 skip; Electron 524 pass, 1 fail | No integrated revision is green; 25 slop and 24 type counters over baseline and not gating; 16 oxlint errors; 48 local branches hold 1,008 patch-unique commits not in HEAD; 26 uncommitted files in the main checkout (one workstream broken); about 2,000 leaked test processes; tests patching own code grew 6 to about 280; 862 Codex commits have no message body; only 56 of 183 REASONS rows cite a `main` commit |

## 4. Workstreams

Each workstream names what must land, what proves it, and where to start. Sizes: S < a day of one agent, M a few
days, L a week, XL more.

### W0. Integration first (M) — before any new feature

- Triage the 26 uncommitted files in the main checkout: land the three drafts whose tests pass (TUI routes, Termux
  staging, inline skills) after review; fix or set aside the broken group-room-files draft (`test_store_room_files`:
  `AttributeError RoomFile`).
- Triage the 48 unmerged branches (`git branch --no-merged HEAD`, patch-unique commits via `git cherry`): land what
  is finished and still right, in this order: `rw/gateway-parity` and `rw/gateway` (API error masking, session-id
  validation, python-telegram-bot, the capability comparison), `rw/tools` ea2a4be3af (MCP on the `mcp` SDK; conflicts
  with the typed transcript: resolve to one design), `rw/core-store` (store and kanban fix guards),
  `rw/agent-replay2` (compaction fix tests), `rw/services-model` (moa and cloud model setups). Record each branch as
  landed, superseded (by what) or dropped (why) in a table in this file's companion `_refs/notes/BRANCHES.md`.
- Kill the leaked test processes; find what leaks them and fix the cause (a test that leaves a process is a failure).
- Decide the endpoint-change refusal by `main`: `main` resumes; restore that, or write the REASONS row and get the
  operator's yes.
- One integrated green revision: full Python suite with `--main`, desktop unit/property/integration, all 74 renderer
  and 15 main-process E2E files, terminal UI tests, formal models, `just check` with TypeScript, the copied-home
  battery. Ratchets green by fixing causes, then gating every merge.

### W1. Commands work on every surface (L)

- Replace the `hasattr(host, need)` capability probe in `slash/dispatch.py:84-86` with typed host capabilities, so a
  missing capability is a type error, not a "not built" reply. Then build the handlers behind the 54 terminal and 40
  gateway slash commands (/model, /compress, /status, /usage, /config, /context, /undo, /retry, /queue, /yolo,
  /approvals, /tools, /mcp, /cron, /version, /personality, /background, /btw, /goal, /mute, /topic, /branch,
  /rollback...), shared by desktop, terminal and gateway. Fix `/compact` and `/q` to mean what they mean in `main`.
- Agent workflows: /goal (standing goals), /loop, /plan, /review, /refine, /moa and `hermes moa`.
- Proof: one comparison per command against `main`'s REPL and gateway output.

### W2. The `hermes` command complete (L)

- The 100 help-only leaves, grouped by feature: secrets (1Password, Bitwarden sources), sessions maintenance
  (repair, recover, discard, adopt, browse, repair-*, refresh-prompts, optimize-storage, set-journal-mode,
  retitle-skills), egress firewall, migrate (8 importers), peer, lsp, gateway service, portal, send, usage, debug
  share, uninstall, serve, cloud, proxy, journey, monitoring and the rest. `profile install|update|info`.
- doctor `--fix` and `--live`; the conditional NotBuilt refusals (73 sites in 34 files).
- Output drift on built commands (auth list, insights costs, prompt-size).
- Proof: differential per leaf; the ledger row reads proven.

### W3. One terminal UI (L)

- Everything the Python REPL and the old Ink TUI do, in OpenTUI: the flags it drops (-q, --image, --query-file,
  --safe-mode, --api-key, --base-url, --reasoning, --resume/--continue/--worktree with -z), voice, skins, `!cmd`,
  search within a session, help overlay, `/new` confirm, the 18 Ink-only commands, localization (main's 16 TUI
  catalogs). Piped and non-terminal launches use the line fallback.
- The views the operator named, live from the core's values: process panel, delegation tree (three levels), session
  switcher, tool and turn states; each clearly better than `main`'s, measured.
- Then delete the Python REPL, prompt_toolkit and the old Ink bundle, each with a REASONS row. One interactive UI.
- Proof: OpenTUI-vs-`main` comparisons for every slash command and view (today the comparisons drive the old REPL).

### W4. Desktop Portal at parity (XL)

- Visual and structural fidelity to `main`'s Portal (`main`'s `apps/desktop/src/app/redesign`, its Portal
  components, `apps/desktop/docs/images/redesign-*`, goldens in `contracts/desktop/golden/routes-portal`): all 15
  routes structure-equal, non-chat pages full width beside the rail, Hermes Market catalogue layout, onboarding.
  Reuse `main`'s clean markup, Tailwind classes and libraries; do not re-derive the look by hand.
- Missing and partial features: local models (hardware probe, catalogue, downloads, runtime); bots and group chats
  (sections, remote seats, role changes, relay: 13 vs 47 methods); MCP (8 of 17 ops), vault (4/12), billing (1/11),
  pets (4/17), voice (7/17), toolset panels (terminal backend, computer use); Starmap (needs a graph read on the
  wire); minimize-to-tray control; move-to-cloud page; telemetry settings (operator decision); a11y floor test; SSH
  host install (operator decision).
- Structure: delete the 47 dead Classic branches; replace the 47 swallowed promise errors with handled outcomes;
  replace `ipc/schema.ts` with the validation library `main` uses; error kinds as types, not string lists.
- Proof: every renderer and main-process E2E file on the integrated revision; the judge's Portal captures
  structure-equal; Electron against copied real homes.

### W5. Gateway and models (L)

- Land the stranded gateway work (W0). Move the 11 `http.client` adapters and the Telegram client onto the libraries
  `main` uses (aiohttp, httpx, python-telegram-bot).
- Telegram depth (webhook mode, albums, stickers, location, animations, DM topics, handoff threads, clarify buttons);
  Discord voice channels; gateway event hooks (`HOOK.yaml`); the 21 missing HTTP API routes (run approval, clarify,
  steer, resolve-unknown, cron jobs API, `/api/cron/fire`, `/v1/capabilities`, `/v1/skills`, `/v1/toolsets`,
  `/api/model/options`, room-member grants); Vertex service-account and Azure Entra keyless auth; the Codex
  app-server runtime.
- Proof: the platform capability comparison over every (platform, capability) row.

### W6. Tools, plugins and SDK (XL)

- `NoProvisioner` (S, broad): every session opener passes the package provisioner; a test that would have caught it.
- MCP on the `mcp` SDK (W0). LSP diagnostics tier and `hermes lsp`. Bot Mode `message_agent` (fan-out, wait-reply,
  chain gate, receipts). User-device execution. Real-profile browsing; browser close-profile and export-signins.
  Skills hub sources (ClawHub, LobeHub...) and `skills publish`.
- Plugins: port the 25 official plugins, the 4 default plugins and the 8 memory providers onto API 1; extend API 1 to
  cover `main`'s hooks and registration kinds that ports need (provider kinds: image, video, web, TTS, STT); bind or
  refuse the backend families; plugin dependency install; diagnose an incompatible installed plugin and tell its
  author how to migrate. disk-cleanup and security-guidance bundled plugins.

### W7. Agent, store and existing users (M)

- Sessions maintenance verbs (with W2); a cron job's session refuses ordinary messages as `main` does; read commands
  never write into the home (config good copies, kanban.db backup, installs stamp).
- First upgrade of a real user: the upgrade bridge from a `main` install proven on the integrated revision; start-up
  self-repair (`main`'s startup watchdog, session rescue, early recovery); memory providers and old plugins diagnosed.
- Redaction: a differential corpus against `main`'s 20 redaction modules.
- Replay guards for kanban and profiles; refresh the three replays that no longer bite.

- Found by the migrate slice (2026-12-13): setup's "Coming from another agent?" step (`services/migrate/agents.py`
  is ready for it); the NeMo Relay runtime and relay migration inside `hermes update` (`services/migrate/relay.py`
  can be reused); the egress section in `/status` and `hermes status` (main's `egress_status_section`).

### W8. Shipping (XL, partly unverifiable here)

- Produce real artifacts on this host: AppImage and deb, the Docker image from HEAD, a Nix evaluation (install nix in
  user space if needed). The packaged clean-install test runs, not skips.
- `hermes update` complete (the three ignored flags, pre-update backup, fleet and Windows paths) and `hermes
  uninstall`; desktop auto-update parity (non-AppImage Linux, mac x64 target, update and rollback matrix).
- Hermes-Setup GUI installer and docker-compose (in scope unless the operator says otherwise).
- macOS and Windows: build what can be built here, keep `main`'s platform code paths (DACL repair, launchd,
  keychain, Windows gateway paths), and list every check that needs hardware or signing as unverified.
- Release and publishing pipeline: operator decision (see 6).

### W9. Checks that cannot be gamed (cross-cutting, S to M)

- Fix the checks' blind spots the audit found: `config_read` matches by receiver name (renaming `config` to
  `settings` hides it: 215 uncounted reads); allow-lists are not ratcheted; narrow silent swallows uncounted;
  parsed-but-unread flags undetected; no check for tests patching own code, hand-written protocols, or `hasattr`
  capability probes.
- Replace the about 280 own-code monkeypatches with behaviour tests at a real boundary.
- Commits carry a body: what changed, why, the `main` commit or behaviour it preserves. REASONS rows cite `main`.
- Fix stale governing docs: DECISIONS P1/P2 and sections 6-7, ARCHITECTURE's stdlib-only core, `decisions.tsv`
  (frozen at the handoff), and RESUME-1710's line "TUI and CI matter least", which misstates the operator (they
  care less about CI, and asked for a TUI that clearly beats the old one on every view).

## 5. How the work runs

- **Few agents.** The overall lead (Claude, in the operator's session) orchestrates, integrates, verifies and
  reports. Three or four long-running worker agents at a time, each owning a workstream in its own worktree
  (`_refs/mkwt.sh NAME`), each with a checklist file at `_refs/notes/plans/<name>.md` it keeps current. Small review
  pairs only where a second read is worth it. No large fan-outs. The operator wants their usage to last.
- **Order.** W0 first (one agent). Then, in parallel: W1+W3 (commands and terminal), W4 (desktop), W5+W6 (gateway,
  tools, plugins), rotating into W2, W7 and W8 as those close. W9 rides along: each workstream fixes the checks it
  touches.
- **Merging.** A worker records a merge point when a slice is green by `_refs/checks.sh` (Python and TypeScript)
  plus its own suites. The lead merges, reruns the affected suites on the integrated revision, and keeps a full run
  at least daily. A red integrated revision stops new merges until fixed.
- **Reporting to the operator.** Progress by user capability, not inventory rows: what a user can now do that they
  could not, per area; the open gaps per area going down; test results on one named revision; decisions made and
  the references studied. Numbers with sources; no single overall percentage.

## 6. The operator's decisions (2026-12-13)

1. **SSH host install and update from the desktop: in scope.** Build it as `main` has it; remove REASONS row 143.
2. **Telemetry: match `main`.** Collect what `main` intentionally collects (the same events and fields, the same
   consent prompts on the REPL/terminal and desktop, the same opt-out and settings), sent where `main` sends it.
   Things have moved, so the mapping from `main`'s collection points to the rewrite's will not be one-to-one: map each
   of `main`'s events to the place in the rewrite where the same user-visible thing happens, and list any event with
   no counterpart. Never send more than `main` does.
3. **Release and publishing pipeline: deferred** with the CI redesign. v1.0 must still build its artifacts locally
   (W8); channels, feeds and GitHub releases wait.
4. **Resume after a custom-endpoint change: match `main`** (it resumes). Remove the refusal from 9d63675eec.
5. **docker-compose: out of v1.0 for now, handed off later** to a small agent once the rest exists (spec below). The
   Hermes-Setup GUI installer stays in scope (W8).

6. **Mobile app pairing: in v1.0** (operator, 13:00): the mobile connector's routes are served from the gateway's HTTP
   server.

7. **LSP diagnostics: out of v1.0** (operator, 13:20): the post-write LSP diagnostics tier and the 6 `hermes lsp`
   commands are not built; a REASONS row records it.
8. **Advanced bot features: in v1.0** (operator, 13:20): Bot Mode's `message_agent` (fan-out, wait-reply, chain gate,
   receipts) and the desktop's group features (sections, remote seats, role changes, relay; main has 47 methods).

9. **Official plugins in v1.0** (operator, 13:40): the tools (ElevenLabs music, ElevenLabs sound effects, Google Meet,
   Camofox, Bubblewrap), advanced delegation, the Google Gemini provider, the mobile app connector. **Left out:** the chat
   platforms Feishu/Lark, QQ Bot, Weixin, X Chat and the Teams meeting pipeline; MCP server mode; agent-importers (so
   `hermes migrate <agent>` installs nothing it can run: it must say so plainly); hermes-security; Snyk; Langfuse; the
   creative tools (Blender, Meshy, TouchDesigner, rea); the desktop add-ons (accent picker, Memory Wiki). Each left-out
   plugin gets one REASONS row; a profile that had one enabled is told plainly, not silently degraded.

10. **External memory providers: left out of v1.0** (operator, 13:50: "leave the memory plugins -- all of them"):
    honcho, mem0, hindsight, supermemory, openviking, retaindb, holographic. A profile configured for one falls back
    to built-in memory and is told so plainly at start-up and in status (9 of the operator's 14 test profiles are
    affected). The ByteRover port already built stays unless the operator asks for it gone.

11. **Codex app-server runtime: left out of v1.0** (operator, 14:10).

**Standing rule for everything left out (operator, 14:10):** "make sure that the proper structures around it are
still there and that things fail and degrade gracefully". For every out-of-scope item (the list above, plus the
dashboard, Classic desktop, encrypted Matrix, LSP, ACP frozen):
- **The structure stays.** The place it would plug into exists and is typed: the plugin kind, provider row, platform
  slot, runtime interface, command row or config key, so building it later is adding an implementation, not
  redesigning. Do not delete the seam to save lines.
- **It degrades gracefully.** A user, config or profile that asks for it gets one plain message saying it is not
  available in this version and what happens instead (falls back to built-in memory, the command does nothing, the
  plugin stays disabled); never a crash, a traceback, a hang, silent data loss or a silent different behaviour. Data
  that belongs to it (settings, stored state) is preserved untouched, so `main` or a later version can use it.
- **It is proven.** One test per item: configure it as `main` would, run the user action, assert the plain message,
  the fallback, a clean exit and the data left intact. One REASONS row per item.

### Hand-off spec: docker-compose (for a small agent, after W8's Docker image builds from HEAD)

`main` ships two files at its repository root (read them: `_refs/hermes-baseline/docker-compose.yml`, 76 lines, and
`docker-compose.windows.yml`, 38 lines; 13 commits of history: read them for the fixes behind each line).
- `docker-compose.yml`: one service `gateway` (build `.`, image `hermes-agent`, container `hermes`, `restart:
  unless-stopped`, `network_mode: host`, volume `~/.hermes:/opt/data`, env `HERMES_UID`/`HERMES_GID` defaulting to
  10000 so files created in the container stay owned by the host user, commented opt-ins for `API_SERVER_HOST` +
  mandatory `API_SERVER_KEY`, Teams and Google Chat variables, command `gateway run`). The image's entrypoint is
  s6-overlay `/init` followed by `/opt/hermes/docker/main-wrapper.sh`; `/init` runs the chown, profile reconcile and
  service toggles before any service starts, and must stay first.
- `docker-compose.windows.yml`: the same without host networking (Docker Desktop), `${USERPROFILE}/.hermes`, the
  published image `nousresearch/hermes-agent:latest`, explicit port mappings.
- Both also run a `dashboard` service: the web dashboard is out of scope, so drop that service (say so in a comment
  and in REASONS.md), unless the desktop's remote mode then needs a server the gateway does not provide.
Acceptance: `docker compose up -d` with `HERMES_UID=$(id -u) HERMES_GID=$(id -g)` against a scratch copy of a home
starts the gateway, files it writes are owned by the host user, `docker compose restart` keeps sessions, the API
server stays closed unless both variables are set, and the Windows file passes `docker compose config`.
