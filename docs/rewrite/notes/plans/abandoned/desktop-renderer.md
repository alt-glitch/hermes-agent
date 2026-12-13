# Plan: desktop-renderer (`apps/desktop/src`)

Lead id `desktop-renderer`, worktree `/home/dev/workspaces/_refs/wt/desktop-renderer`, branch
`rw/desktop-renderer`. Survey: `notes/arch/desktop-renderer.md`. Bug classes:
`notes/bugclasses/desktop-tui-state.md` (T1-T4, T7, T8, T10-T16, T21, T22, T23).

Scratch (not committed): `/home/dev/workspaces/_refs/tmp/desktop-renderer/` (old-dist build,
module graph dumps, catalog dumps, golden runs, perf runs).

## 0. Baseline facts (measured at start, commit 048d63d80b = baseline for apps/desktop)

- Source TS in `src` (non-test): 657,419 lines in 2,833 files; 79,383 blank, 79,160 comment.
  CSS 35,543. Tests in `src`: 2,206 files, 492,644 lines.
- Production renderer build (`vite build`, React-compiler cache cleared): 31.6 s wall,
  4.2 GB max RSS, 54.2 MB in 1,219 files (`tmp/desktop-renderer/old-build-1.log`).
- Production module graph (rolldown `getModuleIds`): 2,779 `src` files reached from
  `index.html`; 161 tracked non-test `src` files unreached (28k lines; most are type-only
  modules, test harnesses, debug aliases). `tmp/desktop-renderer/graph/old-modules.txt`.

## 1. Decisions

| # | Decision | Why |
|---|---|---|
| D1 | Both shells stay (classic + portal). Collapse only components whose rendered output is the same in both. | Hard contract: classic is user-selectable. |
| D2 | Keep the legacy wire adapter (`api/canonical-protocol.ts`) until the `rpc` lead's contract says canonical-only. | Not mine to decide; remote gateways of older versions are reachable. |
| D3 | Keep the in-flight crash journal (behavior: a turn survives renderer + backend death). | User-visible recovery. |
| D4 | Locale copy: one nested JSON per locale at `src/i18n/locales/<lang>.json` holding the FULL key set (untranslated keys carry the exact English value the merge renders today). Function entries become ICU-subset message strings with positional args `{0}` (the language-pack convention already used by `formatPositional`). Key type generated from `en.json` into `src/i18n/catalog.generated.ts` (`--check` mode). One loader compiles messages to functions so call sites keep `t.a.b(x)`. Non-`en` locales load lazily; `en` is static. | Brief: data files, key type from en, one loader, every locale has every key, no string changes. |
| D5 | Transcript: one pure store per `SessionRef`, keyed by wire identity (`row:<row_id>`, `sub:<submission_id>`, `turn:<turn_id>:<segment>`, `local:<id>@<anchor>`); text per segment written at its wire `offset`. Views (sidebar preview, tail cache, journal, assistant-ui repository) derive from it. | T1-T4, T14 root cause: identity rebuilt from content. |
| D6 | Goldens = DOM snapshots of every route x shell from headless Chromium (Playwright's bundled headless shell) against the real baseline backend serving the built renderer as the Webapp, fixed viewport 1440x900, locale en, dark theme, reduced motion, frozen clock. Stored in `apps/desktop/tests/golden/`. | Brief; the renderer runs outside Electron as the Webapp. |
| D7 | Old co-located `*.test.ts(x)` in `src` are deleted (they import internals and mock them). Replacements: `apps/desktop/tests/property/*.prop.test.ts` (fast-check 4.11.0, `bun test`) and the golden render suite. | Brief. |
| D8 | Type check with `tsc` (TypeScript 6.0.3, `-p apps/desktop/tsconfig.json`); lint `oxlint`; format `oxfmt`. `tsrs` 7.1.0-beta tried only if `tsc` is too slow. | Pick what works. |

## 2. Core types (data first)

```ts
// src/transcript/types.ts
type SessionRef = { owner: { connection: string; profile: string }; sessionId: string } // refKey() is the only stringifier
type MessageKey = `row:${number}` | `sub:${string}` | `turn:${string}:${number}` | `local:${string}`
type Segment = { text: string; covered: number }          // covered = highest offset applied
type Message = { key: MessageKey; role; parts; rowId?; submissionId?; turnId?; segment?; anchor?: MessageKey; ... }
type Transcript = { order: readonly MessageKey[]; byKey: ReadonlyMap<MessageKey, Message>; rowToKey: ReadonlyMap<number, MessageKey> }
type TranscriptEvent =
  | { kind: 'page'; rows: StoredRow[]; window: 'tail' | 'older' | 'newer' }
  | { kind: 'submit'; submissionId; text; attachments }
  | { kind: 'delta'; turnId; segment; offset; text }
  | { kind: 'complete'; turnId; text?; persisted?: PersistedTurn }
  | { kind: 'local'; id; anchor; message }
  | { kind: 'rotate'; from: SessionRef; to: SessionRef }
function reduce(t: Transcript, e: TranscriptEvent): Transcript   // pure, idempotent per event identity
```

`Turn` phase union replaces the busy flag set: `idle | submitting{submissionId} | streaming{turnId}
| awaiting{requestId} | settling | failed{error}`; busy is a projection of the backend snapshot.

## 3. Modules (target line budgets)

| Module | Job | Budget |
|---|---|---|
| `src/i18n/locales/*.json` | copy data, full key set per locale | ~60k data |
| `src/i18n/{message,loader,catalog.generated}.ts` | ICU-subset compiler, loader, derived key type | 0.6k code |
| `src/transcript/` | pure store + selectors | 1.5k |
| `src/lib/markdown-preprocess.ts` | parse once to mdast, prose rewrites on `text` nodes only | < 1.4k (from 1,435) |
| `tests/golden/` | harness + DOM snapshots | test |
| `tests/property/` | fast-check suites | test |

## 4. Units (ordered; tick as they land)

Resumed after the host crash (run 2, 2026-12-10 ~18:00). Merged `rewrite/first-principles` (d73be3b39d;
no conflicts, it carried nothing under apps/desktop). Structure-first order from here.

- [x] U0 Baseline: build/size/graph (scratch); goldens committed 2030cd676e (93 snapshots, every route x
      shell + `?win=` kinds, captured from old-dist; `golden.mjs compare --dist <dir>` re-runs them).
- [x] U1 Delete co-located tests in `src` and test-only harness files (39125cf78c; 2,206 files, 492,644 lines).
- [x] U2 Delete dead source, knip-proven (39125cf78c; 53 files, 6,417 lines).
- [~] U3 i18n to JSON (D4). Core catalog + redesign overlay + 4 features (portalBranch, settingsPages,
      introStock, platformIntro) in `src/i18n/locales/*.json`, key type generated (`pnpm run i18n:types`,
      `--check` in check:lint), `_keys.desktop.json` byte-identical, `tests/property/locales.prop.test.ts`.
      Proof: scratch `i18n/scripts/dump-after.ts` + `compare.py` vs `i18n/dump-before.tsv`: 61,684 leaves,
      only `composer.portalPlaceholders` differs (the before-dump printed the old function array as
      `[null,null,null]`; the converter had written nulls into the JSON, fixed to the English strings).
      Commits: see U3a-c below.
      - U3a new catalog + call sites + `git rm` src/i18n/redesign: 8fb69196b9
      - U3b `git rm` old src/i18n/*.ts (347 files, 69,462 lines): 86fde9e60a
      - golden compare of the U3a build (scratch golden-cmp-i18n.log): FAIL 24 of 93 changed. Noise check:
        the ORIGINAL build (old-dist) compared on the same routes (golden-cmp-old-subset.log) also
        fails 21 of them with the same diff sizes. The 4 routes only the new build changed are the same
        noise classes: Math.random placeholder/intro picks (not frozen by the harness), network-dependent
        update-check and catalog star counts, load timing (Loading... vs Connected, unread dot).
        No difference traces to copy. Harness gap to fix before it can gate: seed Math.random, stub
        outbound network, wait for the sidebar's session list.
      - U3d remaining 29 feature copy modules (`*-copy.ts`, list in scratch `i18n/scripts/features.json`;
        converted data already in scratch `i18n/out/core/*.json` under `feature`, install with
        `install-json.ts`) + plugin bundles (hermes-bots, kanban: converted JSON + generated types parked in
        scratch `parked/src/plugins/*`; re-add their TARGETS rows in `scripts/i18n-catalog-types.mjs`).
        Adapters to apply at call sites: convert-extra.ts ADAPTERS (agentCapability tools/skills `*Shown`,
        cloudMachines insufficient_balance formats USD at the call site).
        DONE by child (stopped externally after its last commit): 3acd1e1e07 90826529a4 6a223e648d
        205223c5d0 c4983be3a8 (features), 0f3c80025f (kanban), eff6f3cb37 (Bot Mode).
        Lead re-verified all 35 tables: compare.py 81,195 leaves; differences only
        composer.portalPlaceholders (explained) and 639 hermes-bots leaves that the before-dump had
        called with no arguments (its union bug); rendering the ORIGINAL bundles with the after-dump's
        13,923 argument tuples (scratch i18n/scripts/check-plugin-diffs.ts) differs on 0.
        Left in code on purpose: app/shell/model-picker/copy.ts (ships ko/pt too, which the 9-locale
        catalog has not; moving it would change what a ko/pt pack user sees).
- [ ] U4 T21 markdown: an earlier attempt wrote `src/lib/markdown-preprocess-code.ts` (1,673 lines, a hand
      micromark scanner, unwired, no property test yet). PARKED in scratch `parked/src/lib/` — it adds lines;
      revisit only if the fix cannot be done inside markdown-preprocess.ts.
- [x] U5 Transcript core + properties (1afdbb5074).
- [~] U6 Seams fixed by identity: T3 (4f1ffbc903), T4 (1e3ef65787), T2 (82c3ab5a23), T1 stale-page
      reply adoption (8042983d57, reply-once.prop fails on the original). NOT done: the 8 copies -> one store.
- [x] U7 T23 attachment slots (7f61dc2980).
- [~] U8 T12 (f4fde78341), T11 (2afbd58c57). Skipped T13, T7, T8 (reasons above in run-1 notes).
- [x] IPC: merged rw/desktop-electron (82ede38631).
- [x] Test entry (c9ddb7c830).
- [~] U11 Dead code: child commits 539721cb5b 841d131683 ace6609b73 bfee27ca5b + lead 2c9f005bcf (it was
      stopped mid-check), merged 5758d7971f (conflict in group-room-ui.tsx: took the deletion; also
      removed chat-items-pane.tsx, unreached, that the i18n child had edited). -3.7k lines, unused exports
      only. Graph re-run at 5758d7971f (scratch graph/now-unreached.txt): 51 unreached files, 17k lines,
      all type-only modules, generated types, e2e fixtures (src/test/*, used by e2e/core specs) or dev
      tooling (src/debug, perf-probe, short-session-hang-repro, credits-notice-demo: loaded by dev-only
      imports and scripts/perf). None is deletable without losing a used surface; U11 is closed.
      Dead code by the production module graph (rolldown getModuleIds from index.html): delete every
      unreached non-type-only `src` file, then re-run. Run-1 graph: 161 unreached files (28k lines).
- [ ] U9 Shell-duplicate collapse where rendered output is identical (golden-proven).
- [ ] U12 Transcript copies -> one store keyed by wire ids (D5), deleting the merge engine it replaces.
      Path (run 2 notes): the copies are (1) `sessionStateByRuntimeIdRef` (use-session-state-cache.ts),
      (2) `$sessionStates` view mirror (store/session-states.ts), (3) `$messages` (store/session.ts:1183,
      28 writers, 9 in use-session-actions/index.ts), (4) the assistant-ui repository
      (app/chat/runtime-repository.ts), (5) store/transcript-tail.ts, (6) store/transcript-tail-cache.ts
      (never cross-read with 5), (7) lib/inflight-turn-journal.ts (1,801), (8) the history window.
      Order: make (3) a `computed` of (2)[active] and delete its writers; fold (5) into (6) keyed by
      `refKey(SessionRef)`; then route stream deltas through `src/transcript` `reduce` and make (1)/(2)
      hold its `Transcript`, deleting use-session-actions/utils.ts merge helpers one by one, each step
      gated by the property suite + golden session routes. Needs a streaming integration harness
      (seeded backend + scripted turn) before step 3: the golden harness only renders stored history.
      textual duplication is low (jscpd: 0.88%), so the halving has to come from replacing these layers.
- [~] U10 Measurements: bundle size, build time, TTFR (5 alternating runs), LOC rows.
      At 5758d7971f (scratch build-u10.log, i18n/scripts/bundle-size.sh): cold build (compiler cache moved
      aside) 28.8 s wall, 4.14 GB max RSS (old 31.6 s, 4.2 GB; host load varied 2-20, so +-10%);
      dist 54.7 MB / 1,220 files (old 54.2 MB / 1,219: locale JSON chunks); entry chunk 272 KB both;
      static graph loaded before first paint (entry + modulepreloads) 4.09 MB -> 1.12 MB, gzip
      1.25 MB -> 0.33 MB (the 8 non-English locales are lazy chunks now). TTFR (golden.mjs ttfr, composer
      visible on `#/`, 5 alternating runs, load 3-14): old median 1,245 ms (1,104-1,386), new 1,118 ms
      (1,047-1,182), -10%. fcp reads 0 in the harness (not captured headless). Re-measure at the end.

### LOC of apps/desktop/src (scripts/metrics/loc.py kinds; scratch scripts/loc_src.py)

| After | source | note |
|---|---|---|
| baseline 048d63d80b | 694,053 | TS 657k + CSS 35.5k + html/js |
| U1/U2 + run-1 commits (HEAD before resume) | 686,706 | |
| U3a-b 86fde9e60a | 610,599 | data +80k (locale JSON, 9 x 8.3k lines) |
| U3d + U11 merge 5758d7971f | 585,363 | data 106k |

## 5. Contracts preserved and how each is checked

| Contract | Check |
|---|---|
| Every route x shell renders the same | golden DOM snapshots (U0) re-run after each unit |
| Every string in every locale | catalog dump diff (before/after) + sampled-args equality per function entry |
| `_keys.desktop.json` (language packs) | regenerated from `en.json`, byte-identical |
| localStorage keys | untouched by U1-U4; U5+ keeps keys, migration table if a shape changes |
| Plugin SDK surface (`sdk/index.ts`) | export list diff |
| Keybind action ids, deep links, slash dispositions | not touched in U1-U4 |

## 6. Bug classes encoded (property tests)

T1, T2, T3, T4, T14 (transcript core); T21 (markdown); T23 (paste order); T12, T13, T7 (U8);
locale keys/placeholders. Skipped with reasons go in the report.

## 7. Facade kept for other subsystems

`apps/desktop/electron/*` imports from `src/` (e.g. `lib/`, `i18n/en_boot` via scripts): kept
working; list grows as found.

## 8. Outside my paths

- `apps/desktop/package.json`, `pnpm-lock.yaml`: `fast-check@4.11.0` devDependency; test scripts.
- `apps/desktop/vitest.config.ts` (ui/ui-node projects removed), `vitest.setup.ts`/`vitest.node-setup.ts` deleted, `scripts/test-property.mjs` added.
- Not changed, needs an owner: CI has no bun (`.github` has no setup-bun) so `check:test:ui` needs it;
  `.github/scripts/run-workspace-checks.mjs` still lists `check:test:ui-node` cost (harmless).
- Shared `.git/hooks/pre-commit|pre-push` were (re)created by `pnpm install`'s root `prepare`
  (lefthook); I removed the ones my install created at 11:52. Other installs recreate them.
