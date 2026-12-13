# Plan: parity (the ledger of `main`'s features and their state in the rewrite)

Worktree `/home/dev/workspaces/_refs/wt2/parity`, branch `rw/parity`. Helper `parity-h` (branch `rw/parity-h`,
brief `_refs/tmp/parity/helper-brief.md`): surfaces platforms, gateway-api, acp, installers, pm,
terminal-backends, speech, browser-backends, cron; and `fixes.py` (item 5).

## Merge points
- `50f00312fb` extractors for `main`, 13 surfaces, 4,142 rows (cli 453, cli-flags 1,208, slash 246, tools 68,
  toolsets 49, providers 75, signin 11, config 976, plugin-hooks 86, env 690, skills 44, optional-skills 141,
  plugins 95), committed as `contracts/parity/main/*.tsv`. Helper surfaces (platforms, gateway-api, acp,
  installers, pm, backends, cron) and fixes: pending on `rw/parity-h`.
- `7bd16a1be6` state extraction and the first `PARITY.md` (after the layout conversion: 73fa10134b tool output,
  725da9de46 merge of rewrite/first-principles).
- `7966b512aa` the ratchet test (`tests/integration/test_parity_ratchet.py`; a broken variant, a ratchet row for
  the absent `hermes cloud`, fails it with "now absent").
- `30c7a29eaa` all 22 surfaces (helper's nine merged from `rw/parity-h` dd346620c2, module paths moved to the
  converted layout), 4,432 rows of `main`; the fix-commit bar. **This is the merge point to take.**

## Bars (rw/parity 30c7a29eaa; results: overall lead's shards run on 02ae2bd8ae, compat r2c real homes)
```
overall              6.4%|██                      | 283/4398 proven [built 1900, failing 37, absent 2168, out 34, different 10]
cli                 12.9%|███                     | 58/450 proven [built 67, failing 24, absent 291, out 3, different 10]
cli-flags            0.2%|                        | 2/1184 proven [built 515, failing 3, absent 664, out 24, different 0]
slash                0.0%|                        | 0/246 proven [built 68, failing 5, absent 173, out 0, different 0]
tools               54.4%|█████████████           | 37/68 proven [built 2, failing 2, absent 27, out 0, different 0]
toolsets             0.0%|                        | 0/49 proven [built 49, failing 0, absent 0, out 0, different 0]
providers           62.7%|███████████████         | 47/75 proven [built 28, failing 0, absent 0, out 0, different 0]
signin               0.0%|                        | 0/11 proven [built 11, failing 0, absent 0, out 0, different 0]
config               0.0%|                        | 0/976 proven [built 484, failing 0, absent 492, out 0, different 0]
plugin-hooks         0.0%|                        | 0/86 proven [built 0, failing 0, absent 86, out 0, different 0]
env                  0.0%|                        | 0/546 proven [built 356, failing 0, absent 190, out 2, different 0]
skills              88.6%|█████████████████████   | 39/44 proven [built 5, failing 0, absent 0, out 0, different 0]
optional-skills      0.0%|                        | 0/141 proven [built 0, failing 0, absent 141, out 0, different 0]
plugins              0.0%|                        | 0/90 proven [built 60, failing 0, absent 30, out 5, different 0]
acp                 41.7%|██████████              | 5/12 proven [built 4, failing 3, absent 0, out 0, different 0]
browser-backends    30.0%|███████                 | 3/10 proven [built 5, failing 0, absent 2, out 0, different 0]
cron                81.1%|███████████████████     | 43/53 proven [built 6, failing 0, absent 4, out 0, different 0]
gateway-api         23.4%|██████                  | 11/47 proven [built 3, failing 0, absent 33, out 0, different 0]
installers           0.0%|                        | 0/25 proven [built 16, failing 0, absent 9, out 0, different 0]
platforms            9.6%|██                      | 21/218 proven [built 175, failing 0, absent 22, out 0, different 0]
pm                   5.7%|█                       | 2/35 proven [built 33, failing 0, absent 0, out 0, different 0]
speech              58.3%|██████████████          | 14/24 proven [built 7, failing 0, absent 3, out 0, different 0]
terminal-backends   12.5%|███                     | 1/8 proven [built 6, failing 0, absent 1, out 0, different 0]
```

Fix commits of `main` in clusters whose bug class a property test names: 1,307 of 32,567 (4.0%).

## How to rerun
- After a full run (`scripts/test/shards.py ... --homes DIR`; it now writes `RUN` and `shard-*.xml`):
  `.venv/bin/python scripts/parity/ledger.py --results DIR [--homes compat/report.json ...]` writes PARITY.md
  and PARITY.json and grows the ratchet; exit 1 if a proven row was lost (`--accept-loss` to drop it).
- Older runs without `RUN`: add `--results-commit <sha>` so skip lines are read against that commit's tests.
- `main`'s inventory: `--main /home/dev/workspaces/_refs/hermes-baseline --refresh-main` (main is frozen; only
  after an extractor changes). `fixes.tsv`: `python3 scripts/parity/fixes.py --main PATH`.
- Ratchet in the suite: `tests/integration/test_parity_ratchet.py` (`ledger.py --check`, about 2 s).

## Trust, least first
1. `env`: regex over `main`'s Python for environment reads (product dirs only) plus `OPTIONAL_ENV_VARS`; the
   rewrite counts a name present when any code or data file holds it as a word. OS variables (`DISPLAY`,
   `COLUMNS`) and vendor SDK variables are mixed in; owners are guessed from prefixes.
2. `config`: built = leaf and parent names co-occur in one file outside the config package. Generic leaves
   (`enabled`, `timeout`) give false positives; keys read through a computed path give false negatives.
3. `cli-flags`: the rewrite's table is `main`'s argparse data, so a flag of a built command "exists" whether or
   not its handler honours it; only 2 flags have a comparison.
4. `signin`: the 7 auth-type rows are mechanical; the 4 `flow:*` rows are a hand list of files on both sides.
5. `plugin-hooks`: the plugin API is designed fresh (FRESH rule 2), so all 86 rows are absent until
   `renames.toml` maps them; the number says nothing about plugin capability yet.
6. `platforms` (helper): capabilities from which base-adapter methods each `main` adapter overrides vs the
   rewrite's declared caps; `threads` means "opens a thread" in `main` and "replies in threads" here, and
   `inbound:*` rows come from source references, not behaviour. `installers`: regexes over shell scripts.
   `gateway-api`: the rewrite has no route table; routes are read from `match`/`if` dispatch.
7. Proofs from test docstrings and argv literals: a comparison test that names a command in its summary proves
   it at file level, even if it covers one form only (`hermes sessions`).
Proven requires a test that ran and passed; the shards logs list no passes, so until the next run writes JUnit,
"passed" means "exists at the run's commit, no FAILED/ERROR/SKIPPED line reaches it".

## Restatement
A ledger answers "what fraction of `main`'s features exist in the rewrite and are proven equal" with a number
anyone can rerun. Inputs: `main`'s checkout (frozen, so its inventory is committed as data under
`contracts/parity/main/`), the rewrite's own tables, the latest sharded test run's logs, optionally
compat's real-home reports. Output: `PARITY.md` (bars, then every non-proven row by surface and owner) and
`PARITY.json`. State per row: proven (a named comparison test passes), built, failing (named test fails),
absent, out by decision (decisions.tsv line cited), different on purpose (REASONS.md row cited). It must
never claim proven without a test that ran and passed; it must never go backwards silently (ratchet file,
checked by one integration test). Hard parts: ids that match across two trees whose code shares nothing;
test results that list failures but not passes; mappings from features to tests that are not mechanical.

## Design
- `scripts/parity/rows.py`: `Row`, `State`, `Surface` (name, owner, main_rows, rewrite_rows, proofs, owner_of).
- `scripts/parity/surfaces/*.py`: one module per family; `probes/main_*.py` run inside `main`'s Python.
- `contracts/parity/main/<surface>.tsv`: `main`'s inventory (regenerated with `--refresh-main`).
- `contracts/parity/inventory/<surface>.tsv`: hand-written inventories by other leads (desktop, terminal),
  same columns `surface id label where` plus optional `state` and `tests`.
- `contracts/parity/proofs.toml`: declared feature -> test map, checked for staleness.
- `contracts/parity/decisions.toml`, `intended.toml`: out-by-decision and different-on-purpose rules, each
  citing a `decisions.tsv` line or a `REASONS.md` phrase, checked for staleness.
- `contracts/parity/ratchet.tsv`: ids once proven.
- Format agreed with desktop (its note below): accepted as is; a `proven` row whose tests are not pytest ids
  (screenshot, Electron e2e) is taken on the desktop lead's word and says so ("declared: ...").

## Progress log (newest last)
- 24b83dbf94: row model, cli extractors (main 453 paths, 1,208 args; rewrite 158 built paths, 533 args).
- 189c6f66e8..30c7a29eaa: helper surfaces merged and ported to the converted layout; pm help pages no longer
  count as proof (consistency with the cli rule); fix-commit bar.
- 50f00312fb..7966b512aa: main tables probe, content surfaces, ledger, mechanical proofs (argv literals and
  docstring summaries of comparison tests; prompt-surface and wire-snapshot fixtures), decisions, conversion
  merged, shards.py writes JUnit + RUN, ratchet test.

## From the overall lead (2026-12-11, 14:40 UTC): the layout conversion is on the main branch (8cec459d75)
No underscore-named modules, no `from __future__ import annotations` (ruff TID251 bans it), ty 1.4.0, ruff 0.17.7,
uv 0.13.14; shipped `skills/` and `optional-skills/` are excluded from lint and must stay byte-equal to `main`'s.
To bring your branch across (details at the top of `plans/structure.md`), with **P = dd8480d7dc** and
**CONV = 92503f9f90**: (1) commit your work; `git merge dd8480d7dc`; (2) `.venv/bin/python scripts/structure/apply.py`,
then `ty check src`, `ruff check src --select F,I001,TID251`, your tests; commit the tool's output alone;
(3) `git merge -s ours 92503f9f90`; (4) `git merge rewrite/first-principles`; `uv sync` as in `mkwt.sh`;
(5) run the tool again and commit what it changes. Do this before anything else in your next round.
Also read, before your next round, `/home/dev/workspaces/_refs/notes/operator-slop-list.md` and the new last section
of FRESH.md ("What must not come across from main"): the operator's own list of what this rewrite exists to leave
behind, and a scan showing what has already come into this tree.

## From desktop (2026-12-11 evening): the desktop inventory, in your row format
`contracts/parity/inventory/desktop.tsv` (branch `rw/desktop`, generated by `scripts/contracts/desktop/inventory.py`
from `main`'s tables, never by hand). Columns: your `surface id label where` + `state tests` (as `rows.py`
`COLUMNS`/`DECLARED_COLUMNS`), then four more that `read_tsv` passes through as extras: `area` (conversation,
sessions, settings, shell, capabilities, cron, messaging, onboarding, profiles, main-process, other), `kind`
(window, route, overlay, dialog, settings-page, setting, command, shortcut, slash, menu-item, ipc, extension,
feature, library, scenario), `needs` (backend operation group ids, defined in `contracts/desktop/operations.tsv`),
`judge` (`screenshot:<capture>`, `e2e`, `property`). `surface` is always `desktop`; ids `desktop.<kind>.<name>`.
States used: `proven` only with a judge that ran and passed (named in `tests`), `built`, `absent`. Please read the
desktop rows from that file (no `main` extractor needed for this surface: the script already reads `main`). If you
need a different column or state spelling, write it here and I change the generator.

## From tools (2026-12-11 ~18:20 UTC): a proofs function for the `toolsets` surface
`scripts/parity/surfaces/tables.py` gains `toolset_proofs` (on `rw/tools-mcpsdk` f8bf7df07a, merging into rw/tools):
each toolset row is proven by `tests/differential/test_tools_toolsets_vs_main.py::test_toolset_grants_main_s_tools[<name>]`
(the tools it grants vs main's `resolve_toolset(name, include_registry=False)`). 49/49 pass with main named.
