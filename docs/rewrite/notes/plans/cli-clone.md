# cli-clone: the profile clone below `hermes.cli`

Helper of the `cli` lead. Brief: `notes/briefs/fresh/cli-r4-h-clone.md`. Worktree `_refs/wt2/cli-clone`, branch
`rw/cli-clone` (from `rewrite/first-principles` bd66f8a35e, `rw/cli` c5eebcaba7 merged: fast-forward).

## Interface (new: `hermes.core.profiles`)

| Name | One line |
|---|---|
| `clone.CloneRequest(source: Home, launch: Home, mode, keep_channels, isolated_auth, sync_imports, soul, seeded_souls)` | frozen request; no argparse |
| `clone.CloneMode.CLONE` / `CLONE_ALL` | identity copy / whole home minus history |
| `clone.prepare(request) -> Prepared` | reads the source; raises `CloneRefused` before any write |
| `clone.build(staging, prepared) -> bool` | fills a `ProfileStore.create` staging dir; True when `.env` took the launch keys |
| `clone.Prepared.channels_left() -> list[str]` | platforms left behind (for the announcement) |
| `clone.CloneRefused(reason: Refusal, source: Path)` | `Refusal`: SOURCE_MISSING, ENV_REFERENCE, UNREADABLE_CONFIG, SOURCE_LOGINS, SOURCE_PLUGINS, MEMORY_PROVIDER, COPIES_LOGINS, LAUNCH_VOICE, LAUNCH_MODEL, NEEDS_EFFECTS |
| `clone.PROFILE_DIRS`, `clone.PLACEHOLDER_ENV` | what every created profile starts with |
| `channels.platform_of / is_channel_key / strip_env / env_keys / running / config_paths / configured / state_entries`, `PLATFORMS`, `GATEWAY` | the messaging-channel table (moved whole from `hermes.cli.commands._profile_channels`) |

Decisions: the CLI keeps the name parsing of `--clone-from` (its words), the description (`profile.yaml`, written
after the core build in the same staging; `initialize` never reads it, so the files are the same), and the
announcement. The SOUL text and seeded texts come in the request so core never imports `hermes.agent`. A missing
source is checked only when the source is not the launch home (the old command never checked the launch home).
`_profile_create.py` lost its `from __future__ import annotations` while touched.

## Restated

A clone makes a new profile from an existing home: `--clone` takes config.yaml, `.env`, SOUL.md, skills and the
two memory files; `--clone-all` takes the whole home minus history (and, from the default home, the install).
Either leaves the messaging channels behind (bot tokens/allowlists in `.env`, platform sections in config.yaml,
the bots' runtime state) unless asked to keep them, because two gateways on one bot token fight. Inputs: the
source home, the launch home (whose `.env` an empty clone inherits, whose model/voice the old command would have
inherited), the mode, keep-channels, isolated-auth, sync-imports, the default SOUL text. Output: files in a
staging directory that `ProfileStore.create` publishes with one rename. Every refusal is decided before any
write. Hard part: byte-identical CLI output and files while the refusal wording moves to the caller.

References read: Home Assistant `homeassistant/exceptions.py` (an error carries a `translation_key` and
placeholders; the surface words it) and Inspect AI `util/_limit.py` (`LimitExceededError.type` a closed
`Literal`). Taken: a refusal is `CloneRefused(reason: Refusal enum, path)`; the CLI words it as today's
`NotBuilt`/`Refused` text, the RPC as a `Fail` kind. Rejected: message strings inside core (the CLI's words are
the CLI's).

## Progress

- [x] before-state: differential `-k clone` + `tests/property/test_cli_profile_clone.py`: 40 passed, 199
  deselected (85.97 s). py_types before: cli any 323 / any_map 202 / bare_path 29; core 177 / 62 / 21; rpc 152 / 40 / 17
- [x] unit 1 9b9a6e14dd: `hermes.core.profiles` (`channels`, `clone`), CLI calls it; same judges 40 passed
- [x] unit 2 59adfd00dd: `profiles.create{clone_from}` bound in rpc, rpc test (17 passed in test_rpc_settings.py)
- [x] notes in core.md and rpc.md ("From cli-clone")
- [x] whole `tests/differential/test_cli_profile_vs_main.py` + `tests/property/test_cli_profile_clone.py` at
  59adfd00dd: 237 passed, 2 xfailed (540 s); the xfails are the file's own markers, not clone cases
  (-k clone was 40/40). ruff and ty clean on every touched file.

## Final report

Commits on `rw/cli-clone`: 9b9a6e14dd (core module, CLI calls it), 59adfd00dd (rpc binding + test).
Before: -k clone + property 40 passed. After: the same 40 passed; whole differential file + property 237 passed,
2 xfailed; `test_rpc_settings.py` 17 passed (new clone test fails when `keep_channels=True` is forced).
py_types after: cli any 312 (-11), any_map 194 (-8), bare_path 27 (-2); core and rpc unchanged.

Left: rpc's `_PROFILE_DIRS`/`_PLACEHOLDER_ENV` duplicate the core constants (rpc lead's file, left alone);
the CLI's create-wide refusals (running gateway, `profiles_run_elsewhere`) are not applied to rpc creates;
`clone_all`/`keep_channels` are not on the wire; `rw/cli-clone` needs merging into `rw/cli` / the main branch.
