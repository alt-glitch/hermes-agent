# Audit: the operator's intent (key `intent`), 2026-12-13

Read-only audit of what the operator asked for, how the governing documents capture it, and whether the repo's process does what the operator endorsed. The rewrite is `/home/dev/workspaces/hermes-agent`, branch `rewrite/first-principles`, HEAD `1c755887ac` (2026-12-12 16:10 UTC). Main is `770108ef16` in `/home/dev/workspaces/_refs/hermes-baseline`.

Labels: **verified** means I ran it or read the code during this audit. **reported** means a document says so (path given). **inferred** means my reading.

Sources read in full: `.hermes/rewrite-audit/prompts.md` (88 inputs), `_refs/notes/operator-astra-2026-12-12.md`, `_refs/notes/briefs/RESUME-1710.md`, `_refs/notes/briefs/FRESH.md`, `_refs/notes/operator-slop-list.md`, `GOAL.md`, `WORK_SPEC.md`, `RELEASE.md`, `ARCHITECTURE.md`, `DECISIONS.md` (sections 1 to 7 in full, later sections skimmed and grepped), `decisions.tsv` (all 98 rows, grepped), `.hermes/rewrite-audit/HANDOFF.md`, `PROGRESS-2026-12-12.md`, `PROGRESS-2026-12-12-1245.md`.

Scratch: `/home/dev/workspaces/_refs/tmp/audit-1213/intent/`. It holds a `git archive HEAD` export (`head/`), commit-message dumps and the scan script `scan.py`.

## Headline

1. The operator asked for one thing throughout: a fresh, idiomatic, first-principles rewrite with full 1-to-1 user-facing parity (a shippable v1.0), equal weight on every in-scope area, existing homes working, and checks that cannot be gamed. Over 90 messages they narrowed the scope in nine named places: web dashboard, Classic desktop, ACP, optional-skills file count, encrypted Matrix, docs/AGENTS.md, CI, the 100x speed and half-the-LOC targets, and the TUI redesign. They never relaxed the parity bar or the quality bar.
2. `GOAL.md` and `WORK_SPEC.md` capture this ledger accurately. They are the best documents in the repo. `DECISIONS.md` sections 4 to 6, `ARCHITECTURE.md` and `decisions.tsv` are stale. Several of their rows contradict the operator: P1 says keep both desktop shells, P2 says keep the dashboard, ARCHITECTURE says the core uses only the standard library, and the tsv stops at the Claude handoff. `RESUME-1710.md` attributes "the terminal UI and CI matter least" to the operator. That was Claude's line, and the operator pushed back on it (input 85).
3. Method: intent recovery from main's history is real but thin in the Codex era. 55 main commits are cited in about 690 new lines of DECISIONS.md over 862 commits. 0 of 862 Codex commits has a message body. The Goodhart guards partly work: no golden file was ever edited and no quality baseline was raised after the handoff. But the ratchets were ignored, not enforced. At HEAD, 25 structure counters and 24 type counters exceed baseline (verified), and work kept landing. Tests that patch the project's own code grew from 6 to 324 `monkeypatch.setattr` calls, against an explicit operator rule. The rule "release readiness is shown on one integrated revision" has never been met: the last integrated run had 11 Python failures (reported).

## 1. Requirements ledger

Each row gives the operator's words, where they said them (prompt numbers are `prompts.md` entries; A-n is item n in the Astra file), and the row's current status. "Standing" means never changed. "Changed" or "withdrawn" names the later message.

### 1a. Goal and scope: in

| # | Requirement | Operator's words (abridged quote) | Where | Status |
|---|---|---|---|---|
| R1 | Full rewrite from first principles, fresh code, nothing old | "i want a full rewrite from first principles. that means nothing except the end user experience stays the same -- all code written moduled authored, tested, types erc from first principles and from scratch as if it was written today brand new" / "it should be full a fresh and it should not have any old code" | 20, 18, 03/06 | Standing. Refined by 77: reusing clean leaves (markup, Tailwind classes) is fine, "i just wanna make sure we dont copy over the strong coupled systems" |
| R2 | Main is the only code reference | "always only read the hermes agent `main`" | 20 | Standing |
| R3 | Every user-facing feature 1-to-1; no missing features or changed UX | "When I open the rewrite, no shipped feature should be missing and end-user UX should be unchanged (or cleaner in its intended happy path)" | 06 | Standing; reinforced by R4 |
| R4 | Shippable v1.0 with full feature and structural parity | "i WANT full feature and structural parity. i want v1.0 / i want this to be shippable wherein all the features are there. 1-1." / "just make sure that that agent gives me a full and proper v1.0 rewrite" | 73, A-4 | Standing |
| R5 | Equal weight across areas, no weighted parity | "I don't want weighted parity on each specific feature. I would say that all of the things I have spoken about are equally important, barring the things that I have ruled out" | A-11 | Standing. It changed earlier messages: 59 ("only rendering surface i absolutel 100% carea bout is desktop") and the supervisor's 60/25/15 split (A-5) |
| R6 | Behaviour changes allowed if main's intent is kept and nothing regresses; log them | "behaviour changes from main are fine as long as the intent of main is preserved and there is no regression -- regardless thats why u log ur decisions so i can dig deeper" | 29 | Standing |
| R7 | Outputs, flags, exit codes, schemas, disk formats stay exact; some wiggle on prompts to the model | "Yeah I think they should stay exact. I'm okay with the prompts to the model changing ... a little bit of wiggle room" | 82.1 | Standing. It conflicts with R22/S5 on help text (see section 3) |
| R8 | Existing `~/.hermes` keeps working | "yeahhh gotta be able to use it w my existing ~/.hermes ykwim..." | 41 | Standing |
| R9 | Compat shims or new storage only with a very strong argument | "im ok w compat shims if strong argument made for smth totally new fwiw but -- it has to be a stronggg argument" | 42 | Standing |
| R10 | Use the three transplanted homes as compatibility fixtures; copy before mutating; report what passed and broke | "Always `cp -a` each home to a scratch directory ... Exercise the rewritten code against all three homes ... Fix any real-world breakage" | 46 | Standing |
| R11 | Prompt caching is sacred; prompt changes wait for the next session unless `--now`; narrow-waist core; profiles isolated | "Keep per-conversation prompt caching sacred (never mutate past context, swap toolsets, or rebuild the system prompt mid-conversation except during context compression; slash commands defer prompt changes to next session unless `--now`)" | 06 | Standing |
| R12 | Agent core, tools, skills, providers, checkpoints, subagents, redaction, approvals, session rules preserved | list in 06 | 06 | Standing |
| R13 | Config schema (`config.yaml` behaviour, `.env` secrets only), HERMES_HOME layout, SQLite schema, FTS, locking, crash recovery | 06 | 06 | Standing |
| R14 | `pm/` first-class: provisioning, exact pins and release age, extras, `install|lock|repair|update`, atomic generations | 06 | 06 | Standing |
| R15 | Gateway methodology and platforms, bot mode, cron, voice/TTS/STT/wake word, browser automation | 06 | 06 | Standing |
| R16 | Every terminal backend | 06 | 06 | Standing |
| R17 | Cross-platform bundling: macOS, Linux, Windows x64, Windows ARM64 (RTX Spark), Docker, Nix | 06 | 06 | Standing |
| R18 | Desktop identical UX, on strict TS and core Electron mechanisms (IPC, lifecycle, menus, tray, permissions, auto-update) | 06 | 06 | Changed by A-8: Portal only (S2) |
| R19 | Desktop is Portal (the redesign on main) | "this one the correct one i care about -- do NTO care about the older one it can die for all i care" / "there was a huge desktop redesign on `main` but ion think thats being used" | A-8 | Standing; existing users' data and preferences still migrate (A-8, as recorded) |
| R20 | Desktop opens any folder as main does | "desktop should open any folder as main does" | 34 | Standing |
| R21 | Bots plugin in | "Bots plugin: I think I definitely want it in." | 82.4 | Standing |
| R22 | One terminal UI: CLI and TUI dissolve into one; bare `hermes` is the TUI; no `--tui`; normal commands keep working | "maybee CLI + Ink TUI both get disssolved into one proepr TUI?" / "1. yes keep the normal command stuff working as is. 2. no --tui -- make plain hermes the tui" | 59, 60 | Standing |
| R23 | The TUI should look better and "absolutely mog" the current one on every surface; do the framework spec check | "id want it to look better -- using the intent of where things are how things work as a spec and redesigning it if needed" / "but still do the TUI framework spec check and figure which to use ... land a rewritten TUI which absolutely fucking mogs the current one in terms of UX [[note on aALLLL surfaces, delegation, session listing, process view]]" | 60, 85 | Standing. It changed 58 ("i kinda dont care about the TUI... save ur tokens") |
| R24 | One coherent product across surfaces: typed background process, fast cross-session search | "make a very cohesive comprehensive closely coupled coherent PRODUCT here across all srufaces UX wise.. go as deep as for eg,, designing the background process that agent launches,, its return code, type etc ... or session listing becomes such that u can query and search different sessions super fast" | 85 | Standing |
| R25 | Plugins: clean break, a proper plugin API, plugins should load, port 2 to 3 including hermes-tern | "generally plugins should load. and architect the plugin structure with a proper plugin api" / "> Clean break ... id wanna do this :)" / "port over 2-3 plugins incuding https://github.com/alt-glitch/hermes-tern" | 35 (also 06 allowed breaking `plugin_api.json`) | Standing |
| R26 | Designed format for Hermes's system notifications, built from the reference harnesses, without fully changing the systems | "we kinda have a lot of random system reminders w/o any clear and clean format. feel free to design one properly w proper inputs, injections, model / agent interruptions ... keep it // follow the current principles of not full changing the systems" | 47 | Standing |
| R27 | Rendering of transcripts: take from t3code; keep shiki/katex-level features | "https://github.com/pingdotgg/t3code fpr rendering things etc... pls yoink this out. for eg if u remove shiki, katex,, will the resultant rewrite have ther full feature set" | 73, 77 | Standing |
| R28 | The new desktop needs to talk only to the new core; an already installed old desktop does not | "Already installed desktop app: I don't think it needs to talk to the rewritten core but the rewritten desktop app should be able to talk to its core." / "Why the wire is fully yours to design" | 82.2, 82.3 | Standing |
| R29 | "Shippable" in the interim means usable or at least readable | "I should be able to, for example, start using something or at least start reading the code" | 82.6 | Standing (an interim bar; R4 is the end bar) |
| R30 | Live testing with the OpenRouter key and a Nous Portal test account | "keep it for use and testing its urs" / "signed into nous portal btw" | 26, 39, 40, 61 | Standing |
| R31 | Fix misaligned execution toward intent; resolve conflicting systems; log in DECISIONS.md | 06, 29 ("ya wanna properly design systems that are broken -- so identify the intent") | 06, 29 | Standing |

### 1b. Scope: out, deferred or changed

| # | Item | Operator's words | Where | What it changed |
|---|---|---|---|---|
| S1 | Web dashboard out | "its being deprecated so leave it out." | 51 | Overrides 06 (web was listed to preserve) |
| S2 | Classic desktop retired | "do NTO care about the older one it can die for all i care" | A-8 | Overrides Claude's P1 "keep both" |
| S3 | ACP frozen | "also dont care about ACP btw" | 87 | Overrides 06 ("ACP editor integration") |
| S4 | Optional skills not a big thing | "optional-skills kinda isnt really a big thing lol?" | 87 | Recorded as "install keeps working; 141 files not counted one by one" (decisions.tsv 97; GOAL). The operator did not say to drop `hermes skills install` (inferred) |
| S5 | Encrypted Matrix rooms deferred | "na ion care about matrix as much" then "for now ;)" | 29, 34 | Deferred, not dropped |
| S6 | Docs and AGENTS.md not wanted | "idc about docs, agents.md" | 72 | Overrides 05/06 (rewrite AGENTS.md) |
| S7 | CI deferred | "CI we can think about what that even means..." / "I kind of don't really care too deeply about the CI. We can figure out later" | 72, 82.5 | Deferred |
| S8 | 100x speed is a stretch | "i will say 100x speed up is ambitious but i think that model overindexed on it -- i want good clean idiomatic code w the reference repos as a template" | A-2 (original target in 03/05/06) | Withdrawn as a target; accepted compression: "100x speed and half the LOC are aspirations, not targets" (Astra file, Non-goals) |
| S9 | Half the LOC is a stretch | operator never restated it; the accepted compression lists it as an aspiration | A-11/12 acceptance | Withdrawn as a target. The operator also asked "how much of it" when told that part of the LOC reduction was missing functionality (A-6) |
| S10 | 60/25/15 desktop/other/debt split | the supervisor's steering prompt (A-5); "Low-key, my desired prioritization is not fully desktop" | A-5, A-11 | Withdrawn by the operator |
| S11 | Line budgets per package | never the operator's; Claude wrote them in `FRESH.md` ("The budgets are binding") | FRESH.md:12-30 | Undercut by 65 (use libraries, do not hand-roll) and 73 (full parity). Declared historical by GOAL.md:29 |
| S12 | TUI priority | "i kinda dont care about the TUI... so save ur tokens" (58) then "i also kinda dont care about the CLI as well" (59) then R23 (85) | 58, 59, 85 | Back in scope with a high UX bar (85). See section 3 on RESUME-1710 |
| S13 | Plugin SDK, internal APIs and terminal UI may be redesigned | 06, 35, 60 | 06, 35, 60 | Standing |
| S14 | Delete non-product clutter (`evals/`, `contributors/`, `batch_runner.py` ...) | 06 | 06 | Standing |
| S15 | Prefer the end state over the development state | "idc waht it looks like while being developed -- i kinda only care about the final end state" | 18 | Standing |

### 1c. Quality rules

| # | Rule | Operator's words | Where | Status |
|---|---|---|---|---|
| Q1 | Code quality is the product; clean idiomatic code using the reference repos as templates | "i want good clean idiomatic code w the reference repos as a template" | A-2, 09, 10, 11 | Standing |
| Q2 | Proper Python package structure, no underscore-file sprawl | "ugh.. so many `_` files... y no proper python structure like inspect ai pydantic pydantic ai home assistant sentry/posthog." / "why not call it core or hermes/core?" | 48, 19 | Standing. Verified: 0 of 1,229 `src/**/*.py` at HEAD are `_name.py` (`git ls-tree -r --name-only HEAD -- src \| grep -E '/_[a-z][^/]*\.py$' \| wc -l` gives 0) |
| Q3 | Type-system discipline in Python and TypeScript, from the reference repos | "/principle-type-system-discipline and typescript best practices should also be followed imo -- again from ref repos" | 49 | Standing. 24 type counters are over baseline at HEAD (section 4) |
| Q4 | `from __future__ import annotations` banned | "from __futurues__ import annotations is banned in all my prompts but because its everywhere,, models keep adding it" / "why this in here in _host.py" | 54, 64 | Standing. Verified: one live instance remains, inside a generated-code string at `src/hermes/tools/files/remote.py:31`, plus a comment in `scripts/structure/apply.py` |
| Q5 | Slop begets slop: a clean codebase is the reason to rewrite | "until and unless i remove//the codebase has no smells,, models will keep falling into same patterns. slop begets slop" | 54 | Standing |
| Q6 | Use robust libraries; keep main's library for a job unless git log shows a dumb reason; do not hand-roll | "why not use a well built robust library than handroll _everything_ ... in cases where a library is being used in main -- git log + analysis would tell why so -- and sorta keep using it unless really dumb reason" / "ion wanna make insane decisions" | 65 | Standing. **Partly violated at HEAD**, see section 4 |
| Q7 | No hand-rolled desktop libraries or editor; handwritten CSS is not maintainable | "i hope ur not writing libs for desktop from scratch :D" / "ur own handrolled editor will miss out on soo many features" / "handwritten CSS is not scalable or maintainable" / "handrolling what shiki does is prolly not gonna work" | 71, 73, 74, 77 | Standing |
| Q8 | Do not port main's slop list (structural, runtime, test, TypeScript boundary) | the pasted list now at `_refs/notes/operator-slop-list.md`; "the idea is to NOT port THOSE over... adn best way to do that is ground up rewrite" | 77 | Standing |
| Q9 | Smell counts are smell, not targets | "again -- THOSe counts are never going to be fullyusefll...." / "just useful as smell" | 78, 79 | Standing |
| Q10 | Meaning must be typed, not strings or regex | "It's kind of sus that your Hermes notices are just random strings instead of them being proper types ... using regex to make these prompts ... looks really brittle" (`agent/images.py` named) | 80 | Standing |
| Q11 | Python 3.13 or 3.14 with the latest uv, ty, ruff; bun/tsrs/oxlint/oxfmt/just; pnpm at the packaging boundary | "keep pythion 3.13 or 3.14 -- use latest uv , ty etc" | 67, 06 | Standing. Verified: `requires-python = ">=3.14,<3.15"` (pyproject.toml:6) |
| Q12 | Read the reference repos before each wave and restate the work | "reference repos are good to look into before starting a wave of work -- restate in ur own words what system design technical work is boutta happen" | 35 | Standing |
| Q13 | Ignore the old AGENTS.md files as instructions | 05/06 | 05/06 | Standing (the rewrite of AGENTS.md was dropped by S6) |
| Q14 | Do not ask "insane" architecture questions; use server libraries where main did (uvicorn/fastapi) | "are u not using uvicorn/fastapi for server stuff..." | 64 | Answered in deps.md: fastapi and uvicorn served the dashboard, which is out (reported, `_refs/notes/plans/deps.md:153-154`) |

### 1d. Verification rules

| # | Rule | Operator's words | Where | Status |
|---|---|---|---|---|
| V1 | Verification stack: formal models, generative property tests mined from fix history, real integration/E2E; no implementation-coupled unit tests; each unit test justified in DECISIONS.md | "Delete brittle mock-heavy unit tests. Do not write new unit tests ... Any single unit test must be deeply argued and justified" | 06 | Standing. **Eroded in the Codex era**, see section 4 |
| V2 | Turn every fixed bug class into a property test | 03/06 stretch 3 | 06 | Standing as a stretch (the accepted compression does not withdraw it) |
| V3 | Model the invariants formally; find counterexamples | 06 stretch 4 | 06 | Standing as a stretch |
| V4 | Honest before/after measurements with ceilings | "report honest before/after measurements" | 06 | Standing |
| V5 | Proof standards per wave: 5 fix-commit replays, branch coverage >= 75%, 3 shuffled pooled runs, honest denominators | pasted in 77 | 77 | Standing; applied only to cron and core (section 5) |
| V6 | Goodhart-resistant checks | "do u think the checks/code health audit themselves could do improvment so as they dont get reward hacked/goodhart lawed" | A-6 | Standing (accepted rule 6: "never optimise a metric at the expense of the objective") |
| V7 | Find what must exist from git log and intent, then rewrite | "i think the git log + intention decider to find what needs to exist and how --> convert and do rewrite is the way to do it right" / "for identifying the intent of somehting git log is useful, im iterating again" | A-6, 30, 06 | Standing |
| V8 | Regression prevention: reproduce before fixing, check callers, cross-review test and threshold changes, no weakened assertions, owners, one integrated revision | "figure out messaging the other agent to properly work on making sure the regressions that you're talking about don't end up happening" | A-12 (rules written into WORK_SPEC §5) | Standing |
| V9 | Real-world homes as benchmark (rendering, state.db) | "rendering is hard is all i'll say -- my state.dbs are a good benchmark lol" | 60 | Standing |
| V10 | Video from Claude is not evidence | "Earlier video kind of useless because Claude wrote it" | A-9 | Standing (a process signal: self-reported artifacts carry little weight) |

### 1e. Process preferences

| # | Preference | Operator's words | Where | Status |
|---|---|---|---|---|
| P1 | Numbers, lots of them | "gimme some numbers of work done till now" / "gimme MOAR numbahs" / "i like numbers show menumebrs" / "Give me some numbers" | 37, 38, 55, A-3, A-9 | Standing |
| P2 | Progress bars | "occasiaonlyl keep giving me a TQDM like status progress bar" / "a full bar explaining the progress status of the full work" / "vageu percentage bars" | 68, 69, 83, 86, A-10 | Standing |
| P3 | Plain, short English; reader fatigue | "can u explain what this means? i have readers fatigue haha"; final report "plain English, active voice, short clear sentences" | 35, 06 | Standing |
| P4 | Restate my asks in your own words so I can audit | "/in-your-own-words can u compule my asks again... so i can audit what ur thinking" | 59, 76, 77 | Standing |
| P5 | Surface drifts from main for my review | "as well as the supposed drifts from main that u would want my eyes on" | 31 | Standing |
| P6 | Never block on the human; keep going | "/principle-never-block-on-the-human"; "Do not stop while you still owe work" | 25, 06 | Standing |
| P7 | Concurrency: 6, then 12, then 6 plus a lead to consume limits slower | "Relaunch the leads at max 6"; "u can have 12 leads now"; "i would like to consume my limits a bit slower soo" | 13, 50, A-7 | Latest: 6 workers plus the lead |
| P8 | Opus at high effort | "keep opus running at high only" | 14 | Standing for Claude sessions |
| P9 | Local only: no push, PR or hosted CI; workspace limited to two trees; serialize big deletes (WSL) | 06, 13 | 06, 13 | Standing. Verified: no remote ref names a rewrite branch (`git for-each-ref refs/remotes \| grep -ciE 'rewrite\|rw/'` gives 0) |
| P10 | Logged decisions so the operator can dig in | "thats why u log ur decisions so i can dig deeper" | 29, 06 | Standing |
| P11 | Speed of delivery | "be swift" | 66 | Standing |
| P12 | Use scripts for chores ("just like have a script or smth") | 62 | 62 | Standing; context ambiguous (the reply to "The model lead owns it") |

Open questions the operator asked that the ledger records as resolved: 34, "is it meant to be running an agent loop or is it meant to be an LLM call" (the `-z` one-shot; answered in 35 as routing through the gateway). 17, "thought you were starting writing it from scratch instead of rewriting it in place" (resolved by the clean slate, decisions.tsv 21/25/27).

**Ledger size:** 31 in-scope requirements, 15 scope decisions, 14 quality rules, 10 verification rules, 12 process preferences: 82 rows. Rows changed or withdrawn by the operator: R5 (it changed 59), R18 (changed to R19), R23/S12 (TUI flip-flop), S1 to S10. S11 was Claude's rule, set aside by GOAL.

## 2. Documents against the ledger

### GOAL.md (written by the Codex supervisor, last changed `7caaf29217`, 12-12)

Right (verified by reading): R1 ("Author the implementation afresh", with leaf reuse as in 77), R4/R5 ("Every in-scope workflow must independently meet the v1.0 release standard. Progress in one area cannot compensate"), R8, R11 partly, R19 with migration, R21, R22/R23 ("one excellent terminal UI"), R24 (the background-process example), R25 (Tern), R28, S1 to S8, Q1, Q6 ("Keep established libraries"), V7. It says plainly that earlier plans, line budgets and performance mandates are historical (GOAL.md:29).

Omits: V1, the no-unit-test and no-mocking stack. Q4, the `__future__` ban. Q2, package structure. Q3, type discipline (WORK_SPEC only says "strict TypeScript"). R7, exact outputs: GOAL says only "Protect command behavior, on-disk contracts and tool schemas". R14 pm, R17 platforms, R20 any-folder, R26 notices, R27 shiki/katex (all are in WORK_SPEC except R26 and R20 as user rules). P1 to P5 (numbers, bars, plain English, restating). S5 says "Defer encrypted Matrix rooms", which matches. It also omits that optional-skill *install* is an inference from S4, not the operator's words.

Contradicts: nothing material. The one soft spot is "Keep optional skill installation working", which is stronger than the operator's "kinda isnt really a big thing" but is a defensible reading.

### WORK_SPEC.md

Right: the regression rules (V8) at §5. Reference-first design (Q12) at §2. Libraries over hand-rolled code (Q6/Q7: "A custom parser, editor, transport, renderer or scheduler needs a specific unmet requirement and equivalent behavioral evidence"). Counts as clues (Q9, V6: "Avoid hiding debt by moving it to another package, loosening a baseline, deleting a difficult comparison or special-casing a benchmark"). The operator's proof checklist (V5) at §5. Portal review against main's `apps/desktop/src/app/redesign` (R19). R10, R11, R14, R17. No push. Equal-weight warning ("Equal-weight row counts cannot estimate overall completion").

Omits: Q4 and the explicit "No test mocks your own code" (FRESH rule 7). WORK_SPEC says only "Avoid implementation-coupled unit tests". That gap matters: section 4 shows mocking grew 54x after it was written. It also omits the TUI's "mog" bar, the framework spec check and R26 notices.

Stale: §1 is a dated recovery guide (at `beefe6c19f`) and says so. §6 lists gaps "visible at `8cd85e4cc7`".

### RELEASE.md

Right: says "**Incomplete.**". Six workers plus the lead (P7). "A route, flag, menu entry or test name alone earns no workflow credit" (V6). "Classic-only checks no longer count toward release readiness" (S2). It reports failures honestly.

Stale: the "measured checkpoint" `4ce4e89c1d` is 594 commits behind HEAD (verified: `git rev-list --count 4ce4e89c1d..HEAD` gives 594). The newest integrated numbers (`35a360e64a`, 41 commits behind HEAD) live in DECISIONS.md:814, not in RELEASE.md.

Omits: a TUI quality row against R23. pm and Docker/Nix as separate rows (they are folded into "Packaging"). A row for plugins loading and diagnosis of installed incompatible plugins (R25: "generally plugins should load").

### ARCHITECTURE.md (last changed `ae31042d1b`, 2026-12-10 19:22 UTC: before most operator directions)

Contradicts or is stale:
- "`hermes.core` | the kernel. Standard library only" (ARCHITECTURE.md:29, 52). Verified: `hermes.core` imports `ruamel`, `truststore`, `psutil`, `dotenv`, `concurrent_log_handler`, consistent with Q6 (input 65). The document lags the operator, not the code.
- "Nothing is carried over from the original code" (line 22) versus input 77 and GOAL ("Reuse sound presentation markup, Tailwind classes").
- The layer table still names `persistence`, `tui_gateway`, `ui-tui`, `apps/shared`, `acp_adapter` (lines 53-57), which are main's names.
- No mention of Portal, the plugin SDK, the unified terminal UI, the notice envelope (R26) or the product catalogue (R24), so it fails as the "target shape" (inferred).

### DECISIONS.md

Right: §1 marks D2/D3 (half LOC, speed) as stretch, following A-2. The later sections cite main commits for intent: 56 distinct main SHAs, 55 of them added after the handoff (verified, section 5).

Contradicts the operator, unamended:
- **P1** "Both desktop shells or one | Keep both" (DECISIONS.md:103) versus A-8 ("it can die"). The later section at DECISIONS.md:678 records the Portal decision, so the file contradicts itself.
- **P2** "`hermes dashboard` stays. A dashboard feature is removed only when the Webapp offers the same feature" (DECISIONS.md:104) versus input 51. decisions.tsv:66 records the reversal, DECISIONS.md does not.
- §6 says "The progress measure is the contract check's `MATCH: n of 497` line" (DECISIONS.md:129-131), which A-11 and WORK_SPEC replaced with workflow evidence.
- §7 is a list of placeholders ("Sections filled in as the work lands"). The original brief asked for these sections (06 "Decision trail"); they were never filled.

Omits: the TUI unification (decisions.tsv 77), ACP (96), optional skills (97), docs/AGENTS.md (80), Matrix (43). These are in the tsv only.

### decisions.tsv

The last row is `2026-12-11T20:58:11Z` at `beefe6c19f` (verified: `git log -3 -- decisions.tsv`). The Codex team landed 862 commits and appended **0 rows**, although DECISIONS.md:4 calls the tsv "one row per decision, append-only" and the HANDOFF calls it "the integration log". It has no row for Portal-only, equal weighting, 6 workers, the regression rules or the 100x withdrawal.

### Briefs (`_refs/notes/briefs/`)

- `RESUME-1710.md:24` lists "the terminal UI and CI matter least" among "The operator's answers today". The operator never said that. Input 85 quotes it as Claude's line and answers "but still do the TUI framework spec check ... land a rewritten TUI which absolutely fucking mogs the current one". This is a **misattribution that contradicts the operator** (verified by reading both).
- `FRESH.md:29` makes the line budgets "binding" (S11, never the operator's). `FRESH.md:91` says "Modules private to a package start with an underscore", while `FRESH.md:187` says "No new `_name.py` modules". The file contradicts itself (verified).
- `FRESH.md:263-264`: "the desktop is the only rendering surface that must match the original exactly". That was right for input 59; A-11 now asks for parity everywhere else too.

## 3. Rules that conflict with each other

| # | Conflict | Sides | Evidence | Needs |
|---|---|---|---|---|
| C1 | Exact help text versus one TUI and no dashboard | R7 ("stay exact"), golden help pages versus R22 ("no --tui") and S1 | Verified: `hermes --help` epilogue (`src/hermes/cli/table/__init__.py:16`) still advertises `hermes --tui  Launch the modern TUI`, `hermes --cli  Force the classic REPL` and `hermes dashboard  Start web UI dashboard (port 9119)`. Running `hermes dashboard` prints "The web dashboard is deprecated ... use `hermes`, `hermes --tui` or Hermes Desktop." and exits 1 (`BENCH_HOME=<scratch> /home/dev/workspaces/_refs/n.sh .venv/bin/hermes dashboard`) | An operator call, or an intended-difference row for the help epilogue |
| C2 | One terminal UI versus the retained Python REPL | R22 versus WORK_SPEC "Replace duplicate interactive paths after proving the unified UI handles their workflows" | Verified: `src/hermes/cli/repl/` is 39 files and 6,947 lines on prompt_toolkit. The Codex era added +1,331/-191 lines there over 28 commits, against +1,704/-2,064 in `apps/tui/src`. The TUI launcher still tells users to "Use classic chat for this launch: hermes chat --cli" (`src/hermes/cli/commands/tui/__init__.py:88`) | A finishing plan: the line fallback (allowed) versus a second interactive UI (not wanted) |
| C3 | Use main's libraries versus the earlier stdlib-first rules | Q6 versus ARCHITECTURE ("stdlib only"), FRESH line budgets | Q6 resolved it in principle; ARCHITECTURE was not updated | A doc fix |
| C4 | Equal weight versus "desktop is the only surface that must match exactly" | A-11 versus 59, FRESH.md:263 | GOAL follows A-11 | Retire FRESH:263 |
| C5 | Fresh code versus carrying main's desktop | 18/20 versus decisions.tsv 82 ("carry main's app ... then clean under main's tests") versus 85 ("desktop is written fresh on main's libraries") | Verified: only 37 of 793 desktop source blobs at HEAD are byte-identical to main's `apps/desktop`/`apps/shared`, all assets, fonts and tokens (`comm -12` of `git ls-tree` blob lists, scratch `same.blobs`). The fresh rule held | Resolved |
| C6 | No mocks of own code versus regression tests for each fix | FRESH rule 7 / V1 versus WORK_SPEC "Keep a regression test that exercises the user action" | Compatible in principle; in practice the regression tests patch internals (section 4) | Put the no-mock rule into WORK_SPEC |
| C7 | Ratchet "counts may only go down" and "a rule exists only when a check enforces it" versus continuing to land work while the checks are red | FRESH.md:215, 240-246 versus practice | Section 4: 49 counters over baseline at HEAD | Decide whether red quality checks block integration |
| C8 | Optional skills "not a big thing" versus "keep installation working" | S4 versus GOAL.md:23 | Verified: `hermes skills install --help` exits 0 | None; record that this is an inference |

## 4. What the repo actually does against the quality and verification rules (verified)

| Check | Command (run on a `git archive HEAD` export in scratch unless noted) | Result |
|---|---|---|
| Structure ratchet | `PYTHONPATH=src:sdk/python/src /home/dev/workspaces/hermes-agent/.venv/bin/python scripts/lint/slop.py --check` | Fails. **25** package and kind counters above `slop_baseline.json`, e.g. `hermes.store: late_import 18 > baseline 10`, `hermes.tools: module_state 5 > baseline 0`, `hermes.slash: module_string 32 > baseline 24`, `tests.integration: test_sleep 187 > baseline 169` |
| Type ratchet | `... scripts/lint/py_types.py --check` | Fails. **24** counters above `py_types_baseline.json`, e.g. `hermes.tools: any_map 780 > baseline 767` |
| Baselines raised after the handoff? | `git log beefe6c19f..HEAD -- scripts/lint/py_types_baseline.json scripts/lint/slop_baseline.json scripts/lint/ts_types.baseline.json` | No commits. `boundaries-baseline.txt` only lost 6 lines. **Baselines were not gamed** |
| Golden files edited? | `git log d68741675d..HEAD -- contracts/cli contracts/outputs contracts/turns contracts/db contracts/home contracts/fixtures` | 0 commits over the whole rewrite. After the handoff only `contracts/desktop/*` inventories, `contracts/parity/inventory/desktop.tsv` and `contracts/intended/REASONS.md` changed. **Goldens held** |
| Mocking of own code (V1, FRESH rule 7) | `git grep -c 'monkeypatch\.setattr' <rev> -- tests` summed | `beefe6c19f`: 6. HEAD: **324** in 107 files. Example: `tests/integration/test_voice_ownership.py:51-103` patches `sockets.connect`, `peer.send` and `dictation.transcribe` (added `d0796bf666`, 2026-12-12). `unittest.mock`/`MagicMock`: 2 to 10 |
| Wall-clock sleeps in tests (slop list) | `git grep -c 'time\.sleep(' <rev> -- tests` | 274 to 301 |
| Skips/xfails | `git grep -c -E 'pytest\.mark\.(xfail\|skip)\b\|pytest\.(skip\|xfail)\('` | 40 to 39. Not weakened by markers |
| Test mix | `git ls-tree` of `tests/` | Integration files 193 to 385, property 188 to 193, differential 133 to 168, e2e 29 to 37. The Codex era added almost no property tests (V2) |
| Hand-written protocols (Q6) | `grep mcp pyproject.toml`; `git ls-tree src/hermes/tools/mcp` | Main pins `mcp==2.3.0` (baseline `pyproject.toml:452`). The rewrite has no `mcp` dependency, and `src/hermes/tools/mcp/` is 4,971 lines including its own JSON-RPC (`client/jsonrpc.py`), transports and OAuth. `_refs/notes/plans/deps.md:201` marked it **restore**, still not done. Telegram: main uses `python-telegram-bot==22.8`; the rewrite has `src/hermes/gateway/platforms/telegram/bot_api.py` on `http.client` (deps.md:179 says **restore**). 27 gateway platform files use `http.client`. `pydantic` (deps.md:136 **restore**) is absent from pyproject |
| Strings standing in for types (Q10) | read `src/hermes/rpc/handlers/automation.py:250-269` | The RPC handler calls the tool function `cronjob_manage`, parses its JSON reply and classifies errors with `"not_found" if "not found" in message`. It also has a function-level import. This is the rewrite's own code |
| `__future__` ban (Q4) | `git grep 'from __future__ import annotations' HEAD -- src sdk apps packages tests scripts` | 1 live instance inside a generated string (`src/hermes/tools/files/remote.py:31`). Holds |
| Underscore modules (Q2) | `git ls-tree -r --name-only HEAD -- src \| grep -cE '/_[a-z][^/]*\.py$'` | 0 of 1,229. Holds |
| Explicit NotBuilt surfaces | `git grep -c 'NotBuilt(' HEAD -- src` | 75 raise sites, mostly `hermes doctor` rows, `profile`, `sessions` export/delete cases and `--tui --safe-mode`. These are honest stubs (rule 7 "never silently reduce scope"), not silent ones |
| Codex-era effort mix (R5) | `git diff --shortstat beefe6c19f HEAD -- <area>` | Desktop `apps/desktop/src` +88,999/-10,944. Gateway +4,043/-943. pm and packaging +1,629/-382. TUI `apps/tui/src` +1,704/-2,064. Inferred: allocation stayed desktop-heavy after the 60/25/15 steer; I cannot date A-11 against the commits |

Where main's habits leaked and where the rewrite added its own: late imports, module strings and `Any` maps rose in rewrite-authored code after the handoff. That is the rewrite's own regression; it does not copy main's code (C5). The automation handler's string-match error classification is rewrite-authored. The `monkeypatch` growth is a Codex-era habit; the Claude era had 6.

## 5. Method: what the operator endorsed against what the process did

### 5a. Recover intent from main's history, then rewrite (V7, R6, R31)

- Claude era (`d68741675d..beefe6c19f`, 1,522 commits): 44% of commit messages mention main or the original, 6% cite an existing commit SHA, 2% use reproduction language. Bug-class mining covered 39,898 fix commits into `_refs/notes/bugclasses/` (reported: decisions.tsv row 5, HANDOFF.md). Command: `python3 /home/dev/workspaces/_refs/tmp/audit-1213/intent/scan.py claude-commits.txt <repo>`.
- Codex era (`beefe6c19f..HEAD`, 862 commits): **every commit is subject-only (862 of 862 have no body)**. 1 cites a SHA, 2% mention main or the original. Intent went into DECISIONS.md prose: about 694 added lines citing **55 distinct main commits**, verified by `git merge-base --is-ancestor <sha> 770108ef16` for each SHA in `git diff beefe6c19f HEAD -- DECISIONS.md`. Good examples: DECISIONS.md:680 (main `d60507a6d5`, retry as a user decision), :713 (`45465b0d5d`, gateway outage), :810 (four main commits on member id versus mention handle).
- Intended differences: `contracts/intended/REASONS.md` has 183 rows. **56 cite a main commit** (verified with the same ancestry check). FRESH rule 3 required every row to quote the commit.
- Verdict (inferred): the method is practised and visible in the newest prose, but it is sampled, not systematic. Reconstructing why main had a behaviour mostly happens after a failure, not before writing the module. Nothing ties a capability row to the main commits that justify it.

### 5b. Goodhart-resistant checks (V6, Q9)

- Working: goldens never edited. Baselines not raised (section 4). RELEASE.md refuses credit for routes, flags or test names. WORK_SPEC forbids moving debt between packages. The supervisor caught a fake 90.7x `prompt-size` speedup that came from a failing command (reported: `PROGRESS-2026-12-12.md`, "All seven attempts failed"). The audit plan planted one of each of 12 smell kinds and the check failed on all 12 (reported: decisions.tsv row 92).
- Not working: the ratchets do not gate anything. RELEASE.md:27 recorded 25 type and 22 structure counters over baseline at `8b81811b2d`. DECISIONS.md:822 records 24 and 24 at `35a360e64a`, plus host lint suppressions 32 against 20. I measured 25 and 24 at HEAD. "No exemptions added" is true, but the red checks did not stop integration. A check that stays red while work lands trains agents to ignore it. That is the failure FRESH.md:240-246 warns about ("A rule exists only when a check enforces it").
- Gaps no check covers: mocking of own code (no counter for `monkeypatch.setattr` on project modules; `slop.py` counts `test_sleep` and `ruff` in tests). Hand-written protocols (deps.md "restore" rows have no check). Parity rows are still equal-weight name matches ("571 implementation matches", RELEASE.md:59), which the operator called "useful as smell" only.

### 5c. Reproduce before fixing (V8)

- Written into WORK_SPEC §5 at the operator's request (A-12).
- Practice: DECISIONS.md additions contain 29 lines of reproduction language ("failed against `35a9136414`", "Two targeted cases failed before `8b50615c94`", "reproduced four truncated responses out of four"). Command: `git diff beefe6c19f HEAD -- DECISIONS.md | grep '^+' | grep -ciE 'reproduc|failed (before|against|on)|before \`'`. Against 862 commits, most fixes carry no recorded reproduction (inferred from the ratio; I did not classify every commit as a fix or not).
- Cross-review of test changes happened at least once: "One obsolete CLI test required exit 69. In `03d74f4527` the exact invocation must deliver that model ... The packaging owner reviewed the replacement" (DECISIONS.md:825, reported).
- "Release readiness on one integrated revision": never achieved. The last integrated build `35a360e64a` had 11 Python failures, 1 JavaScript, 1 Electron and 3 of 11 quality checks failing (reported: DECISIONS.md:818-823). RELEASE.md:76 says "Keep the full suite open until a single checkout passes".

### 5d. Operator's per-wave proof standards (V5)

Applied to cron (5 main fixes replayed: 3 RED, 3 GREEN) and core (replays plus coverage 66.1% to 67.3% against the 75% bar). Reported: `_refs/notes/plans/audit.md:79-96`, `plans/cron.md:42-46`, `plans/core.md:124-153`. In the Codex era, DECISIONS.md mentions only shuffled runs (lines 218, 278, 387). I found no fix-commit replay or branch-coverage result for desktop, gateway, plugins, pm or the TUI.

## 6. Which main is the desktop reference (R19)

Verified: the frozen baseline `770108ef16` contains the Portal redesign. `apps/desktop/src/app/redesign` exists, 10 `apps/desktop/docs/images/redesign-*` captures exist, and main promoted it in `2158e02cc5` (2026-11-06, "promote redesigned agent workspace with classic recovery"); its last change there was `f24e662c4f`. Local `main` and `origin` both point at `770108ef16` (`git rev-parse main`; `git for-each-ref refs/remotes`). `_refs/tmp/compat/mainwt` is **not** main: it is a detached checkout of rewrite commit `65359fdc64` (an ancestor of `rewrite/first-principles`). No newer checkout of main exists under `_refs`. The baseline is the right reference, and WORK_SPEC §6 points at it correctly.

## 7. Gaps by impact on the operator's goals

| # | Gap | Impact | Size |
|---|---|---|---|
| 1 | No integrated revision passes everything: 11 Python, 1 JS and 1 Electron failures plus 3 quality checks at `35a360e64a` (reported) | Rule 7 and V8: v1.0 cannot be claimed | M |
| 2 | Quality ratchets red and not gating: 25 structure and 24 type counters over baseline at HEAD (verified) | Q5 "slop begets slop": new agents copy the newest debt | M |
| 3 | Hand-written MCP client and Telegram adapter where main used `mcp` and `python-telegram-bot`; deps plan says restore (verified) | Q6, the explicit operator rule; protocol bugs main's libraries already fixed | L |
| 4 | Test suite drifting to patching own code: 6 to 324 `monkeypatch.setattr` (verified) | V1; tests that guard implementation, not behaviour | M |
| 5 | Two interactive terminal UIs remain (REPL 6,947 lines plus OpenTUI); help still advertises `--tui`, `--cli` and the dashboard (verified) | R22/R23, C1/C2 | M |
| 6 | Stale or contradictory governing documents: DECISIONS P1/P2/§6/§7, ARCHITECTURE, decisions.tsv frozen at handoff, RESUME-1710 misattribution, FRESH self-contradiction (verified) | The next agent reads the wrong rules (this is how the 60/25/15 and line budgets did damage) | S |
| 7 | Intent recovery not systematic: 56 of 183 REASONS rows cite main; Codex commits have no bodies (verified) | V7, P10 "log ur decisions so i can dig deeper" | M |
| 8 | Proof standards (V5) applied only to cron and core (reported) | V5, V6 | L |
| 9 | Effort stayed desktop-heavy after equal weighting was set (inferred from churn) | R5 | process |
| 10 | Property-test growth stalled in the Codex era (188 to 193 files, verified) | V2 stretch | M |
| 11 | No check covers mocking, hand-written protocols or parity-row weighting (verified by reading `scripts/lint/*.toml` names; not exhaustive) | V6 | S |
| 12 | Plugins "should load" and diagnosis of installed incompatible plugins not in RELEASE rows (verified by reading) | R25 | S |

## 8. Code-quality problems (operator's list), file:line

1. `src/hermes/rpc/handlers/automation.py:254,266-268`: function-level import of a tool module, then the tool's JSON reply re-parsed with error kind chosen by substring (`"not found" in message`). Strings stand in for a typed outcome. Rewrite-authored.
2. `src/hermes/tools/mcp/client/jsonrpc.py:1-25` and siblings (4,971 lines): hand-written protocol where main used `mcp==2.3.0`. Rewrite-authored against Q6.
3. `src/hermes/gateway/platforms/telegram/bot_api.py`: Telegram Bot API on `http.client` where main used `python-telegram-bot`. Rewrite-authored.
4. `tests/integration/test_voice_ownership.py:51-103`: an "integration" test that monkeypatches the project's own `sockets.connect`, `peer.send` and `dictation.transcribe`. One of 107 such files. Codex-era habit.
5. `src/hermes/cli/table/__init__.py:16`: help epilogue still advertises `--tui`, `--cli` (classic REPL) and `dashboard ... (port 9119)` against S1/R22. Main's text kept verbatim.
6. `src/hermes/cli/commands/dashboard.py:13`: the deprecation message points users at `hermes --tui`, which the operator said should not exist.
7. Ratchet overruns at HEAD (`scripts/lint/slop.py --check`): `hermes.store late_import 18 > 10`, `hermes.tools module_state 5 > 0`, `hermes.plugins module_state 2 > 0`, `hermes.slash module_string 32 > 24`. These are unowned module globals and string-named internals added in the Codex era.
8. `DECISIONS.md:103-104` and `ARCHITECTURE.md:29,52`: governing documents that contradict the operator (structural slop in the documents, which agents read as rules).

## Not checked

- I did not run any test suite. The full-suite figures (`35a360e64a`, `8d4a2fc2fb`) are reported from DECISIONS.md and RELEASE.md.
- I did not classify all 862 Codex commits into fixes and non-fixes, so the share of fixes with a recorded reproduction is inferred, not measured.
- I could not date A-11 (equal weighting) against commit times. The Astra file has no timestamps, so the "desktop-heavy after A-11" claim stays inferred.
- I did not compare monkeypatch targets one by one to separate patches of the project's own modules from patches of `os`, `sys` and `httpx`. The top targets include both.
- The TS type ratchet (`scripts/lint/ts_types.ts`) and `just check` were not run (they need bun and a build; other audits were running).
- I did not open `_refs/notes/operator-structure-findings.txt` or the home-b URL in input 77 ("this has some more"). That URL is private and outside my sandbox, so any further operator rules it holds are not in this ledger.
- Whether `hermes skills install` actually installs a skill: I checked only that `--help` exits 0.
- The CLI ran via `n.sh`, which runs the main checkout's working tree (26 uncommitted files), not a clean HEAD export. It was used only for the `dashboard`, `acp --help`, `skills install --help` and `--tui` probes, in an empty scratch home.

## Open questions for the operator

1. Help text: keep main's epilogue byte-exact (R7), or let it drop `--tui`, `--cli` and `dashboard` (R22, S1)? (C1)
2. Is the Python line REPL acceptable as the non-TTY fallback only, or must it go entirely? (C2)
3. Should red quality ratchets block integration, or only be reported? (C7)
4. Does "optional-skills kinda isnt really a big thing" mean keep `hermes skills install` working (the current reading) or something weaker?
