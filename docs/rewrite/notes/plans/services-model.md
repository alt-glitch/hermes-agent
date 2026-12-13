# Plan: services-model (helper of `services`, round 3): `hermes model`'s remaining providers

Written by the services lead as this helper's brief (2026-12-11, round 3). The helper keeps this file current below
"Progress log"; a fresh agent resumes from it plus `git log rw/services-model`.

Worktree `/home/dev/workspaces/_refs/wt2/services-model`, branch `rw/services-model` (from the main branch
`rewrite/first-principles` 6794981c4c, which equals `rw/services` at the start of round 3), wrapper
`/home/dev/workspaces/_refs/wt2/services-model.sh`. Scratch `/home/dev/workspaces/_refs/tmp/services-model/`.

## Goal

`hermes model` (and the same provider steps inside `hermes setup`) for the providers still missing, each matching
`main` driven in a pseudo-terminal offline: the screens, the files written (`config.yaml`, `.env`, `auth.json`) and
the exit code for the same scripted answers. Missing, in this order: zai's endpoint menu (small; the API-key path
exists), `bedrock`, `vertex`, `azure-foundry`, `ai-gateway` (these four have no browser step in `main`: they read
cloud credential chains and ask region / project / deployment questions), `moa` (Mixture-of-Agents slots, `hermes
moa` shares the picker), the auxiliary models (`main`'s aux-config: the per-task auxiliary model menu). Where `main`
reaches the network offline (a probe, a region list), capture what it prints when the network is absent, and build
that path; the success path that needs a cloud account is out of reach here: say so in this file, never fake it.

## What to read first

- `notes/briefs/FRESH.md` (+ `COMMON.md`): the method; "Module names and package shape" (no new `_name.py`
  module), "Types" (answers typed, no `dict[str, Any]` past the boundary), "The code wins" (no new file with
  `from __future__ import annotations`).
- `notes/plans/services.md`: the progress log entries for `hermes model` (f93cf3f9bd, a29dd0185b, 9cc7978df6,
  4bea4d9822) and "Round 2: not done". The setup package `src/hermes/services/setup/` (typed steps in `steps.py`
  / `flow.py`, the terminal renderer, `_menu.py`, `_model.py`, `custom.py` is the most recent provider added and
  the model to follow), its data `picker.json`, and the tests `tests/differential/test_services_model_vs_main.py`
  and `test_services_setup_vs_main.py` (how a capture of `main` is compared).
- Drivers used before: `_refs/tmp/services/setup/` (`drive.py`, `dump_providers.py`, `dump_models.py`) and the
  captures in `contracts/setup/` (`capture.py`, `README.md`).
- `main` (`/home/dev/workspaces/_refs/hermes-baseline`): `hermes_cli/main.py` `select_provider_and_model` and the
  `_model_flow_*` functions it dispatches to for each provider (bedrock, vertex, azure_foundry, ai_gateway, zai),
  `hermes_cli/auxiliary_config.py` (or the module `git grep -n aux` finds), the moa command. `git log -S` there for
  why a prompt exists. Run `main` with `/home/dev/workspaces/_refs/b.sh` and `BENCH_HOME` set to a fresh directory
  under your scratch; no network (`HTTPS_PROXY` at a dead port, as the existing drivers do).
- `notes/plans/model.md` interface table "Sign in" and what `hermes.model` exports (the provider table, routes).
  The model lead is running: if you need a function in `hermes.model`, write the request under "For other leads"
  here and in `plans/model.md`; do not edit their package.

## You own (write nothing else)

`src/hermes/services/setup/**`, `tests/**/test_services_model_*.py`, `tests/**/test_services_setup_*.py`,
new captures under `contracts/setup/`, your rows in `contracts/intended/REASONS.md`, the `handler=` of `hermes moa`
rows in `src/hermes/cli/table/moa.py` (and only that), this file. The lead works on kanban, update and webhook in
`rw/services`: never touch `src/hermes/services/{kanban,update,webhooks}` or `src/hermes/store/`.

## Judge and bar

For each provider: a capture of `main` in a pty for at least the main path and Esc/cancel, the same answers through
the rewrite, screens and files equal (`test_services_model_vs_main.py` grows a case per capture). Differences
that keep `main`'s intent get a `REASONS.md` row with the `main` commit that shows the intent. `ruff` and `ty`
clean on your files; the type ratchet (`tests/integration/test_core_type_ratchet.py`) for `hermes.services` at or
under its baseline. Lines: record `python3 scripts/metrics/loc.py` for `services/setup` here after each provider.

## Rules

Commit each provider the moment its case passes (at least every 20 minutes of work; ten minutes is not too small),
and write a line in the progress log below first. No helpers of your own. At most 6 processes. Never `git
stash/reset/rebase/clean/add -A`; stage your paths by name. Never write to `~/.hermes` or anywhere outside your
worktree and `_refs/tmp/services-model/`. No network.

## Report (final message, at most 40 lines)

Commits with what each holds; per provider: captures and equal/known/xfail counts; REASONS rows; lines; what is not
done and why; what the model lead must act on.

## Progress log (newest last)

- 2026-12-11 start at 6794981c4c. Judge: `test_services_model_vs_main.py::test_recorded` (new `SCENARIOS`, records in
  `contracts/setup/model-*.txt` via `capture.py`; homes under `_refs/tmp/services-model/capture/`); the setup judge's
  body is `judge()` now, shared. zai endpoint menu done: 4 captures (china, proxy, esc at the menu, existing coding
  plan home), 4/4 equal + the 3 live cases. Fix on the way: `hermes model`'s Esc prints a blank line before
  "  No change." (main's `_info(None, ...)`); the judge sets aside `ELSEWHERE` files on both sides.
- Explored main offline (`_refs/tmp/services-model/x/`): bedrock IAM asks main's lazy-install of its optional
  'bedrock' feature (boto3) before discovery (offline: curated 22); bedrock API key -> `custom:bedrock-mantle` +
  `providers.bedrock-mantle`; vertex project/region; azure probe fails offline -> manual API format; ai-gateway =
  key + fixed URL; moa = preset menu + breakdown; aux-config = task menu, "Select provider:" per task. Next: one
  dispatch table in `_model._once`, `cloud.py` (bedrock, vertex, azure-foundry), ai-gateway as a fixed-URL key flow.
- cloud.py + moa.py written (bedrock key/IAM, vertex, azure-foundry; moa pick), 16 new scenarios; capturing main.
- 16 records captured (bedrock x4, vertex x3, azure x4, ai-gateway x2, moa x3); bedrock-iam judged as a variant (main's
  lazy-install question cut, REASONS row). Fixes: Bedrock is the active row when AWS credentials are in the
  environment (main's last auto rung); main offers no effort after an Azure pick that keeps the model; the stale
  OPENAI_BASE_URL is cleared after every non-custom flow (kimi/stepfun too, as main). REASONS rows: bedrock install
  offer, Azure Entra ID fallback, setup keeps the person's list indentation. Drafted `auxiliary.py` (+ SetSecretRef).
- aux-config done: 7 records, 7/7 equal (2 renamed: OpenRouter's row label, REASONS). Judge: a pool-only auth.json counts as absent.
- hermes moa list/delete: 5 records, 4 equal + 1 known (delete writes only the change). configure not built (slot picker over configured providers).

## From the lead (round 3): setup tests red on the merged base
At rw/services 3984c3f078 (= main 6794981c4c + kanban/update/webhook work, no setup change),
`tests/differential/test_services_setup_vs_main.py` fails 15 cases: the rewrite's side gains
`backups/config/config.yaml.good.<time>` (the kernel's `ConfigStore._keep_good` now keeps a good copy on write), and
`tests/e2e/test_services_setup_first_reply.py::test_a_custom_endpoint_to_first_reply` finds no `Bearer` key on the
wire. Both are yours to fix or explain in this branch (log `_refs/tmp/services/r3/mp2.txt`).
- moa configure: 3 records, 2 equal (file compared as presets; main's file loses an OpenRouter aggregator, REASONS) + 1 known (traceback).

## For other leads

- model (requests; setup builds against today's root names and says what it lacks):
  1. Bedrock's live model list: `hermes.model.bedrock_models(region, environ, home) -> tuple[str, ...] | None`
     (ListFoundationModels + ListInferenceProfiles, signed as a turn is by `_aws`; None when unsigned or
     unreachable), with main's filter/order (`hermes_cli/model_setup_flows_bedrock.py::_bedrock_text_model_ids`).
     Until then `hermes model` says "Using N curated models (live discovery unavailable)" (main's offline words).
  2. The AWS facts `_aws` already knows, at the root: where credentials come from (env group, shared-file
     profile) and the region (`AWS_REGION`, `AWS_DEFAULT_REGION`, `~/.aws/config`). Setup reads only the env
     chain today, so a home whose keys live in `~/.aws/credentials` is not shown as Bedrock-active.
  3. Azure Entra ID (`model.auth_mode: entra_id`): a token from Azure's identity chain for azure-foundry.
     Setup falls back to an API key with main's words until it lands (REASONS row).
- Final at 563fd05051: model judge 38 passed + 2 xfail (moa-delete, moa-configure-none: REASONS) in
  `_refs/tmp/services-model/final-model.txt`; setup judge unchanged, 35 passed + 11 xfail
  (`final-setup.txt`); setup integration/property pass; type ratchet: hermes.services at/under baseline
  (any 37/37, any_map 18/21, bare_time 7/7), the ratchet test fails only on hermes.model (base, model lead's).
  Lines: services/setup .py 4,454 (was 3,348: cloud 445, auxiliary 293, moa 285, _model 582).
- Not done: Bedrock live discovery, AWS shared-file source/region, Azure Entra ID (model lead, above); main's
  per-model "no reasoning control" skip of the effort menu (`_main_model_reasoning_efforts`) is not mirrored
  (every pick offers the ladder; equal on every record here); plugin-registered auxiliary tasks (none in this
  build); `llamacpp` (`_model_flow_local`) not in scope.
