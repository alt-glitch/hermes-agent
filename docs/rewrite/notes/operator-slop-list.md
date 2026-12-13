# The operator's list of what must NOT come across from `main` (2026-12-11, verbatim)

"The idea is to NOT port THOSE over, and the best way to do that is a ground-up rewrite from first principles."
Counts of these are "never going to be fully useful, just useful as smell": judge the design, use counts to find where to look.
The operator's fuller audit of `main` (945 findings, eleven kinds of fix, the goal) is saved as text at
`/home/dev/workspaces/_refs/notes/operator-structure-findings.txt` (read "The goal" and "Eleven kinds of fix").

Structural & Design Slop

- Reflective attribute probing (Blindfold Wiring): dynamic attribute lookups and signature inspection probing internal objects — signals a missing typed data shape or protocol.
- Implicit coupling & unowned module globals: shared mutable dicts, env vars, or module-cache keys with no single owner.
- Cross-surface duplication: same behavior re-implemented per surface (CLI, TUI, Desktop, Gateway, Web), repeated retry loops, hand-kept registries.
- Shotgun surgery: one logical change requiring edits across N files (git co-change clusters).
- Layer-first folders & layering violations: grab-bag utils/, helpers/, types/ mixing unrelated systems; edges crossing the layer matrix; giant import cycles defeating diff-based test selection.
- Late & cyclic imports: function-level imports, mutual 2-cycles, and back-edges (e.g. agent/* importing run_agent).
- Mixins, pass-through wrappers, multi-shape functions & god-files: files > 2,000 lines, CC > 20, functions > 300 lines, mixin hierarchies, _forward wrappers, or mode/raw/includeDetails flags changing return shape.
- Implicit state machines (flag soup): classes with 10+ mutable boolean/status fields where a closed enum or discriminated union belongs.
- Validation & error handling away from the boundary: runtime type checks and broad catch-all / silent-pass exception handlers buried inside internals instead of parsing once at I/O entry.
- String-named internals & path hacks: module paths written inside strings (dynamic imports, TS/Docker/Nix naming Python internals), __file__ repo-root math, sys.path edits, multiple ways to spawn Hermes, argv-substring process checks.
- Workaround-comment debt: workaround, hack, temporary, legacy, or band-aid comments — triaged after reshaping via /no-comments into delete, refactor, or encode as type/test.
- 90-day fix churn: high count of recent fix commits touching the region.

Hot-Path Performance & Runtime Hygiene

- Sequential independent awaits (or serial blocking thread calls) that can run concurrently.
- SQLite whole-row & JSON-blob reads: fetching entire rows to read 1-2 columns, or hot reads of one key from a large JSON column in state.db instead of a real column.
- Repeated regex compilation & URL parsing: compiling regexes inside functions or loops; parsing full URLs where a string check suffices.
- Repeated ad-hoc Lock + dict + TTL caches instead of one shared SingleFlightCache, and unbatched per-item startup network probes.
- Import-time I/O & heavy cold import graphs: plugin or filesystem I/O at module import time.
- Async & hang hazards: blocking file/path/config I/O inside async functions, missing timeouts, deprecated loop lookups, dangling tasks, catching Exception instead of BaseException on gather results.
- Profile-scope leaks, config truthiness & log hygiene: hardcoded ~/.hermes, import-time env/home/config capture, bare threads dropping ContextVars, child envs copied from the launch environment, bool of config strings, verbatim user content/PII logged at INFO+.

Test, CI Tax & TypeScript Boundary Slop

- Tests guarding the past, nothing, or private implementation: change-detector tests, mock-echo unit bloat, constructor-bypass hacks.
- Pooling / isolation polluters: leaked module globals, module-cache mutations, Vitest module resets / shared nanostore leaks forcing per-file forkserver or isolate: true, wall-clock sleep flakes.
- Dynamic-import TIA blind spots: string/magic discovery seams that make static affected-test selection go blind.
- TypeScript boundary slop: missing Zod parsing at I/O, non-discriminated unions, as type casts, module mocking in Vitest, leaking Electron main/preload/renderer boundaries, oversized React components.

Proof Standards (Per Wave)

1. Fix-commit replay (eliminates planted-bug selection bias): sample 5 distinct behavioral fix commits from the region's 90-day git history (including at least 1 fault path and 1 security guard when present), revert each production hunk one at a time, prove the slim real-I/O suite fails RED, restore cleanly, and cite the 5 SHAs + failing tests in the PR.
2. Branch coverage non-regression: --cov-branch >= 75% (or within 5% of baseline) via real wire fault injection; list any unreachable OS-only fallback branches.
3. Pooled-worker leak proof: 3x shuffled single-process pooled pytest across all surviving region suites (0 failures, 0 leaks) + python scripts/check green.
4. Honest denominators: always state timing/CPU ratios with their exact before/after scope.

## Smell scan of the rewrite at 8cec459d75 (the overall lead; indicators, not verdicts)
src/hermes, 840 files: imports inside a function 1,262; module paths in strings ('hermes.x.y:name') 249; module
`__getattr__` lazy exports 3; `TYPE_CHECKING = False` 6; isinstance() 3,369; getattr() 298; hasattr() 25;
`except Exception`/bare 216 (6 swallow silently); threading.Thread( 43; importlib.import_module( 23; os.environ read
outside core 40; `__file__` 40; workaround-style comments 13; sys.path edits 0; functions over 150 lines 0; files over
800 lines 10 (largest generated). Tests: time.sleep 250; monkeypatch/mock 14; imports of a private name 10.
Also known: hand-written protocol code (being replaced, plans/deps.md); `Any` 3,666 and `dict[str, Any]` 2,411.
