# Plan: formal models (rewrite goal 4)

Lead: formal agent. Worktree `/home/dev/workspaces/_refs/wt/formal` (branch `rw/formal`), writes only
under `formal/`. Worker brief: `/home/dev/workspaces/_refs/notes/briefs/FORMAL.md` (directory layout,
README headings, replay rules, size budget). Runner: `formal/run.sh` reads `formal/<m>/expect.tsv`.

## Method

1. Per target: read bug-class report + arch section 4 + baseline code; pick the invariant and the
   smallest state that exhibits it.
2. Old spec = the code as it behaves (one action per indivisible code step, `path:function`).
   Old cfg checks one invariant and must fail. Shortest path from statechart `chart-old/report.md`.
3. Replay the path on the real baseline code (`replay_old.py`, via `b.sh`). Not reproduced means the
   model is wrong, or the finding is marked `model-only, not reproduced`.
4. New spec = the ARCHITECTURE.md design with the invariant holding by construction; same invariant
   name; must pass. Chart from statechart into `chart/`.
5. Lead re-runs `formal/run.sh <m>` and the replay, then commits/fixes and fills `formal/INVARIANTS.md`.

Concurrency: at most 3 worker agents at a time, one model dir each; lead takes one target itself.

## Checklist

| # | Target | Dir | Owner | Status |
|---|---|---|---|---|
| 0 | run.sh, brief, plan, INVARIANTS.md skeleton | `formal/run.sh` | lead | done (2d21f8bc8c) |
| 1 | Turn loop tool-call pairing (AC1 AC2 AC8 AC10) | `turn_tool_pairing` | worker wave 1 | done (be8b277502), lead re-ran run.sh + replay: ok, REPRODUCED |
| 2 | Prompt-cache prefix immutability (AC3 TS08) | `cache_prefix` | worker wave 1 | done (e0405f4cae), lead re-ran run.sh (24 s) + replay: ok, REPRODUCED x4 |
| 3 | Persistence authority, FTS sync, recovery (C02 C04 C07 C08) | `persistence_authority` | worker wave 1 | done (a5c1f8bd58), lead re-ran run.sh + replay: ok, 7/7 REPRODUCED; C08 left to a property test |
| 4a | Gateway busy/queue/interrupt, generation fence, busy claim, event seq (GD-08 GD-09 T9 T5) | `gateway_session` | lead (salvaged) | done (e23d16d98a specs+replay, 211dddbb65 README+rows): run.sh ok, REPRODUCED x6 |
| 4b | Gateway inbound dedupe across reconnect, ambiguous write, token lock (GD-04/11 GD-06 GD-13) | `gateway_delivery` | worker wave 2 | done (a4f192c68c), lead re-ran run.sh + replay: ok, REPRODUCED x3 |
| 5 | pm install, generation switch, update lock/marker (PM-01 02 03 05) | `pm_generation` | lead (salvaged) | done (b4a195ace4 specs, b869823512 replay, 1dd5e548bd charts, 190cb511ae README+rows): run.sh ok 11 runs; REPRODUCED x5 (PM-01 a+b, PM-02 a+b, PM-03 side envs). PM-05 not modeled (in README Left out) |
| 6 | Cron at-most-once per occurrence (CRON-5 6 8) | `cron_occurrence` | worker run 2 | done (4a5d920191, c17b7b7bca, fd8b5309ad; rows af97771886): lead re-ran run.sh ok + replay REPRODUCED x3. CRON-5 `ticksim dup` does not double fire under the real built-in tick; it does under an external provider's misfire sweep |
| 7 | Profile lifecycle vs stale writer (PP-03) | `profile_lifecycle` | lead | done (1e4a4fadc5): both old cfgs fail, both replays reproduce, new passes |
| 8 | OAuth single-use refresh, pool merge (OAUTH-SINGLE-USE-REFRESH, POOL-STATE-MERGE) | `oauth_refresh` | worker run 2 | done (216e153fd6, a0bb0fea01, f632ee0c5d; rows af97771886): lead re-ran run.sh ok + replay REPRODUCED x4; OAuth breaks only with a crash mid-refresh; `OAuthRefreshNew_Limit` is an expected fail (documented limit) |
| 9 | Onboarding/startup, Electron lifecycle (desktop-electron s4, T19) | `desktop_lifecycle` | worker run 2 | done (84ee266e3e, 5c26b003b0, 690db231dc, a81849de55; rows committed): lead re-ran replay REPRODUCED x3 (bun). (c) ensure idempotence holds, (d) onboarding no counterexample; not modeled. Worker slip: bun auto-installed electron into ~/.cache/electron/c6c5d... once |
| 5b | pm restart/pause obligations (PM-05) | `pm_obligation` | worker run 2 | done (fa89be584e, 13198940b7, 15ce362b9c; rows committed): lead re-ran run.sh ok + replay REPRODUCED x2 (bare gateway left pending, record retired, SIGKILL before host obligation) |
| 10 | Kanban status + dispatcher claim (KB-1..5, C17) | `kanban_claim` | lead | done: KB-2 + KB-1 reproduced, AtMostOneOpenRun holds at row level |
| 11 | `formal/INVARIANTS.md` filled, full `formal/run.sh` green, final report | | lead | done (c01c42ed16): clean-shell run.sh all 12 models ok in 41 s; 42 invariants = 42 rows (36 reproduced on real code, 4 hold, 2 new-only); summary, ARCHITECTURE additions, not-modeled list |

## Resume after host crash (run 2)

- Clean-shell `formal/run.sh` on the 6 committed models: all ok in 16 s (same verdicts as committed).
- In flight at crash: `gateway_session/` (specs, cfgs, charts, view, replay, expect.tsv; no README) and
  `pm_generation/` (UpdateLock old/new + cfgs, GenerationGcOld.tla, TreeSwitchOld.tla; no expect.tsv,
  no replay, no README). `cron_occurrence/` never reached disk: restart from scratch.
- gateway_session: run.sh ok (10 runs, 2 s); replay prints REPRODUCED x6, exit 0. Needs README + rows.
- Order now: gateway_session README+commit (lead) -> pm_generation (lead) ; workers: cron_occurrence,
  oauth_refresh (max 2 at once) ; then desktop_lifecycle ; then row 11.

## Log

- statechart cannot read specs that EXTEND Sequences/FiniteSets (XML comment tokenizer); workaround in `formal/_lib/`, noted in the brief.
- profile_lifecycle (lead): `ok ProfileLifecycleOld=fail:NoResurrection (27); Old_StaleWrite=fail:NoStaleWrite (28); New=pass (33)`. Replay reproduces both on real create/delete/MemoryStore. The audit hook's own check-then-mkdir TOCTOU is not reachable by any production writer found, so it is not modeled; the reachable path is a raw `Path(home/sub).mkdir(parents=True)` writer inside create's clear-to-publish window.

- Run 2 finished: all checklist rows done. Open items for others: ARCHITECTURE.md additions listed in formal/INVARIANTS.md; desktop worker's bun auto-installed electron once into ~/.cache/electron/c6c5d... (outside the allowed trees, left in place).
