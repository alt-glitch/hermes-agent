# Brief for a formal-model worker (one model directory per worker)

You build ONE TLA+ model directory for the hermes-agent rewrite's formal goal: take one
load-bearing implicit invariant, model the ORIGINAL code as it actually behaves (expected to
FAIL where the old code has the bug), find the counterexample, replay it on the real old code,
and model a NEW design in which the invariant holds by construction (expected to PASS).

Read first, in this order: `/home/dev/workspaces/_refs/notes/briefs/COMMON.md` (trees, rules,
tools), `/home/dev/.claude/skills/statechart/SKILL.md` (in full), then
`/home/dev/workspaces/_refs/wt/formal/ARCHITECTURE.md` (the target design; your NEW model must be
a design the rewrite leads can build to, phrased in its nouns: `Transcript`, `ToolSurface`,
`Lease`, `FileLock`, `atomic_write`, `(job id, scheduled instant)` uniqueness, etc.). Then the
bug-class report sections and the arch survey section 4 your kickoff names. Read baseline code to
confirm every claim; the reports can be wrong.

## Where you write

- Worktree `/home/dev/workspaces/_refs/wt/formal` (branch `rw/formal`). You write ONLY under
  `formal/<your-model>/`. Never touch `formal/run.sh`, other model dirs, or anything else.
- Scratch goes under `/home/dev/workspaces/_refs/tmp/formal/<your-model>/`.
- Commit small, only your own paths, by name: `git -C /home/dev/workspaces/_refs/wt/formal add
  formal/<m>/... && git -C ... commit -m "formal(<m>): ..." -- formal/<m>`. If git reports
  `index.lock`, wait a few seconds and retry (other workers share the tree). Never stash, reset,
  rebase, checkout, clean, `add -A`, or push.
- Never edit the baseline tree. Never write to `~/.hermes`.

## What the directory must hold

```
formal/<m>/
  <Model>Old.tla  <Model>Old.cfg     # old design as the code behaves; cfg checks TypeOK + ONE target invariant
  <Model>Old_<Case>.cfg ...          # optional: one more old cfg per further invariant/counterexample
  <Model>New.tla  <Model>New.cfg     # new design; cfg checks TypeOK + EVERY invariant; must pass
  <Model>NewChart.cfg                # only if <Model>New.cfg exceeds 500 distinct states (chart budget)
  expect.tsv                         # one line per TLC run: <spec.tla> <cfg> pass|fail:<Invariant>
  view.mjs                           # statechart view: operator words for states and arrows
  chart/                             # statechart output for the NEW model (chart.mmd, report.md, ...)
  chart-old/                         # statechart output for the main OLD cfg (report.md has the shortest path)
  replay_old.py (or .ts)             # drives the REAL baseline code through the counterexample steps
  README.md
```

- `expect.tsv` example: `ToolPairingOld.tla ToolPairingOld.cfg fail:EveryCallAnsweredOnce` and
  `ToolPairingNew.tla ToolPairingNew.cfg pass`. `formal/run.sh <m>` runs exactly these lines and
  must print `ok` for your model. Run it before you finish.
- Same invariant NAME and the same meaning in old and new specs, so the new pass is comparable.
  Never weaken an invariant to make it pass. Model the new design honestly: if it needs an
  assumption (a lock, a uniqueness constraint), make it a guarded action, not an axiom.
- Write `Next` as a disjunction of named actions, each named after what happens
  (`ProviderReturnsToolCalls`, `UserInterrupts`, `CompressorRuns`); end states get a labeled
  no-op action so `NoDeadlock` stays meaningful, or set `CHECK_DEADLOCK FALSE` and say why.
- Size: each TLC run under ~15 s with `-workers auto` (run.sh's setting); the whole repo run must
  stay a few minutes. Keep constants tiny (2 processes, 2 calls, 1 crash) and use a `CONSTRAINT`
  where needed. The NEW chart config must be at most 500 distinct states or statechart draws no
  chart; aim for 20 arrows or fewer via `view.mjs`.
- TLA+ tools: `JAVA=/home/dev/workspaces/_refs/_tools/java/bin/java`,
  `TLA2TOOLS=/home/dev/workspaces/_refs/_tools/tla/tla2tools.jar`. Raw TLC: `$JAVA -cp $TLA2TOOLS
  tlc2.TLC -noGenerateSpecTE -metadir <scratch> -config X.cfg X.tla`. Statechart:
  `JAVA=... TLA2TOOLS=... /home/dev/.claude/skills/statechart/scripts/statechart X.tla --config
  X.cfg --view view.mjs --out <new empty dir>` (run it on the NEW cfg into `chart/`, on the main
  OLD cfg into `chart-old/`; regenerate by deleting the dir first). Do not leave `states/` or
  `*_TTrace_*` files in the model dir.
- statechart fails with `Cannot read properties of undefined (reading 'tag')` when the spec
  EXTENDS `Sequences` or `FiniteSets` (its XML reader trips on those modules' comments). Either
  avoid them (functions over `1..N`, your own `Card`), or run statechart from a scratch dir that
  holds copies of your spec, cfg, view and `formal/_lib/*.tla` (comment-stripped standard
  modules), with `--out` pointing at your model's `chart/` dir.

## Replay: a counterexample counts only when the real old code reproduces it

`replay_old.py` drives the actual baseline code (`/home/dev/workspaces/_refs/hermes-baseline`)
through the same steps as the TLC trace, one step per action, and prints each step in the code's
words. Last line: `REPRODUCED: <Invariant> ...` (exit 0) or `NOT REPRODUCED: <Invariant> ...`
(exit 1). Run it as:

```
V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/<m>/home-$RANDOM /home/dev/workspaces/_refs/b.sh $V/python /home/dev/workspaces/_refs/wt/formal/formal/<m>/replay_old.py
```

(`b.sh` puts the baseline tree on `PYTHONPATH` and points `HERMES_HOME` at `BENCH_HOME`; create
every other temp dir under `/home/dev/workspaces/_refs/tmp/formal/<m>/`.) The test venv named in
the bug-class reports has pytest if you need fixtures. Bug-class reports name existing repro
scripts under `/home/dev/workspaces/_refs/tmp/`; adapt them, but the replay must be
self-contained in your directory. Use real imports and real functions; patch only true externals
(network, provider HTTP, the clock, a crash point) and say in the README what you patched and why.
Interleavings across processes or threads: drive them deterministically (two real objects or two
real subprocesses stepped in the trace's order, or a patched hook at the exact line where the
model splits the step). If the replay does not reproduce, the model is wrong until proven
otherwise: fix the model, or mark the finding `model-only, not reproduced` in plain words.

## README.md headings (in this order, plain words, evidence pointers `path:line` into the baseline)

1. `# <m>: <title>` then one line naming the bug-class ids covered.
2. `## Invariant` one plain sentence per invariant (with its TLA+ name).
3. `## Harm` one sentence per invariant: what the user loses when it breaks.
4. `## Old code ↔ actions` table: TLA+ action | old code `path:function` (`path:line`) | what it does.
5. `## Bounds` constants, constraints, state counts from run.sh.
6. `## Left out` what the model abstracts away or does not cover.
7. `## Old design counterexample` TLC verdict, then the shortest path as numbered steps in the
   code's words (from `chart-old/report.md`).
8. `## Replay on the real old code` the command, its output (trimmed), and the verdict:
   reproduced, or `model-only, not reproduced` and why.
9. `## Design rule` the rule that removes it by construction, how `<Model>New.tla` encodes it,
   and which ARCHITECTURE.md element it maps to (or what ARCHITECTURE.md must add).
10. `## New design chart` the Mermaid text of `chart/chart.mmd` in a ```mermaid block, plus any
    steps the view hides.
11. `## Property test` the generative test (Hypothesis / fast-check) that should guard the
    rewrite's real code for this invariant, naming the bug-class id.
12. `## Coverage` baseline files and functions modeled, at commit 770108ef16; and the
    regenerate commands.

## Final message (at most 25 lines)

Model dir, run.sh line, each counterexample and whether the replay reproduced it, and one
markdown table row per invariant for `formal/INVARIANTS.md`:
`| <Invariant> | <m> | <bug-class ids> | <old verdict: reproduced on real code / model-only / holds> | <new verdict> | <property test> |`
