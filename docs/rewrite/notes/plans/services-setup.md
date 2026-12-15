# Plan: services-setup (`hermes setup`, first-run onboarding, `hermes model`)

Helper of the `services` lead (round 2, restarted 2026-12-11; round 1's code was lost, its facts are kept
below). Worktree `/home/dev/workspaces/_refs/wt2/services-setup`, branch `rw/services-setup`, wrapper
`/home/dev/workspaces/_refs/wt2/services-setup.sh`. Scratch `/home/dev/workspaces/_refs/tmp/services-setup/`
(`scripts/x.py`: explore one run in a pty; `capture/`: the homes of the last capture). I alone write
`src/hermes/services/setup/**`, the `handler=` of `src/hermes/cli/table/{setup,model}.py`, `contracts/setup/**`,
`tests/**/test_services_{setup,model}_*.py`, my rows in `contracts/intended/REASONS.md`, this file. A fresh agent
resumes from this file plus `git log rw/services-setup`. Do not rename the existing `_x.py` modules (the
structure lead's codemod does); new modules get plain names.

## Interface table (the rpc and desktop leads call these; import from `hermes.services.setup`)

| Name | One line |
|---|---|
| `start(home, environ, request=Request.SETUP) -> Wizard` | open one setup run on a home; `wizard.now` is the first `Step` (or `Done`) |
| `Wizard.answer(answer) -> Step \| Done` | give the answer to the current step; returns the next step or the end. Never blocks on a terminal |
| `Wizard.now -> Step \| Done` | where the run is (a client that reconnects asks again) |
| `Request` | `SETUP`, `SETUP_QUICK`, `PORTAL`, `MODEL`, `SECTION_MODEL`, `SECTION_TERMINAL`, `SECTION_AGENT`, `SECTION_TELEMETRY`, `SECTION_TTS`, `SECTION_GATEWAY`, `SECTION_TOOLS`, `FIRST_RUN` (the chooser) |
| `Step(key, ask, said, back)` | `key` names the step (`chooser`, `model.provider`, `model.key`, ...); `ask` what is asked; `said` the lines shown since the previous step (`Line(text, tone)`); `back` whether `Back()` is allowed |
| `Ask` = `Choice(title, options, default, description, searchable)` \| `Text(label, default)` \| `Secret(label)` \| `YesNo(question, default, description)` \| `Checklist(title, items, selected)` \| `Note()` \| `SignIn(provider, retry)` | what is asked; match with `assert_never` |
| `Answer` = `Picked(index)` \| `Typed(text)` \| `Confirmed(yes)` \| `Checked(indices)` \| `Ack()` \| `SignedIn(provider)` \| `SignInFailed(provider, lines)` \| `Back()` \| `Cancel()` | the reply; `Cancel` is Esc (and Ctrl+C at a menu, as `main`) |
| `Done(outcome, said, code)` | `Outcome.COMPLETED`, `CANCELLED`, `REFUSED` (non-interactive guidance); `code` the exit status a command returns |
| `ProviderId`, `ModelId`, `EnvName` | branded strings (`NewType`, made by `provider_id()` / `model_id()` / `env_name()` which check) |
| `provider_configured(home, environ) -> bool` | `main`'s `_has_any_provider_configured`: a key in the environment or `.env`, a login in `auth.json`, or a `model` section naming a provider, base URL or key |
| `first_run(home, environ, *, interactive) -> int \| None` | the chat entry's check: None = go on to chat; else the exit code (setup ran, was declined, or no terminal) |
| `setup(ctx) -> int`, `model(ctx) -> int` | the `setup` and `model` rows' handlers (terminal driver) |

A client drives a run like this (the desktop/RPC path; `tests/integration/test_services_setup_flow.py`):
`w = start(home, environ); step = w.now; while isinstance(step, Step): step = w.answer(<the user's answer to step.ask>)`.
For a `SignIn` step the client runs the sign-in itself with the model lead's API (`hermes.model.credentials`
`begin(provider, store, sources, options)` -> `Attempt`, R3.3) and answers `SignedIn` or `SignInFailed`.

## Restatement (before code)

`hermes setup` is the first thing a new user meets: it must take a person from an empty home to a model that
answers, with as few questions as they want (one choice: free tier, Nous sign-in, or their own key; or the full
walk-through; or a blank slate), and it must let an existing user change one thing without losing the rest
(reconfigure with current values as defaults, `--quick` for what is missing, one section by name). Inputs: the
home's `config.yaml`, `.env`, `auth.json`, the environment, the provider and model tables, and the person's answers
(menu choices, typed text, masked secrets, yes/no, checklists, a browser or device sign-in). Outputs: typed changes
to `config.yaml` (route, agent, terminal, telemetry, toolsets) and `.env` (keys, terminal variables), sign-ins in
`auth.json` (through the model lead's store), the screens. State: where the run is, the answers so far (Left goes
back by replaying earlier menu answers), nothing else: everything already answered is on disk, so a run that is
interrupted resumes by being run again on a home that now has those values (it is an existing install and every
prompt shows the current value). It must never: write half a route (a provider without its model, a stale key
pointer), write a secret into `config.yaml`, replace a file it could not read, touch the network in tests, leave
the user at a dead end (a branch that cannot work here says so, names the command, and returns), or need a terminal
to be driven (the desktop and the RPC server run the same steps). Hard: `main`'s screens and keys (curses menus on
the alternate screen, Esc / Left / Ctrl+C semantics, line prompts between them) and file bytes must match; one
description must serve a blocking terminal and a non-blocking server; sign-ins live in another lead's package.

## References read (untrusted, read only)

- **Home Assistant** `homeassistant/data_entry_flow.py` (`FlowManager.async_init/async_configure`,
  `FlowResultType` FORM / MENU / EXTERNAL_STEP / SHOW_PROGRESS / CREATE_ENTRY / ABORT, `_async_handle_step`) and
  `components/hue/config_flow.py` (`async_step_init` -> `manual` -> `link` -> `wait_for_button` (progress task)
  -> `finish_link` -> `async_create_entry`). Took: a flow is steps; each answer returns the next step or a result;
  the manager keeps flows in memory by id and the same flow drives the UI and the API; a step's result is a tagged
  value (form, menu, external step, progress, entry, abort); validation happens before the step sees the input; the
  external step (a browser elsewhere) is a step of its own whose completion the caller reports
  (`async_external_step_done`): my `SignIn` ask. Rejected: steps as methods looked up by string name
  (`getattr(flow, f"async_step_{id}")`) and `dict` user input checked by a schema at run time: here an answer is a
  typed value and a flow is a Python generator that receives it, so the type checker sees every branch; and HA's
  async-only API (setup runs in a blocking CLI and a thread-pool RPC server; a generator suspends without a thread).
- **DeepSeek Harness** `apps/desktop/src/welcome-api.ts` (`needsWelcome(authentication)`, `startSignIn`,
  `cancelSignIn(id)`, `saveApiKey(value) -> {ok}`, `skip()`). Took: the first-run decision is a pure function of
  typed facts about credentials (`provider_configured`), and skipping onboarding writes nothing; a sign-in is an
  attempt the host owns, the welcome screen only starts, shows and cancels it. Rejected: its single "save API key"
  route (Hermes has ~50 providers and a chooser).
- **pi-mono** `packages/ai/src/auth/types.ts` (read for the sign-in vocabulary, as the model lead did): a login
  prompt is a typed value (text, secret, select, manual code) and the store's `modify` is the one write path. Taken
  into `Ask` (Secret, Choice) and the one-writer rule for `.env`/`config.yaml` below.
- `main` itself for behavior: `hermes_cli/setup.py`, `setup_quick.py`, `setup_terminal.py`, `setup_summary.py`,
  `main.py` (`select_provider_and_model`, `_first_run_setup_guard`, `_has_any_provider_configured`),
  `main_provider_setup.py`, `model_setup_flows*.py`, `curses_ui.py`; and its 41 captured runs in `contracts/setup/`.

## Design

- `hermes.services.setup.steps`: the vocabulary (frozen dataclasses): `Ask` union, `Answer` union, `Line`/`Tone`,
  `Step`, `Done`, `Outcome`, `ProviderId`/`ModelId`/`EnvName`.
- `hermes.services.setup.changes`: typed changes (`SetRoute`, `SetEnv`, `ClearEnv`, `SetValue(path, scalar)`,
  `DropValue(path)`, `StampVersion`, `CommentTail`) and `Writer.apply(*changes)`: the one writer, through
  `ConfigStore.update` / `update_env` (locks, atomic, unreadable files refused, secrets routed to `.env`). A secret is
  only ever a `SetEnv`; `SetValue` refuses a secret-shaped path.
- `hermes.services.setup.current`: the home read once per step into a frozen `Current` (model section, effort,
  terminal, agent numbers, telemetry, which keys are set) — the one parse of `config.yaml` / `.env` for setup.
- `hermes.services.setup.flow`: the engine. A flow is `Generator[Ask, Answer, T]` written with `yield from`;
  `Wizard` runs it, collects lines (`ctx.say`) into the next `Step`, records menu answers per section, and on `Back`
  re-runs the section replaying earlier menu answers (as `main`; text prompts are asked again). Sections and their
  labels are `main`'s (`Returning to ...`). `Cancel` ends the run with `main`'s words.
- `hermes.services.setup.wizard`: the flows: chooser and its five branches, full setup, blank slate, quick, portal,
  sections, primer, shared-metrics offer, summary.
- `hermes.services.setup.providers`: the `hermes model` flow (provider menu, key, base URL, model menu, effort) as
  steps, on `picker.json` (round 1's dump of `main`'s menu).
- `hermes.services.setup.terminal`: the terminal driver: renders a `Step` with `main`'s screens (`_menu` curses
  radiolist/checklist, line and masked prompts, colors), maps keys to answers.
- `hermes.services.setup.first_run`: `provider_configured`, `first_run`.

Sign-in hand-off: the `SignIn` ask names a provider. The terminal driver runs the model lead's blocking sign-in on
the console when it exists (`hermes.model.credentials.signin.sign_in`, R3.3, not merged yet); until then the step
says "Signing in to X is not in this build of Hermes yet" with the command that does it (`hermes auth add X`) and
the flow returns to the chooser / provider menu. RPC clients use `begin()` and answer.

## Judges

(a) `tests/differential/test_services_setup_vs_main.py` (HERMES_MAIN): 41 scenarios, main vs rewrite in a pty;
(b) `tests/integration/test_services_setup_flow.py`: the same answers through `start`/`answer`, no terminal, same files;
(c) `tests/property/test_services_setup_*.py`: SECRET-ROUTING, ENV-ROUNDTRIP, CFG-BLANK-READ-CLOBBER (+ the existing
ROUTE-SWITCH-STALE), broken variants under `_refs/tmp/services-setup/broken/`; (d) `ty`, `ruff`.

## Facts kept from round 1

- `main`'s `hermes model` on a new home writes `config.yaml` (model block, `_config_version: 57`, the security +
  fallback comment tail), `.env`, `auth.json` (`active_provider: null`), `backups/config/config.yaml.good.*`.
- `picker.json` (menu rows, key facts, each API-key provider's offline model menu) and `config_tail.txt` were
  dumped from `main` (`_refs/tmp/services/setup/dump_*.py`).

## Progress log (newest last)

- 2026-12-11 r2: started at 59798bfea8 (= rw/services). 305a03277f: 41 scenarios of `main` captured
  (`contracts/setup/`, README lists them), driver with alternate-screen replay in the differential test.
  Findings: Ctrl+C at a curses menu = Esc ("Setup cancelled. Remaining sections were not changed.", exit 0); Ctrl+C
  at the masked key prompt = Enter ("Cancelled."); `--portal` offline prints "Portal setup complete." after the
  failed sign-in (an accident: the nous flow swallows the failure); the tools section installs cua-driver through
  PM and the messaging section can install a login service (both other leads' work).

## Interfaces I added for others

(none yet)

## Not done

(written at the end of the round)

## From cli (2026-12-13 19:00 UTC): `hermes portal` runs your portal flow; two differences from main
`hermes portal` / `portal login` (rw/cli-v1b, hermes.cli.commands.portal) start `commands.start(..., Request.PORTAL,
interactive=True, cli=True)` as main runs `_run_portal_one_shot` even without a terminal. Against main
(tests/differential/test_cli_portal_vs_main.py, strict xfail until settled): (1) after a failed Nous sign-in main
still prints "✓ Portal setup complete." + the two routing lines (its `_model_flow_nous` swallows the failure; ours
stops: arguably a main bug, your call); (2) main asks no sharing question in the portal one-shot
(`_record_setup_completed` only), ours ends with offer_sharing ("Not answered; Hermes will ask again..." without a
terminal). If you settle either, the xfail turns red and I remove it.

## From proofs (2026-12-14 23:20 UTC)
- tests/differential/test_services_setup_vs_main.py [existing-quick, first-blank-walk, first-blank-finish] fail in
  any rewrite venv that has faster_whisper (the stt-whisper extra; `just install` in a fresh worktree gives it):
  ours "✓ Speech-to-Text (Local Whisper)", main's environment lacks it -> "not installed". Passes in the main
  checkout only because its venv lacks the extra. Worth pinning the probe's environment in the test.
- Also seen in shuffled runs at load ~55 (tmp/proofs/runs-mp1/shuf-services-{2,3}/junit.xml), passing in seed 1:
  [model-custom-local] seed 2 "=== file auth.json ===" ours None vs main's empty pool; seed 3 "screen 9 (at
  'Select reasoning effort')" ours marks "(●) medium  ← currently in use", main does not. In file order (coverage
  run) [model-kimi-coding] failed instead. Different screens each time: looks timing-dependent (the endpoint at
  127.0.0.1:9 refusing vs timing out?), not investigated further.
