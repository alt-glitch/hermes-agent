# Plan: types-ts (type discipline for the TypeScript tree)

Lead `types-ts`. Worktree `/home/dev/workspaces/_refs/wt2/types-ts`, branch `rw/types-ts`, from 59798bfea8
(main + desktop renderer, desktop main, rpc merges). Owns `packages/wire`, `apps/desktop/ipc`, `apps/tui`,
`apps/desktop/main`, `apps/desktop/preload`, the rules below, `scripts/lint/ts_types.ts` and the oxlint
config. Not mine: `apps/desktop/src` (the renderer lead builds there this round); I only make the
mechanical follow-up edit there when a `wire` or `ipc` type it uses changes, in the same commit.
Scratch and evidence: `/home/dev/workspaces/_refs/tmp/types-ts/`.

## Merge points

- **`484e6e4947` can be merged: `apps/desktop/main` and `preload` (slice 6), the two terminal UI fixes (slice 7),
  `apps/tui/src/app/app.ts` split and `main/updates/` (slice 8)** (2026-12-11). `just check` green at this commit
  (`_refs/tmp/types-ts/check-final.log`: desktop 148, TUI 47). `just typecheck`, `just lint` (rules 2-4 now
  fail in main and preload too), `just fmt-check`, `just types`; desktop 148 pass; TUI 47 pass; TUI judge
  `MATCH: 80 of 82` (was 78; `_refs/tmp/types-ts/judge-split.log`; left: `pickers/01-model`, `model-steps/01-global`,
  the model lead's); main-process e2e `./tests/e2e` at this commit 184 pass, 4 skip, 2 fail under load average 33, both
  pass alone (pet window, SSH host; `_refs/tmp/types-ts/desk-e2e-final.log`; the run before, at a96b502221, failed three
  other tests that also pass alone: timing); renderer e2e 41 pass, 1 skip (`_refs/tmp/types-ts/renderer-e2e.log`).
  desktop-main counts: casts 78 -> 3 (each with a `SAFETY:` reason), `Record<string, unknown>` 47 -> 0, `JSON.parse`
  17 -> 0. For the renderer lead: no file of yours changed; what is new and the cast patterns replaced are in
  `plans/desktop-ui.md` ("Second merge point"). New in `@hermes/desktop-ipc`: `s.parseJsonText`, `s.jsonObject`,
  `s.record`, `s.someOf`, `s.withDefault`, `s.tagged`, `s.unknown`, `DEFAULT_PROFILE`; the `./schema` subpath
  (the schema module alone, for small bundles). `Node` (schema descriptions) has two more variants, `unknown` and
  `record`: a switch over `node.type` must list them.
- **`257d66e0c2` can be merged: `packages/wire`, `apps/desktop/ipc`, the lint, `apps/tui`** (2026-12-11).
  `just check` green (desktop 148 pass, TUI 47 pass; under load `tui/tests/integration/selection.test.ts`
  and `desktop/tests/e2e/app.test.ts` "round trip: window.openInstance" each failed once and pass alone
  three times and once: timing, not this change). Main-process e2e `./tests/e2e`: 185 pass, 1 fail
  (that same openInstance timeout; 147 of 147 pass in `app.test.ts` alone). For the renderer lead: no
  file of yours changed; new things you can use: `isId`, `parseId`, `parseJson`, `isJsonObject`,
  `isJsonArray`, `field`, `decode(name, value)`, `EventKind`, `EventOf<K>` from `@hermes/wire`;
  `s` (the schema combinators, now with `brand`, `union`, `looseObject`, `isOneOf`, `isRecord`),
  `isProfileId`, `parseProfileId`, `isChannelName`, `readBootFacts` from `@hermes/desktop-ipc`.
  Changed under you: `wire`'s `check`/`parse` are `assertShape`/`decode` (you used neither);
  `Bridge.pathForFile` takes a `File`.
- `f54d4c565d`: wire and ipc alone (before the lint and the TUI).

## The rules (one page, for the operator and every TypeScript lead)

Each rule names where it comes from: TS = `typescript-best-practices`, TSD = `principle-type-system-discipline`.

1. **Brands for ids and other semantic primitives** (TSD "brand semantic primitives", TS "Branded types").
   A session id, a message id, a request id, a profile id, a connection id are different types:
   `string & { readonly __brand: 'SessionId' }`. The wire's brands are generated from the Python
   `NewType`s. A brand is made in one place only, by a guard that checks (`isId('SessionId', text)`,
   `text is SessionId`) or a parse function built on it that returns `SessionId | null`; fresh ids
   (`newRequestId()`) go through the same guard. Never `as SessionId`.
   Before (`apps/tui/src/app/commands.ts`): `client.call('sessions.delete', { session: id as SessionId })`.
   After: `const session = parseId('SessionId', id); if (session === null) return say(app, 'not a session id')`.
2. **One parse function at each entrance; inside, trust the type** (TSD "external data is untyped until
   parsed", TS "Boundary validation", "Schemas before guards"). The entrances and their one function:
   - the WebSocket and stdio wire: `WireClient.receive` in `packages/wire`, which decodes every frame,
     result and event against the generated shapes (`decode(name, value)`); nothing else parses wire JSON;
   - Electron IPC, renderer to main: the channel's schema, run by `registerHandlers` in `main/ipc.ts`;
     main to renderer: typed by the same table at compile time, not parsed again (judgement 1 below);
   - the window's boot facts (a string in argv): `decodeBootFacts` in `@hermes/desktop-ipc`, run by the preload;
   - files in userData: `JsonFile` with a schema built from `@hermes/desktop-ipc`'s `s.*` combinators;
   - `localStorage` / `sessionStorage` (renderer): one `stored(key, schema)` read per key;
   - environment and argv: one `parse...Options(argv, env)` per process (`main/startup.ts`, `tui/src/launch.ts`);
   - the backend's stdout: one line parser per protocol (`main/backend.ts`, `tui/src/wire/backend.ts`);
   - terminal input: `tui/src/term/input.ts` turns bytes into the `Key` union.
   `Record<string, unknown>` (however spelled) and `JSON.parse` appear only inside those functions.
   Before (`main/backend.ts`): `const record = value as Record<string, unknown>; const endpoint = record['endpoint'] as Record<string, unknown> | undefined`.
   After: `const ready = Ready.parse(value); if (!ready.ok) return null` with `Ready = s.object({ endpoint: s.object({...}) })`.
3. **Variants are tagged unions matched exhaustively** (TS "Discriminated unions", "Exhaustiveness").
   One discriminant name, `kind` (the wire and the IPC table already use it). A `switch` over a wire or
   channel union lists every kind; kinds a client ignores share one `case` arm that does nothing; the
   default arm is `const _exhaustive: never = x` (the skill's form, inline, no helper). So a new event
   kind from the method table is a compile error in every client.
   Before (`apps/tui/src/model/prompts.ts`): `switch (event.kind) { case 'prompt.opened': ... }` (18 kinds unhandled, silently).
   After: the same arms, then `case 'text.delta': case 'turn.started': ...: return` and `default: { const _exhaustive: never = event; return _exhaustive }`.
4. **No `as` except `as const`** (TS "No `as` casts", "Narrowing hierarchy", "`satisfies` over `as`").
   What replaces each cause: a brand cast → the brand's guard (rule 1); a cast on parsed JSON or a
   hand-narrowed `Record` → the entrance's decoder (rule 2); a cast to a union member → a discriminant
   `switch`, `in`, or a guard that checks (`isChannelName(name)`, `isOneOf(VALUES, x)`); a literal that
   should match a type → `satisfies` or an annotation; a caught error → `error instanceof Error`,
   `errorMessage(error)`, `isErrno(error, 'ENOENT')`; a DOM or Electron value → `instanceof` or the
   API's own typed overload. What is left (none expected outside the decoders' cores) carries
   `// oxlint-disable-next-line typescript/consistent-type-assertions -- SAFETY: <why>` and is counted.
5. **Optional fields only for independent absence** (TS "Discriminated unions", "Constructive modeling").
   `title?: string` is fine; `status` plus `error?` plus `result?` is three states pretending to be
   one: write `{ kind: 'done'; result } | { kind: 'failed'; error }`. Records the server sends carry
   every field (null for "none"), as the generator already writes them.
6. **Errors**. An expected failure is a value: decoders return `Parsed<T>` (`{ ok: true; value } |
   { ok: false; error }`) or `T | null`; callers branch on it. Throw only for a programmer's mistake or
   to reject a promise the caller awaits (`RpcError`, with a `kind` union). `catch (error)` is
   `unknown`; narrow it with `instanceof`.
7. **Files and directories** (operator's structure rule, the same as the Python half: plain names,
   directories by domain, a checked public surface). File names are kebab-case and name the thing they
   hold; about 800 lines at most (`apps/tui/src/app/app.ts`, 1,230 lines, is split); a directory of
   more than about fifteen files gets subdirectories by domain. A package (`@hermes/wire`,
   `@hermes/desktop-ipc`) has one entry, `index.ts`, that other packages import; inside an app, import
   the file, no barrels. Generated code is only `packages/wire/src/contract.ts`. Tests live in
   `tests/{property,integration,e2e}`.
8. **What the lint enforces** (`.oxlintrc.json`, `just lint`, now `--type-aware` through tsrs-lint):
   `typescript/consistent-type-assertions` with `assertionStyle: never` (every `as` but `as const`),
   `typescript/no-restricted-types` on `Record<string, unknown>`, `typescript/switch-exhaustiveness-check`,
   `typescript/no-floating-promises`, `typescript/no-misused-promises`, `typescript/await-thenable`,
   `typescript/only-throw-error`, `typescript/no-unnecessary-type-assertion`, `typescript/no-unsafe-*`,
   `no-explicit-any`, `no-non-null-assertion`. In the renderer (not mine this round) the cast and record
   rules start as counted, not failing: `scripts/lint/ts_types.ts` holds its counts under a baseline
   that may only shrink. What no lint rule sees and the script counts: `JSON.parse` outside the
   entrances, optional fields, `never` checks, `satisfies`, brands, files over 800 lines, disable comments.

## Judgements for the operator

1. Main to renderer IPC payloads are not parsed again at run time. Main builds them in typed code
   (`Handlers` makes a wrong result a compile error); both sides ship in one build. `opencode` decodes
   both directions because Effect RPC does it for free; Electron's security guide asks only that main
   validate what renderers send and who sent it. Writing schemas for ~107 result and push types buys
   no check the compiler does not already make. The boot facts are the exception (a string in argv).

## Restatement (before the wave)

The TypeScript side is four programs and two contracts: the terminal UI (Bun/Node, talks to the
backend over stdio), the Electron main process (files in userData, the backend's stdout, argv, the OS),
the preload (a sandboxed forwarder), the renderer (React, talks to the backend over a WebSocket and to
main over IPC); the contracts are `@hermes/wire` (generated from the Python method table) and
`@hermes/desktop-ipc` (the one channel table). Inputs that are not ours: wire frames, IPC calls from
a renderer, files on disk, argv and environment, child stdout, key bytes. The work must never change
what a user sees (judges below) and must not slow the first frame or a 2,000-message replay. What is
hard: the renderer is being written at the same time by another lead, so every type change in `wire`
and `ipc` has to land quickly and keep the renderer compiling; and the decoder cores need one honest
place where an unknown becomes a typed value without a lie.

## References read (what I took, what I rejected)

- `opencode` (`.oxlintrc.json`, `script/oxlint/anti-slop/rules/require-safety-comment-for-type-assertion.ts`,
  `no-unsafe-dictionary-type.ts`, `packages/schema/src/{workspace-id,environment}.ts`,
  `packages/desktop/src/{preload/index.ts,shared/ipc-rpc/window.ts,shared/window-bootstrap.ts}`,
  `packages/gui-plugins/src/browser/ipc.ts`). Took: brands made by a schema that checks
  (`Schema.brand` + pattern, `make` validates); a cast only with a `SAFETY:` reason, enforced by lint;
  `Record<string, unknown>` banned past the boundary as a lint rule; types derived from the schema
  (`typeof X.Type`). Rejected: adding Effect for this (our two decoders already exist and work; a
  dependency of that weight for IPC alone is not argued by anything we lack); decoding main-to-renderer
  payloads (judgement 1; opencode's own boot argument is `JSON.parse` trusted the same way).
- `oh-my-pi` (`packages/coding-agent/src/modes/rpc/wire/{index,dsl,frames}.ts`, `rpc-wire.generated.ts`):
  one schema source generates the client's types and decoders, unknown variants decode to an
  "unknown" fallback for forward compatibility. Took: keep generating `@hermes/wire` from the Python
  table, extend it (a name-to-type map so `decode` is typed without a generic lie, brand list), keep
  skipping unknown event kinds while keeping order. Its `.oxlintrc.json` turns most type rules off: rejected.
- `effect` (`packages/tools/oxc/oxlintrc.json`, `.oxlintrc.json`): correctness, suspicious and perf as
  errors, `no-unnecessary-type-assertion`, `consistent-type-imports`, a JS plugin for repo rules. Took
  the categories and those rules; we already had most.
- `executor` (`.oxlintrc.jsonc`): repo rules as an oxlint JS plugin, `ban-ts-comment` on product code,
  per-directory overrides with a reason each. Took the per-directory override pattern for the renderer.
- `pi-mono` (`biome.json`, `tsconfig.base.json`, `packages/coding-agent/src/core/`,
  `modes/interactive/interactive-mode.ts:4269`): kebab-case files, one `index.ts` per package,
  `const _exhaustive: never = message` inline. Took the naming and the inline never form.
  Its lint turns `noExplicitAny` off: rejected.
- `electron` (`docs/tutorial/security.md` §17 and §20, `docs/tutorial/context-isolation.md` "Usage with
  TypeScript"): validate the sender of every IPC message, never expose raw `ipcRenderer`, type
  `window` with a declaration. Already true here (`main/ipc.ts`, `preload/index.ts`, `ipc/window.d.ts`); kept.
- `fx` is Zig: nothing for TypeScript.
- Errors: the references split. Effect and executor make errors values everywhere; pi-mono throws
  (287 `throw new` in `coding-agent/src`) and uses `{ ok }` results at parse points. Took the middle
  (rule 6): values at boundaries and for expected failures, throws for bugs and promise rejection.
- Schemas: no reference argues for replacing ours. The wire's generated shapes are the omp pattern;
  the ipc combinators are a 160-line subset of what Effect Schema / zod give, with inferred types. Kept
  both; extended (typed `decode`, `s.brand`, `s.oneOf`, a lenient `s.withDefault` for userData files).

## Counts (scripts/lint/ts_types.ts; tests, judges' fakes and contract.ts not counted)

Before, at 59798bfea8 (`_refs/tmp/types-ts/counts-before-59798bfea8.md`, every cast with its cause in
`casts-before-59798bfea8.tsv`). The tree is larger than the brief's 184 files: 274 counted files, 41k lines.

| metric | wire | ipc | desktop-main | tui | renderer | total |
|---|---|---|---|---|---|---|
| casts (not `as const`) | 13 | 7 | 83 | 18 | 76 | 197 |
| `as unknown as` | 0 | 0 | 2 | 0 | 4 | 6 |
| `Record<string, unknown>` | 2 | 3 | 47 | 5 | 11 | 68 |
| `JSON.parse` | 1 | 0 | 18 | 5 | 9 | 33 |
| lint disables | 0 | 2 | 20 | 4 | 12 | 38 |
| files over 800 lines | 0 | 0 | 0 | 1 | 0 | 1 |
| `satisfies` | 0 | 0 | 0 | 0 | 0 | 0 |
| `never` checks | 0 | 0 | 0 | 0 | 0 | 0 |

| cast cause | wire | ipc | desktop-main | tui | renderer | total |
|---|---|---|---|---|---|---|
| brand | 4 | 1 | 9 | 7 | 27 | 48 |
| union-narrowing | 1 | 3 | 9 | 2 | 9 | 24 |
| parsed-json | 0 | 0 | 8 | 0 | 6 | 14 |
| untyped-input (hand-narrowed `Record`, arrays) | 3 | 1 | 37 | 3 | 20 | 64 |
| caught-error | 2 | 0 | 9 | 5 | 0 | 16 |
| upstream-or-generic | 3 | 2 | 4 | 0 | 9 | 18 |
| platform-edge (DOM, Electron, Node) | 0 | 0 | 7 | 0 | 4 | 11 |
| other | 0 | 0 | 0 | 1 | 1 | 2 |

Order this decides: brands and the typed `decode` at the wire first (48 + the wire's own), then the
ipc schema helpers that main's file decoders need (untyped-input + parsed-json: 78), then caught
errors (one helper), then the rest per app.

## Slices

| # | Slice | Judge | Status |
|---|---|---|---|
| 0 | `scripts/lint/ts_types.ts`, baseline, `just types` in `just check` | `just check` | [x] 3f9af277ed |
| 1 | rules page (above) and the renderer's classification in `plans/desktop-ui.md` | read by the renderer lead | [x] (notes) |
| 2 | `packages/wire`: brands with a checking guard, typed `decode`, frames decoded before use, no casts; generator emits `Types`, `BRANDS` | `just check`, tsgen `--check`, rpc tests (`test_rpc_wire_client`, `test_rpc_contract`, `test_rpc_event_order` pass) | [x] eab6626d4a |
| 3 | `apps/desktop/ipc`: `isChannelName`, `s.brand`, `s.union`, `readBootFacts`; no casts | `just check`, desktop e2e | [x] f54d4c565d |
| 4 | lint: type-aware rules, renderer override | `just lint` (0.5 s) | [x] 257d66e0c2 |
| 5 | `apps/tui`: casts, exhaustive switches | `just check`, TUI judge 78/82 | [x] 257d66e0c2 |
| 6 | `apps/desktop/main` + `preload`: decoders for files, stdout, argv; casts | `just check`, `just desktop e2e` | [x] f81c308b91 |
| 7 | TUI behavior: approval card layout; "correction redirected" | TUI judge | [x] 54001016a9, a96b502221 |
| 8 | structure: split `apps/tui/src/app/app.ts`; naming | `just check`, judges | [x] app.ts 6f784929da; `main/updates/` 484e6e4947; every file name already kebab-case |
| 9 | benches: TUI first frame, 2,000-message replay, before/after | bench logs | [x] below |

## Benches (5 alternating runs, base 59798bfea8 against 6f784929da, load average 28-34; `_refs/tmp/types-ts/bench/results-6f784929da.txt`)

| bench | before, median (range) | after, median (range) |
|---|---|---|
| wire: 2,000 event frames through `WireClient` | 15.5 ms (13.5-21.1) | 16.2 ms (12.2-20.0) |
| TUI start to first frame, 100x30 (same backend for both) | 78 ms (63-86) | 66 ms (61-88) |
| TUI start to `ready` | 998 ms (897-1281) | 938 ms (851-1019) |

Both within the noise of a machine at load 30: no regression measurable.
The desktop's first window was not benched against the base (the e2e's own line: 253-308 ms before and after).

## Log

- 2026-12-11: worktree at 59798bfea8; `just install`, `uv sync`. Base `just check` green (desktop 147
  pass, TUI 47 pass; `_refs/tmp/types-ts/check-base.log`). Probe: `oxlint --type-aware` through
  `tsrs-lint` works here and takes 0.4 s for the whole tree, so type-aware rules go in `just lint`.
- 2026-12-11 (resumed after the usage window): fast-forwarded to main 6b35754420; `uv sync`, `just install`;
  `just check` green (desktop 148, TUI 47; `_refs/tmp/types-ts/check-resume.log`). The helper for slice 6
  had committed nothing; slice 6 done by me, file by file, without a helper. desktop-main at start: 78 casts,
  47 records, 17 `JSON.parse` (`_refs/tmp/types-ts/casts-main-resume.txt`). Building blocks first:
  `s.record`, `s.unknown`, `s.parseJsonText` in ipc's schema.ts (the one `JSON.parse` for main and the
  renderer), `main/errors.ts` (`errorMessage`, `isErrno`), `JsonFile` over `JsonRecord`.
- 2026-12-11: slice 6 code done in six commits (ced34a819e..f81c308b91): desktop-main 78 → 3 casts (all
  `SAFETY:`), 47 → 0 records, 17 → 0 `JSON.parse`; main/preload override removed from `.oxlintrc.json`;
  `just typecheck`, `just lint`, desktop 148/148. Under a load average of 50 (other leads), three timing
  tests each failed once and passed alone (workspace-children, os-integration login shell). Next: `just
  desktop e2e` under xvfb, then the merge point.
- 2026-12-11: first e2e attempt invalid: `bun test tests/e2e` also picks `src/tests/e2e` (renderer suites) and
  the renderer was not built (`ERR_FILE_NOT_FOUND dist/renderer/index.html`); stopped it. Rerun as main-process
  `./tests/e2e` after `src/tools/build.ts`. Slice 7 done: approval card (54001016a9, judge 79/82), correction
  redirected (a96b502221, judge 80/82; `_refs/tmp/types-ts/judge-redirect-80.log`); main's doubled reply is an
  intended difference (`contracts/intended/REASONS.md`).

## From the overall lead (2026-12-11, 13:50 UTC): the terminal UI is low priority
The operator: "I kinda don't care about the TUI... so save your tokens; also some differential in screens is quite
fixable." No new terminal UI work is to be started: no renderer bake-off, no third round, no chasing the last four judge
screens. What is already in progress in `apps/tui` finishes only where it is cheap: the type rules and lint stay (they
are tree-wide), the two small drawing fixes and the `app.ts` split are dropped unless already done. Known and accepted
as a gap for the final report: the terminal layer has been checked in one emulator only (headless xterm.js), and the
original's Ink fork carries about 100 real-terminal fixes that were never turned into tests here.

## From the overall lead (2026-12-11, 14:50 UTC): the interactive prompt and the TUI become one terminal UI
Operator's decision (FRESH.md, "One terminal front end"): `hermes.cli.repl` and `apps/tui` dissolve into one new
terminal UI; bare `hermes` opens it; no `--tui`; it is redesigned, not matched to the original. A terminal lead
(`notes/plans/terminal.md`) owns `apps/tui`, `src/hermes/cli/repl/` and their tests from now on.
For the command-line lead: stop all work on the Python REPL at once: the 24 `test_cli_repl_vs_main` failures, the three
`slash-*` REPL differentials, and your brief's item 5 (the live REPL run) are dropped; do not fix them. Everything else
in your brief stands (plain commands, the session rows, gateway on demand, the slash REGISTRY, which the new UI will
use over the wire). The `hermes` entry point stays yours: the terminal lead will ask you for the launch hand-off.
