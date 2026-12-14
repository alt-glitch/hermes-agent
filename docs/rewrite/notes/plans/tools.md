# Plan: tools (`hermes.tools`)

Lead id `tools`. Worktree `/home/dev/workspaces/_refs/wt2/tools`, branch `rw/tools`, wrapper
`/home/dev/workspaces/_refs/wt2/tools.sh`. Brief: the kickoff message (+ `briefs/FRESH.md`, `briefs/COMMON.md`);
predecessor `plans/core.md` (its decisions D3, D5, D9 stand for this package). Scratch:
`/home/dev/workspaces/_refs/tmp/tools3/`. A fresh agent resumes from this file plus `git log rw/tools`.

I own `src/hermes/tools/`, `tests/**/test_tools_*.py`, `tests/**/test_core_tools_*.py` (inherited).
Sub-worktrees I merge (each an agent of mine, files disjoint): `wt2/tools-detect` (`rw/tools-detect`:
`tools/approval/detect/`), `wt2/tools-exec` (`rw/tools-exec`: `tools/exec/`).

## ROUND 4 (2026-12-11, from ea2a4be3af): the merge onto d29e819d56, debts by the checks, product values
Scratch `_refs/tmp/tools6/` (judge script `judge.sh`, runs `j-<head>/`). Order: 1 merge, 2 debts, 3 toolsets
counterexample, 4 product values, 5 ledger rows, 6 proof.
- 1 merge: d91f2af6f7 (`git merge d29e819d56`, 17 files: see `plans/agent.md` "From tools (round 4)" for the agent
  files; tools files: ours, typed parts and top imports; `wire_part` moved into the agent's serializer as
  `conversation.wire.tool_sent`; pyproject both sides; REASONS union; uv.lock re-locked with mcp's transitive pins
  filelock 4.5.0 / sse-starlette 3.5.0 / python-multipart 0.0.32), ab813670ca (rw/agent fa22a22151, its debts). Judges
  at ab813670ca (`j-ab813670ca/`): turns 36/36, MATCH 40/40; 1,089 passed, 1 failed, 15 skipped, 3 xfailed: the one
  failure (`test_agent_memory_provider_vs_main::...compaction_and_each_session_end...`) fails on d29e819d56 alone too.
- 2 debts: 15687493d2 (slop: no PEP 562 map in the tools or vision root, spec rows a declared module table, three
  config reads on views, 13 test sleeps -> one helper), 9efb0f9412 (types: `Backend.run(timeout: Seconds)` through
  exec, MCP SDK side on JSON types, `Plan.channel = Stdio | Http`), then Background (see below).
- 3: 862e211943, the property was wrong (main reads a list-literal string as the list; its save clears `no_mcp`).
- 4: 3c84b52933 (`ToolOutcome.end`), 1cec55391d (stdin, live output). Shapes in `plans/product.md` "From tools".
- Debts left: `hermes.tools` module_state 3 (`mcp/hub.py` `_SHARED`: one hub per home per process; the fix is a
  host-owned hubs object passed like `packages`, needs the agent and host leads) and `hermes.agent` late_import +1
  (`agent/setup.py` `mcp_hub`: `hermes.tools.mcp.hub` costs 45 ms, only for a profile with servers): both recorded in
  the baseline at this merge, nothing else raised.

## MERGE POINT (round 3, latest): `rw/tools` at ea2a4be3af (on main f1f9c6375a + rw/deps 3ba92a88ae)

Merge this one: df13272e34 (below) plus the handlers helper (`rw/tools-handlers` 93c43ad307): video_analyze,
x_search, video_generate, xai_video_edit, xai_video_extend, each compared with main. Evidence at ea2a4be3af: every
`tests/*/test_tools_*.py` and `test_core_tools_*.py` through `shards.py --main` (`_refs/tmp/tools5/s3.txt`): 824
passed, 0 failed, 9 skipped (singularity rig without `HERMES_TEST_APPTAINER`); ty, ruff F/I001/TID251, boundaries
clean. Ledger (`_refs/tmp/tools5/PARITY-final.md` from s3; skills from `PARITY-after.md`): tools 37 -> 44/68,
toolsets 0 -> 49/49, speech 14 -> 23/24, terminal-backends 1 -> 3/8, browser-backends 3/10, skills 39/44.
Known red at this head, not new: `py_types --check` (hermes.tools any 1169 > 1148, bare_time 88 > 79, bare_path,
optional_bag: the backends' float timeouts and the MCP SDK's types; other packages over too); `test_compat_mcp` x2.

## MERGE POINT (round 3): `rw/tools` at df13272e34 (on main f1f9c6375a + rw/deps 3ba92a88ae)

Merge this one: 193762550a (below) plus b04f66e22a: docker and ssh fold stderr into stdout on the far side (their
clients relay the two apart, so `echo a; echo b >&2` came back in either order; main's order is still a race,
proposed REASONS row: "the terminal on docker/ssh: output keeps the command's order; main's interleaving is a race of
its client") and `tests/differential/test_tools_exec_backends_vs_main.py` (the terminal tool against main on docker
and ssh: 2 passed with main named; conformance docker/ssh green after the change). terminal-backends 1 -> 3/8
(singularity is a plugin in main and not compared; daytona/modal/vercel are replayed wire, not compared through
main's tool). Ledger: `_refs/tmp/tools5/PARITY-after.md`.

## MERGE POINT (round 3): `rw/tools` at 193762550a (on main f1f9c6375a + rw/deps 3ba92a88ae)

Merge this one: 70e47fc525 (below) plus the speech helper (`rw/tools-speech` c63564313c; `plans/tools-speech.md`):
live transcription (`hermes.tools.media.stt.open_stream`, openai/xai/elevenlabs over `websockets`), the engines'
extras at main's pins (edge-tts, kittentts, piper, stt-whisper with av 18.1.0, neutts), Mistral requests as main's
SDK sends them. uv.lock re-locked over both sides (mcp's transitive pins kept; filelock 4.5.0). Evidence at
193762550a (`_refs/tmp/tools5/s2.txt`, `shards.py --main`): speech, MCP (incl. the differential), surface,
import-cost and spec-ref files: 183 passed, 0 failed, 0 skipped. Ledger with this round's results
(`_refs/tmp/tools5/PARITY-after.md`, results `_refs/tmp/tools5/ledger-results/`): tools 37 -> 39/68, toolsets 0 ->
49/49, speech 14 -> 23/24, skills 39/44, browser-backends 3/10, terminal-backends 1/8.
For the voice-mode owners (cli/terminal, desktop dictation): nothing calls `open_stream` yet; pass the mic's `rate=`.

## MERGE POINT (round 3): `rw/tools` at 70e47fc525 (on main f1f9c6375a + rw/deps 3ba92a88ae)

Merge this one: a37cdd608c (below) plus the MCP SDK side typed (6a87e21f9e), toolsets proven against main 49/49
(f8bf7df07a: a per-toolset membership comparison and `toolset_proofs` in `scripts/parity/surfaces/tables.py`), and
the session_search NUL fix the pooled run found (b9c415163f). Evidence for the additions: MCP files with thread
exceptions as errors (green), `test_tools_toolsets_vs_main.py` 52 passed with main named, session_search files 10
passed with main named (`_refs/tmp/tools5/ss.txt`); ty, ruff F/I001/TID251, boundaries clean. Pooled 3x shuffled
run and the five replays: see "ROUND 3, resumed" below. Ledger with this round's results
(`_refs/tmp/tools5/PARITY-after.md`): tools 37 -> 39/68, toolsets 0 -> 49/49, skills 39/44, speech 14/24 (helper
running), browser-backends 3/10, terminal-backends 1/8.

## MERGE POINT (round 3, item 1: MCP on the SDK, and item 4's replays): `rw/tools` at a37cdd608c (on main f1f9c6375a + rw/deps 3ba92a88ae)

Merge this one (contains the conversion merge point 1778c940dc and rw/deps' merge point 3ba92a88ae). MCP speaks
through the `mcp` SDK at main's pins (`mcp==2.3.0`, `httpx2==2.15.1`, `starlette==1.9.0`, main's transitive pins),
behind the same `Hub` (`hermes.tools.mcp.hub`; the package root now exports only `ServerConfig`, `Settings`,
`screen`, so reading `mcp_servers` loads no client). The SDK is imported at the top of `mcp/client/session.py`,
`oauth.py`, `signin.py`, reached through one seam `mcp/client/attempt.sdk()` (audit: declare it in `slop.toml`).
Evidence: package + agent tests at 9bd0ce74b2 (`_refs/tmp/tools5/s1/run.txt`, `shards.py --main`, apptainer on):
4 failed, 902 passed, 6 skipped (live), 3 xfailed: `test_compat_mcp` x2 (config backup, also at the base),
`test_building_imports_no_handler` (fixed 5941874138), conformance `background_output...[modal_managed]` (timing at
load 26; passes on rerun, `s1/rerun.txt`). MCP judges before/after: `_refs/tmp/tools5/mcp/{before,after3}.txt`.
Ratchet (`rw/audit`'s slop.py, hermes.tools) before -> after: late imports 172 -> 137, broad excepts 101 -> 95,
unowned threads 17 -> 12, module strings 49 -> 49, ruff 7 -> 6. Replays: `_refs/tmp/tools5/replay/results.txt` (5).

## MERGE POINT (round 3, step 0: the conversion): `rw/tools` at 1778c940dc (contains main f1f9c6375a)

Merge this one (it carries 0560aff830 and the backends' merge 0c75bee921..40bf22169f). Crossed by P dd8480d7dc
(4d2bc33f02), codemod (e2dbd22a91), `-s ours` CONV 92503f9f90, main f1f9c6375a (cfa9b24b21). Agent files: both
behaviours kept (`plans/agent.md`, "From tools ... crossed the conversion"). Evidence: package + agent tests at
cfa9b24b21 through `shards.py --main` (`_refs/tmp/tools5/s0/run.txt`): 1 failed (`test_tools_import_cost::
test_every_root_name_still_resolves`, main's conversion added submodules to `__all__`; fixed in 1778c940dc), 809
passed, 15 skipped (9 apptainer without HERMES_TEST_APPTAINER, 6 live), 3 xfailed; at 1778c940dc the conformance
suite over docker and singularity (real Apptainer) and the import-cost file: all pass, no instance or container left
(`s0/conformance.txt`). Turns 36/36, MATCH 40/40 (`s0/turns.txt`). ty, ruff F/I001/TID251 (src), boundaries clean.
Known red not mine: `test_compat_mcp` 2 (`hermes mcp list` leaves a `backups/config/config.yaml.good.*`, the config
loader's backup); `tests/property/test_core_home.py` 2 unused imports (ruff F401, on main too).

## ROUND 3, resumed after the fifth stop (2026-12-11 17:10): progress
- Step 0 (conversion): `rw/tools` cfa9b24b21 = P (4d2bc33f02) + codemod (e2dbd22a91) + `-s ours` CONV + main
  f1f9c6375a; 1778c940dc fixes the root's submodule names. Agent-file resolutions written in `plans/agent.md`
  ("From tools ... crossed the conversion"). Turns 36/36, MATCH 40/40 (`_refs/tmp/tools5/s0/turns.txt`). Package +
  agent tests: `_refs/tmp/tools5/s0/run.txt`.
- Item 1 (MCP on the SDK): `rw/tools-mcpsdk` (worktree `wt2/deps-mcp`, taken over from deps' helper) merged into
  rw/tools at 9bd0ce74b2. MCP judges (11 files incl. the differential with main, `_refs/tmp/tools5/mcp/`): before
  (rw/tools 1778c940dc) 2 failed / 73 passed / 0 skipped in 63 s; after (rw/tools-mcpsdk 1ee… after3) 2 failed / 77
  passed / 0 skipped in 50 s; the 2 failures are `test_compat_mcp`'s config backup on both. SDK behind one seam
  (`mcp/client/attempt.sdk()`); start-up equal (`--version` 35 vs 36 ms, `--help` 43 vs 50 ms min of 10 under load).
- Item 4 replays: `_refs/tmp/tools5/replay/replay.py` (revert, expect red, restore, expect green); results in
  `replay/results.txt`. Package + agent tests at 9bd0ce74b2: `_refs/tmp/tools5/s1/run.txt`.
- Helper `rw/tools-speech` (worktree `wt2/tools-speech`): speech rows (7 built to proven, 3 streaming absent).
- On `rw/tools-mcpsdk` after a37cdd608c, not yet in rw/tools (the pooled run holds the worktree): 6a87e21f9e (the
  SDK side typed: py_types any 1167 -> 1164 for hermes.tools; still over its baseline 1148, as 1778c940dc was:
  any 1150, bare_time 87 > 79 from the backends' float timeouts), f8bf7df07a (toolsets 0/49 -> 49/49 proven: a
  per-toolset membership comparison with main's resolve_toolset, and the ledger's `toolset_proofs`).
- Speech helper merged (rw/tools 193762550a): speech 14 -> 23/24 (`plans/tools-speech.md`; only tts:neutts, py<3.14).
  Proposed REASONS rows SPK-3/4/5 there. Running now: helper `rw/tools-handlers` on `_refs/tmp/tools5/briefs/absent-tools.md`.
- Handlers helper merged (rw/tools ea2a4be3af; head 93c43ad307): video_analyze, x_search, video_generate +
  xai_video_edit/extend, each compared with main (`test_tools_video_vs_main.py` 19, `test_tools_x_search_vs_main.py`
  19, `test_tools_video_gen_vs_main.py` 33). Proposed REASONS rows: video download retries only timeout/429/5xx (main
  also retries a 404; images fixed in b4cf114f68); oversize video error names the cap; x_search: expired xAI login is a
  401 not a refresh, a string handle list is one handle, ConnectionError text. Not built: FAL/OpenRouter/DeepInfra
  video backends (`provider_not_built`), xAI login refresh for video (main c9a3f36f56). discord/a2a needs: plans/gateway.md.
- Queued after it: `Backend.run(timeout: Seconds)` (the type ratchet's bare_time, 88 > 79); the hosted backends
  (daytona/modal/vercel) compared through main's tool on the replayed wire; browser camofox/sandbox (absent).
- Pooled 3x shuffled run (530 property/integration/e2e tests of the package x 3 passes, one process, seed 1211, at
  a37cdd608c, load ~17; `_refs/tmp/tools5/pooled-1211.txt`): 2 failures, both `test_tools_session_search_query::
  test_any_query_answers...` on the counterexample `0<NUL>0` (a real bug, not order: passes 2 and 3 replayed it;
  fixed b9c415163f, kept as an `@example`); threads left 0, child processes 0, containers 0, Apptainer instances 0,
  git status clean. In rw/tools at 70e47fc525.
- Leaked Apptainer instances (9) and conformance containers (9), all from one pytest run at ~13:10: stopped and
  removed; each conformance rig now sweeps what it started (1778c940dc).

## MERGE POINT (round 3, items 1 and 2): `rw/tools` at 0560aff830 (contains main bd66f8a35e)

Merge it. Items 1 and 2 are done; items 5 (live) and the plugin asks too; items 3, 4, 6 continue after it.
- Agent lead: the image-carrying result is `ToolOutcome.parts: tuple[Part, ...]`, `Part = TextPart | ImagePart`,
  `wire_part` (settled, written in `plans/agent.md`; rw/agent-timg is in this branch through rw/agent 097102369c, so
  this branch carries it and the type is mine); `native_tool_images` follows the route; a session gets the
  profile's MCP hub; plugin `[[mcp]]` servers and skills reach sessions; `<untrusted_tool_result>`.
- RPC lead: `hermes.tools.media.tts.speak(text, speech) -> Spoken | Unspoken` (1e96448e75).
- Evidence: my package at 5ac70f8def, 78 files (tools property, integration, differential with HERMES_MAIN, e2e):
  522 passed, 2 skipped, 1 failed (`test_tools_mcp::test_lazy_server...`, a 1.5 s connect assumption at load ~35,
  fixed in 63e208d2c0; 20/20 in its file after). Full sharded suite at b9a9100ba6 (load ~45, 2,693 s):
  160 failures in 17 files (`_refs/tmp/tools4/r3/full-b9a9100ba6.txt`); mine was one
  (`test_core_tools_surface::test_building_imports_no_handler`, fixed 5ac70f8def); the rest are other packages'
  (cli repl/version/profile/status/slash differentials, `dir_hash` missing from `skills.sync` that
  `test_cli_skills_vs_main` imports, gateway/discord/redact timing at that load, type ratchet for cli/model/plugins);
  rerun of the 17 files on main bd66f8a35e (`_refs/tmp/tools4/r3/base/`): 186 failures there. Failing here and
  not there: 3 cli profile, gateway loopback, discord, 3 core redact (all pass rerun on this branch at lower
  load), cli repl `first-run-consent` (fails 1 in 2 on main too), and mine (fixed). 0560aff830 fixes the cli skills
  differential (it imported `dir_hash`, which I had renamed `tree_hash`; 40 cases failed on main for that).

## Backends (item 3): merged into rw/tools at 0c75bee921..40bf22169f; NOT yet a merge point

`rw/tools-backends` (helper, 11 commits to 658dfe46a1) merged; exec + conformance + credential tests green after the
merge (`_refs/tmp/tools4/r3/exec-merged.log`). Holding the family merge point on one thing: `py_types.py --check`
has hermes.tools over its baseline by 8 bare timeouts, 2 bare paths, 2 Any (the helpers around `Backend.run`,
whose `timeout: float` is the base's; vendor SDK handles). Next: `Backend.run(timeout: Seconds)` through the
backends (tried: 39 ty errors across exec, code/_remote and the docker/modal helpers' literal timeouts; each
caller converts once with `hermes.core.units.seconds`), then write the merge point here.

| Backend | Checked how | Tests |
|---|---|---|
| local, docker | run for real | `test_tools_exec_conformance.py` (9 properties each) |
| ssh | real, sshd in a container (`tests/integration/backends/Dockerfile.sshd`) | same 9 |
| singularity | real, rootless Apptainer 1.6.0 under `_refs/tmp/tools4/backends/apptainer/` (`HERMES_TEST_APPTAINER`) | same 9 |
| modal (direct, managed), daytona, vercel_sandbox | replayed: wire recorded from main's client code, SDK stand-ins + local HTTP gateway, commands run in a real container | same 9 + `test_tools_exec_hosted_wire.py` |

Each property fails on its broken variant (`HERMES_CONFORMANCE_BREAK=<name>`; `_refs/tmp/tools4/backends/broken/`).
Fixed on the way: interrupt now ends the command on the far side (docker/ssh/singularity/hosted); remote scratch
removed on close; FileJob's last output kept; singularity `exec --cleanenv`; stdin on daytona/vercel (execute_code);
Modal stdin in 1 MiB pieces, snapshots `ttl=None`; daytona restarts a stopped sandbox; vercel finds its home.
With an account: `uv sync --extra modal|daytona|vercel`, export the vendor credentials, then
`HERMES_CONFORMANCE_LIVE=1 uv run pytest tests/integration/test_tools_exec_conformance.py -k <vendor>`, and check the
vendor console that no sandbox is left.

Proposed REASONS.md rows (not yet written there): (1) a stop ends the command in a hosted sandbox, not the sandbox
(main d684d7ee7e stopped it); (2) closing a conversation removes its remote scratch (`/tmp/hermes-<id>`; main left
`hermes-snap-*` in `/tmp`, which may hold exported secrets); (3) singularity `exec --cleanenv` (main's plugin
b108680 does not; a host TMPDIR broke mktemp inside); (4) daytona does not resume pre-0.225 sandboxes found by label
(main 18862145e4); TS12 credential pin across launch paths and backends (b9a9100ba6).

## Round 3 (2026-12-11, from 59798bfea8): fixes, backends, shape and types

Kickoff items: (1) red/flaky on main + the credential pin across backends and launch paths; (2) image parts type
(agent), host `speak()` (rpc), approval-timeout check, `skill_manage` for the review (agent), a light package root
(cli start-up); (3) terminal backends behind one contract with one conformance suite; (4) browser, speech, vision
to main's behaviour; (5) live multi-tool runs on three vendors; (6) module names (for `plans/structure.md`) and
typed tool arguments/results. Scratch `_refs/tmp/tools4/`.

### Progress log (round 3)
- 59798bfea8 merged (fast-forward), `uv sync --all-packages` done.
- 8781002e9f TS02: the detector WAS super-linear: `Exec.args` rebuilt per index inside `credential_upload`
  (`' $d'*712`: 15x work for 8x input) and launcher chains copied the argv per peel (`'env '*1000`: 33x). Fixed
  (args computed once; >32 stacked launchers = nesting refusal, like MAX_NESTING). The test now counts work
  (`sys.monitoring` PY_START+JUMP), not wall time; a separate 4 KB check keeps a 1 s wall bound for regex
  backtracking. Broken variant `_refs/tmp/tools4/ts02/broken.log`.
- MCP race: 4 parallel stress runs of TestLifecycle + TestSurfacePin all pass; jitter driver
  `_refs/tmp/tools4/mcprace/jitter.py` (random delays in the in-process server) running.
- (reconstructed from git after the usage-window stop) 378791e612 light package root (import 139 ms -> 5 ms,
  `test_tools_import_cost.py` counts modules); b614cd4de9 MCP race fixed (live with a dead session; close() during an
  attempt), both now TS15 machine inputs; 79da9f8b82 merged rw/agent (with rw/agent-timg); f498a9b7d2 `Part =
  TextPart | ImagePart`; cd2d1f8a3d `native_tool_images` follows the route (`hermes.tools.vision.routing`, 398/400
  equal main); 1e96448e75 `speak(text, speech)`; 8023344a2d review skill write equal main. wip 4f32b50e1a: the
  launch-path credential test (draft, unverified).
- Resume (usage window, 12:00 UTC): verify wip, merge main (6b35754420+), run suites, write merge point.
- 037a7ae58a merged rewrite/first-principles 6b35754420 (clean). b9a9100ba6 TS12 launch paths finished: terminal
  fg/bg + process tool, execute_code, skill inline shell, TTS command, MCP stdio, docker, ssh (sshd AcceptEnv *),
  real `hermes -z`; each fails on its broken variant (`_refs/tmp/tools4/r3/cred-broken.log`). Plugin tools run
  in-process; a plugin provider's program is pinned by the plugins lead.
- Approval-timeout patch (98ae8354dc): `Approval.timeout` filled by the gate from `approvals.timeout`: where I would
  have put it. Agent plan already records the settled `Part` type as mine (rw/agent-timg merged via 097102369c).
  Structure grouping already written in `plans/structure.md` ("From tools").
- Full sharded run at b9a9100ba6 started (`_refs/tmp/tools4/r3/full-b9a9100ba6.txt`, machine load ~45).
- Helper `rw/tools-backends` restarted from `_refs/tmp/tools4/briefs/backends.md` (commit every 20 min).
- Next (mine): MCP hub reaches sessions (agent lead's find; `tests/e2e/test_tools_mcp_session_e2e.py` fails today:
  a configured server's tools are never offered) + plugin `[[mcp]]` rows into the hub; then plugin skills.
- 4eaa72ee31 MCP reaches sessions: `hermes.tools.mcp.shared(home, environ)`, `agent._open.mcp_hub(setup)` (surface
  refreshes with config + plugin `[[mcp]]` rows, native name wins, `plugins.mcp_tools.<name>` overlay); 2 e2e via
  `hermes -z` (configured server; plugin server with exclude filter), broken variants fail. Still open: the sampler
  (`ToolContext.sampler` from `auxiliary.mcp`) is not wired; `/reload-mcp` (cli) should call
  `shared(home, environ).refresh(config, extra=...)`.
- ac8662715e plugin skills (`hermes.tools.skills.plugin_skills`: index under "plugin", skills_list, skill_view
  `plugin:skill` with main's bundle banner; e2e). 18395a8e3d `<untrusted_tool_result>` (`hermes.tools.wrap_untrusted`
  at `Transcript.add_result`; differential byte-equal to main). Both written back in `plans/agent.md`.
- Item 5 live (18395a8e3d, `_refs/tmp/tools4/live/run.py`, summary `live/summary.txt`): 4 tasks (edit+test, web
  search, browser on a local page, delegate) x 3 vendors (anthropic/claude-haiku-4.5, google/gemini-3.6-flash,
  deepseek/deepseek-v4.1-flash): 12/12 answered right (delegate: deepseek counted case-insensitively, 4 vs 3; a model
  reading, not a tool). openai/* is refused for this account (upstream policy block); gemini-2.5-flash is gone from
  OpenRouter. No misuse traced to this build's text: haiku called read_file on a directory (gets main's listing),
  and called `capture_screenshot()` without printing its path (no picture attached: main's `_find_screenshot`
  needs the printed path too), then printed it. All web/browser results arrived inside `<untrusted_tool_result>`.
  Side effect fixed: a first run's model ran `pip install pytest` into the shared baseline-runtime Python
  (uninstalled; the task now runs `python test_calc.py`).
- d6e7c1a707 type ratchet held: hermes.tools back at its baseline (any 1148, any_map 767); `py_types.py --check`
  still fails on the base for other packages (agent optional_bag, cli, model, plugins, hermes_plugin).
- Start-up (d6e7c1a707, 5 alternating runs each, machine load ~36 of 24 cpus, so absolute numbers are inflated):
  `--version` new 37.1 ms [32.0..95.5] vs main 297.6 [286.1..378.4]; `--help` new 60.2 [58.3..75.4] vs main 622.1
  [615.7..739.1]; bare `hermes` to the prompt glyph new 609.5 [517.3..676.9] vs main 2774.1 [2487.6..3518.5]
  (`_refs/tmp/tools4/bench/{cli_bench,prompt_bench}.py`). The 250 ms first-prompt budget needs a quiet machine to
  judge; the import guard is `tests/integration/test_tools_import_cost.py` (modules loaded, not time).
- 26278727b2 `hermes.tools.skills` exports `Manifest`/`ManifestError`/`read_manifest` (compat's ask; cli's
  skills_check reads them there). fdf4144f36 named profiles borrow the root's sign-ins in the web/image/x_search
  tools (`hermes.tools.net.logins`; compat's real-home finding). 0c75bee921 merged main bd66f8a35e.
  5ac70f8def `hermes.tools.vision` root lazy (my cd2d1f8a3d had made the surface build load handlers:
  `test_core_tools_surface::test_building_imports_no_handler`, found by the full run).
- Package run at 5ac70f8def (78 files, 4 shards): `_refs/tmp/tools4/r3/pkg-5ac70f8def/`.
- Types (scripts/lint/py_types.py, hermes.tools): at 59798bfea8 any 1148, any_map 767, 39,860 lines; at 18395a8e3d
  any 1165, any_map 778, 40,750 lines. Modules 211 (123 `_`) -> 217 (125 `_`; new ones plain-named).

## Interface table

Import from the package root (`from hermes.tools import run_tool`), or from a subpackage root where named.

### Building the tool list and running a call (for `agent`)

Round 4: the package root holds types only (no PEP 562 map). Import `build`/`ToolSurface` from
`hermes.tools.registry.surface`, `run`/`normalize` from `hermes.tools.registry.dispatch`, `restore_from` from
`hermes.tools.knowledge.todo.handler`, `ensure_bundled` from `hermes.tools.knowledge.skills.sync`, `wrap` from
`hermes.tools.untrusted`; vision names from `hermes.tools.media.vision.{handler,in_conversation,video,routing}`.
`ToolOutcome(content, end=DONE, parts=())` with `End = Done | Failed(ToolError) | Denied(by, reason, pending) |
Cancelled(started, reason)`; `ToolOutcome.failed(content, kind)`; `.status` derived. Exec root adds
`follow_process(state, id, after) -> OutputChunk | None`, `send_to_process(state, id, text, eof=False) -> Stdin | None`;
`ConversationState.observe_output`.

| Name | One line |
|---|---|
| `ToolSpec(name, toolset, schema, handler, available, render, deferred, parallel_safe, max_result_chars, guard)` | One tool as a row; `handler(args, ctx) -> str` named `"module:function"` (imported on first call) or a callable (MCP, plugins). `guard` names the approval request the call needs (terminal, execute_code). |
| `build_surface(ctx: SurfaceContext, *, context_length=None) -> ToolSurface` | Select toolsets, check availability, render, sanitize, defer behind tool_search. |
| `ToolSurface` (`tools`, `names`, `lookup(name)`, `served(name)`, `to_json(version)`, `pinned(text)`) | The pinned tools[] of one conversation; `pinned` restores a stored pin byte for byte. |
| `SurfaceContext(platform, model, provider, oneshot, config, environ, enabled_toolsets, disabled_toolsets, packages, assume_available)` | All a surface build may read. |
| `ToolContext(home, cwd, environ, config, session_id, platform, state, packages, cancel, turn, ask, progress, oneshot, guardian, approval_note)` | All a handler may read. `ask` reaches the user (None: nobody can answer), `progress(text)` reports a line, `oneshot` marks `-z`/`-q`, `guardian` is the smart-approval model call (None: escalate to a person), `approval_note` is set by the gate for the handler's result. |
| `normalize(call, surface) -> ToolCall`, `run_tool(call, surface, ctx) -> ToolOutcome` | The name the transcript records; one call to its one result, never raises. The approval gate runs inside `run_tool` before the handler. |
| `ToolOutcome(content, status)`, `Status` | The result and how it was produced. |
| `Provisioner` (`available`, `supported`, `ensure`), `NoProvisioner`, `ProvisioningUnavailable` | Optional packages; `pm.Extras` plugs in as `packages=`. |
| `ConversationState` (`close()`) | Mutable state one conversation's tools share; `close()` tears down what it started (containers, background processes). The agent calls it on `Session.close`. |
| `Approval`, `Clarify`, `Secret`, `ApprovalReply`, `ClarifyReply`, `SecretReply`, `NoReply`, `Outcome`, `Decision`, `Asker` | Questions a tool puts to the user (agent plan G1/G2). |
| `Guardian = Callable[[str, str], str]` (module `hermes.tools.approval`) | `(system, user) -> answer text` from the auxiliary `approval` model; the agent wires it from `auxiliary.approval.*`. Raise or return "" to escalate. |
| `restore_todos(rows, state) -> bool`, `sync_bundled_skills(home, *, config=None, environ=None)`, `threats.scan(text, scope)` | Unchanged from core. |

### Approval (`hermes.tools.approval`, for `cli`'s `hermes approvals test`, `/yolo`, `/approvals`, gateway)

| Name | One line |
|---|---|
| `Policy.read(config, environ, *, platform, oneshot, yolo)` | `approvals.*`, `command_allowlist`, `HERMES_YOLO_MODE`, unattended context, parsed once. |
| `decide(command, policy, grants) -> Decision` | Pure: floors, container skip, yolo/off, allowlist, unattended policy, grants; `Decision` is `Allow(note)`, `Block(message, summary)` or `Ask(keys, description, one_shot, smart)`. |
| `Gate` / `check(request, ctx) -> Verdict` | The state machine: `Decision` -> guardian -> person via `ctx.ask` -> persisted grant. |
| `detect.scan(command, *, protected=()) -> Scan` (`hermes.tools.approval.detect`) | The linear shell parser and rule table: `Finding(key, hardline, content, command)`. |
| `Grants` | Session grants (per conversation) and the permanent `command_allowlist` (re-read on change, written by one locked per-key patch). |

| `visible(text, *, prose=False) -> str` (`hermes.tools.approval`) | The copy a person is shown: invisible code points escaped, hiding whitespace collapsed (main's `sanitize_command_for_display`). The gate applies it to every `Approval`; clarify applies the prose reading. |

### Tool lines (`hermes.tools.preview`, for `rpc` `tool.started`, `cli` tool rows, `gateway` progress)

| Name | One line |
|---|---|
| `preview(tool, args, limit=0, *, t=english, friendly=True) -> str \| None` | main's `build_tool_preview`: the few words beside a tool's name (`main`'s TUI sends it as `context` with `limit=80`). Never raises. |
| `labels(tool, args, limit=0, *, t, friendly) -> list[ToolLabel]`, `ToolLabel.as_payload()` | main's `tool_labels_for_call` (the TUI's `labels` on `tool.start`): bridged `tool_call` entries, `tool_search`/`tool_describe`, `mcp__*`, `connectors__*`. |
| `emoji(tool, default="⚡")`, `summarize_shell(command, t)`, `mask_typed(code)`, `shown_args(tool, args)`, `english(key, **v)` | Each stock tool's emoji; a shell line's working parts; typed browser text masked; args safe to show; the English catalog entries (pass the caller's `t` for other languages). |

### Speech outside a tool call (`hermes.tools.media.stt`)

| Name | One line |
|---|---|
| `transcribe(path, HomeSpeech.of(home, environ, packages=None)) -> Transcript` | A voice note through the profile's `stt.*` as on disk now; the gateway's `_assemble._transcriber` wraps it. |

### Execution (`hermes.tools.exec`, from `rw/tools-exec`)

| Name | One line |
|---|---|
| `isolated(config, environ) -> bool` | The configured backend cannot touch the host: docker without host mounts, singularity, modal, daytona, vercel_sandbox (the gate then applies only `approvals.deny`). |
| `policy(config, environ) -> TerminalPolicy`, `PolicyError`, `BACKENDS`, `unavailable(policy, environ, packages, which) -> str \| None` | Parsed `terminal.*` / `TERMINAL_*`; one `BackendSpec` row per backend; main's "why not" wording (for `hermes doctor`). |
| `Notice(kind, session_id, text, title, payload)`, `completions(state) -> list[Notice]`, `next_completion(state, timeout)`, `expecting(state)` | Background-process notices for the agent to deliver as user messages after a turn (text is main's `[IMPORTANT: ...]`); drain skips results already consumed by wait/log/kill/acked poll. |
| `child_environ(environ, grants)`, `run_bounded`, `run_text` | The allowlisted child environment (TS12) and bounded helper runs. |
| `ConversationState.on_close(fn)` / `.close()`, `ToolContext.async_delivery` | Teardown of what a conversation started; `async_delivery=False` for one-shot, cron, kanban workers. |

### Interfaces I added for others

- From T7: cli lead: `hermes.tools.toolsets` (`Table.load`, `platform_error`, `list_text`, `change(ConfigStore, ...)`, `summary_text`, `Facts.read`); desktop/rpc leads: `ToolContext.desktop: Desktop = Callable[[method, params], reply]` (methods listed in `types.py`); I changed `rpc/handlers/capabilities.py` to the new toolset API.

- From T6 (agent lead): one `hermes.tools.mcp.Hub(home, environ)` per profile per process; pass `mcp=hub` into `SurfaceContext` and `ToolContext`; `hub.refresh(config)` at session start and `/reload-mcp`; `hub.close()` at exit; wire `ToolContext.sampler` (`Sampler`: `(system, [(role, text)], max_tokens, model) -> (text, model)`) from `auxiliary.mcp`. CLI lead: `hermes.tools.mcp.commands` (`add`, `remove`, `set_enabled`, `logout`, `login`, `rows`, `get`, `test`/`probe`, `servers`, `resolve`; `NotConfigured` = exit 3).

- From T5a: STT `hermes.tools.media.stt.transcribe(path, ctx, models=...)` (cli/gateway); auto-TTS `spoken_text`, `THINK_TAG_NAMES` in `hermes.tools.media.tts` (gateway); `/browser connect` -> `hermes.tools.browser.connect(state, url)`/`disconnect`/`live_endpoint`; `hermes computer-use` -> `hermes.tools.computer_use.driver_command(ctx)`/`driver_environ`/`release(state)`; packaging must include `**/*.wav`; open: multimodal tool results (screenshots), children dying with a SIGKILLed Hermes.

- From T5b: `ToolContext.programmatic` (execute_code's own calls read like main's script calls); execute_code reads the pinned surface from `ctx.state.extra["tools.surface"]` (agent lead: put it there, or a field later); `/skills approve` (cli lead) calls `hermes.tools.skills.manage.replay(payload, ctx)`; cron lead: lift `tools/cron/_store.py`, `_schedule.py`, wire `run`; gateway lead: session_search has no profile-isolation flag on a multiplexed gateway.

- For the agent lead: call `state.close()` on `Session.close`; deliver `exec.completions(state)` after each turn (`next_completion`/`expecting` for idle waits); set `ToolContext.async_delivery=False` for one-shot/cron/kanban; wire `ToolContext.guardian` from `auxiliary.approval.*`.

- `hermes.agent._open` (agent lead): passes `oneshot` into `ToolContext` (one line).

## Judges

- `python3 scripts/contracts/capture.py check --only turns --hermes '/home/dev/workspaces/_refs/wt2/tools.sh /home/dev/workspaces/_refs/wt2/tools/.venv/bin/hermes'`: turns stay 36/36.
- Prompt surfaces: `tests/integration/test_tools_prompt_surface.py` builds each of the 9 surfaces in `contracts/fixtures/prompt_surface/` through `build_surface` and compares tools[] (names, order, schemas, deferral).
- Approval: `tests/differential/test_tools_approval_vs_main.py` (corpus from main's tables and tests, generated commands): misses = 0.
- Per handler: `tests/differential/test_tools_<family>_vs_main.py`, same call through main and here, result text and disk compared.
- `pytest tests/property/test_tools_* tests/integration/test_tools_* tests/integration/test_core_tools_*`.

## Slices

| # | Slice | Judge | Budget | Done |
|---|---|---|---|---|
| T1 | approval detector (agent `rw/tools-detect` stalled uncommitted; finished in `rw/tools-detect2`) | differential misses 0; TS01, TS02, CRON-12 properties | 3,500 | merged bafa86d9f2..d8954aef47 + 0e7bb6defe: 14,564 commands (7,078 corpus + 7,486 generated), misses 0 (17 lines bash refuses or runs as another program, re-checked with bash), hardline downgrades 0 on runnable code (31 on text bash never runs: asked, not refused), 42 first-key mismatches (ranking), corpus scan 3.09 s vs main 19.76 s; 4,861 lines (over: rule-for-rule parity) |
| T2 | approval gate: policy, decide, state machine, grants/allowlist, guardian hook, ask; in `run_tool` | integration (real config files, ask replies), TS03, TS04 properties | 1,500 | 6b17755bfb, 0e7bb6defe: 17 integration/property tests pass; turns 36/36 |
| T3 | execution backends, spawn/kill, terminal background, process_manage (agent, `rw/tools-exec`) | differential vs main; TS11-TS14 | 9,000 | merged b140501540 (f9613a4c94..0472c9b4e7): 52/52 calls equal to main on local; docker + ssh real; modal/daytona/vercel SDK unverified; 3,547 lines |
| T4 | prompt-surface check for 9 surfaces | 9/9 tool lists | 300 | 4d9b03506d (wire bytes 9/9 except image_generate + tool_search catalog; reachable 8/9, desktop GUI tools missing) |
| T5b | execute_code, skill_manage, session_search, cronjob_manage (agent, `rw/tools-handlers`) | differential per handler | 6,000 | merged (c47fed442c..a9c3c9c581): skill_manage ~110 calls equal; execute_code 31 calls (terminal step after T1); session_search 85/88 (3 intended, C01); cronjob 99/103; ~5,460 lines |
| T5a | web, vision, image_generate (+render), tts, stt, browser tools, computer_use (agent, `rw/tools-media`) | stand-in vendors, differential | 12,000 | merged f2f795a707: web 33 cases, vision 15, image 19 + render 480/480 rows, tts 22, stt 21/23 (2 intended), real Chromium, cua-driver on Xvfb; Krea/OpenAI-Codex image not built; ~11.5k lines; dep cryptography==50.0.2 |
| T5c | delegate_task tool side | agent lead (`hermes.tools.delegate`) | | agent |
| T6 | MCP client, config keys, connection state machine, late tools via tool_search/tool_call (agent, `rw/tools-mcp`) | real stdio servers; TS15 | 5,000 | merged fc63ee9270: own JSON-RPC on stdlib (stdio, Streamable HTTP, SSE, OAuth); 34 integration, 20 differential (1 intended TS07 diff); TLA+ `formal/mcp_connection/`; tools[] build 0.156 s vs main 1.224 s with 3 servers; 4,552 lines |
| T7 | toolset table + `hermes tools` functions; desktop GUI tool specs; skills index cache (agent, `rw/tools-sets`) | TS09; cli differential; desktop surface | 2,500 | merged 9c8e803d4e (314d6e2275, c8467d0e97): 300 configs x 27 platforms equal main; 300 list/enable/disable + 80 --summary runs equal; 9/9 surfaces incl. desktop; skills index warm 7.1 ms vs main 18.2 ms at 185 skills |

## Decisions

| # | Decision | Why |
|---|---|---|
| K1 | Detection is one linear parse into simple commands; rules are predicates over commands; regexes only on single words. | TS01/TS02: main's regexes miss shell spellings and run super-linear. |
| K2 | The gate is inside `run_tool` (spec field `guard`), not inside each handler. | One place decides; a handler cannot forget it. |
| K3 | A person is reached only through `ctx.ask` (agent's question channel); no gateway queue, CLI prompt or pending-approval result shape lives here. | The agent owns the channel; every surface answers the same `Approval` question. |
| K4 | The smart guardian is a collaborator (`ToolContext.guardian`); absent means escalate. | `tools` sits below `agent`; the aux model route is the agent's. |
| K5 | `command_allowlist` writes are one locked per-key patch through `ConfigStore.update`. | TS04: whole-file rewrites lose hand edits. |

## Line counts

| After | tools |
|---|---|
| start (d0fd438a57) | 7,700 py (9,652 incl. JSON) |
| 43262a3d7d | 41,476 py + 5,217 JSON (media 4,658; rest as c484f8152b) of 65k |
| c484f8152b | 40,827 py + 5,210 JSON (approval 5,780, mcp 4,541, media 4,012, exec 3,547, skills 3,346, browser 3,028, root 2,916, web 2,147, cron 1,786, files 1,633, sessions 1,281, specs 1,056, toolsets 889, computer_use 872, preview 750, memory 584, vision 498, todo 277, code 963, net 921) of 65k |
| ddd734ea96 | 39,948 py + 5,209 JSON (approval 5,719, exec 3,547, mcp 4,541, media 3,991, browser 3,028, skills 3,314, web 2,147, cron 1,786, sessions 1,281, code 963, toolsets 884, net 921) of 65k |

## Progress log

- Start: rw/tools at d0fd438a57 (= rewrite/first-principles). Agents started for T1 and T3.
- Merged rw/agent (prompt surfaces, clarify, ask channel). Gate code + tests committed (WIP until T1 lands: `approval.decide` imports `detect`).
- (done) Next agents when slots free: MCP (T6), media/web/browser family (T5a), skill_manage/session_search/cronjob/delegate/execute_code (T5b, after T3), toolsets + `hermes tools` (T7). Toolset data from main dumped at `tmp/tools3/ts_dump.json`.

## Asked by gateway (run 2)

- Speech-to-text for chat voice notes: the gateway hands each voice note to `hermes.gateway._media.Transcriber`
  (`async (Path) -> Heard(text, empty, error)`); `Runtime.transcribe` is None in this build, so the model is told
  `[voice message could not be transcribed automatically; the audio is available at: <path>]` (`main`'s failure
  text). A transcription function in `hermes.tools` (main's `stt.*` config, providers) the gateway can call is all
  it needs; it then echoes `🎙️ "<text>"` to the chat as `main` does.

## Intended differences from main (tools)

- Approval: text bash never runs (quoted prose, comments, copied heredocs) is asked about as main asks, but no floor refuses it (main hardline-blocks e.g. ``echo '`rm -rf /`'``); TS01's commands main missed (case arms, chrt/taskset/unshare/nsenter/pkexec/runuser/strace, `echo .. | sh`, brace expansion, `env -S`) are caught; `command_allowlist` "always" writes patch the one key (TS04); the smart guardian is a collaborator (absent = escalate).
- Exec (rw/tools-exec report): allowlisted child env (TS12); redact-then-cut everywhere (TS11); background commands in the conversation's wrapper; notices name `process_manage`; `processes.json` merged under a lock; remote deadline via `timeout -k 2`; pty 24x80; docker image change recreates the container.
- Handlers: skill_manage resolves names through skill_view's catalog, keeps CRLF on exact patch; execute_code kernels only on local; session_search queries like `--force` find matches (C01); cronjob refuses `every 0m`.
- Media: one address classifier; extract cache index under a lock; per-conversation browser/search state; xAI base-URL override only for x.ai hosts.
- MCP: renamed keys inside unions reach the server in its spelling (TS07); late tools only via tool_search/tool_call (TS08); parked servers retried at every reload.
- Skills sync: two processes syncing one home at once are serialized by `skills/.bundled_manifest.lock` (main had no
  lock and could drop manifest rows; healed on a later sync). The lock file is the only new file a user may see.
- Image: an interrupt during a Krea job poll ends the call at once (main keeps polling up to 180 s, ignoring the
  interrupt); connection-failure wording comes from a different HTTP library; an expired Codex token in a credential
  pool is not refreshed before reporting no login (main may refresh it; unchecked).
- Toolsets: `.skills_prompt_snapshot.json` holds this build's format (main rebuilds on reading it and vice versa).

- ddd734ea96: all slices merged; rewrite/first-principles (0c232db7e6) merged in (registry users moved to `hermes.tools.toolsets`: `cli/repl/banner.py`, `gateway/_assemble.py`). Full contract check MATCH 492/497 (the 5 are db/home files other leads own); turns 36/36. integration+property+e2e: 1526 passed, 1 failed (`test_agent_compaction.py::test_ac10...`, fails the same on rewrite/first-principles).
- Open: the `rw/tools-detect` agent stalled without reporting; its worktree is abandoned (its files live on in `rw/tools-detect2`).

## Resume after the second host restart (2026-12-11 04:27 UTC)

- Every helper had committed and been merged before the restart (rw/tools-detect2 d8954aef47, rw/tools-mcp
  fc63ee9270 both in ddd734ea96); nothing was lost. `wt2/tools-detect` (untracked `approval/detect/`, byte-identical
  to bafa86d9f2's copy) and its empty branch removed.
- Fresh run at ddd734ea96 before changing anything: tools property + integration + differential (HERMES_MAIN set),
  537 tests, 0 failed, 2 skipped (`_refs/tmp/tools3/r1/pre-merge.txt`).
- af724bd9d5: merged rewrite/first-principles (72ec92f73e: 22 platform adapters). Only conflict uv.lock, regenerated
  (cryptography==50.0.2 now core here and in the teams/google-chat extras). turns 36/36 after the merge.
- Commits after the merge: 5b5f49827d approval display copy; f17333f7d0 `hermes.tools.preview` (8,841 inputs equal
  main); bde94786d2 skills sync lock (4 racing processes; broken variant fails 3/3,
  `_refs/tmp/tools3/skills-sync/broken.log`); aec52e1aa1 gateway platform via `Table.knows`; c2bee3b7c0 `HomeSpeech`;
  ec42e1e80f gateway voice notes transcribed (e2e); c484f8152b clarify display copy.
- Helper started: `rw/tools-image` (worktree `wt2/tools-image`, from c484f8152b): Krea + OpenAI-Codex image providers.
- 548c71c885 MCP surface-pin test waits; df7bf126c5 merged rw/tools-image (5749cf0e6a: Krea direct + Nous gateway,
  openai-codex; 43 new differential cases equal main); 43262a3d7d Krea schema follows main's model order (4 cases
  checked against main's `capabilities()`). Full contract check at 43262a3d7d: MATCH 492/497 (the same 5 cron/kanban/
  projects/home files other leads own); turns 36/36.
- Open flake (mine): `test_tools_mcp_surface_pin` fails about 1 run in 4 on this host with a LIVE server whose call
  fails twice (`STDIO_DIED_AGAIN`) after `server_comes_up a, b; server_dies a; server_dies a; config_gains_a_server`
  (trace `_refs/tmp/tools3/mcprace/traces.txt`); five direct reproductions (`race*.py` there) never fail, so it is a
  timing window not yet found. Hypothesis then reports FlakyFailure. Could be a real user bug (a reload right after
  two crashes leaves a connection that answers no call); next step: log the connection's transitions in the machine.
- READY TO MERGE: see "Merge readiness" below.

## Merge readiness (43262a3d7d; first declared at c484f8152b)

`rw/tools` at 43262a3d7d is ready to merge into rewrite/first-principles (it contains 72ec92f73e). Judges at this
commit: turns 36/36; contract check 492/497 (same 5 as the base); full property + integration + e2e + tools
differential run (`_refs/tmp/tools3/r1/43262-full.txt`): 1,869 passed, 2 failed; the only failures are two the base has (`test_agent_compaction::test_ac10`,
`test_core_text::test_chunks_rebuild_the_input`, files identical to rewrite/first-principles).

Complete (judged against main): approval detector + gate + display copy; local/docker/ssh execution, background
processes, process_manage; file tools; execute_code; skill_manage, skills index, bundled sync (now locked);
session_search; cronjob tool side; web_search/web_extract; vision; image_generate (FAL, OpenAI, xAI, DeepInfra, Meta,
OpenRouter, Nous); text_to_speech; transcription (+ gateway voice notes); browser tools (real Chromium); computer_use
(cua-driver on Xvfb); MCP client (stdio, HTTP, SSE, OAuth); toolset table and `hermes tools`; desktop GUI tool specs;
9/9 prompt surfaces; tool previews/labels; clarify display copy.

Since c484f8152b: image_generate Krea and OpenAI-Codex (complete, judged). Interrupting a Krea poll stops it at once
(main polls on for up to 180 s; recorded under intended differences).

Partial: modal, daytona,
vercel sandbox, singularity backends written to main's matrix but never run (no SDKs/accounts on this host);
multimodal tool results (screenshots reach the model as a path, not an image: needs agent/model support, asked in
plans/agent.md); delegate_task tool side is the agent lead's; the gateway's transcript echo is the gateway lead's.

## From cli (round 3, 2026-12-11)
- `/toolsets`, `/tools` and `hermes tools list` wait for main's toolset table as data (description, tool count,
  composites `hermes-*`, plugin toolsets) in `hermes.tools`.
- `/yolo` waits for a dangerous-command approval gate; the REPL's approval and secret modals are wired but no tool
  asks yet (skill readiness never asks for a missing required variable).

## From cli (round 3, after the restart, 2026-12-11)
- `hermes skills list` went from 63.6 ms to 99.7 ms after the merges: `import hermes.tools.skills` runs
  `hermes/tools/__init__.py`, which imports `dispatch` and through it `hermes.model` (57 ms of imports, 30 of them
  `hermes.model`, 88 dataclass decorations). A package root that imports only on first use (or `skills` not
  needing `dispatch`) brings it back.
- When `rw/tools` merges: `hermes tools list|enable|disable|--summary` and the `/tools`, `/toolsets` slash commands
  bind to `hermes.tools.toolsets` (`list_text`, `summary_text`, `change`, `platform_error`); `/yolo` to the
  approval gate. The cli lead wires them then.

## From the overall lead (2026-12-11): found by a live check
- On the main tree (your first round's terminal tool) a provider key in the session's environment reaches the shell and is
  saved in `cache/scratch/hermes-snap-*.sh` under the home. On your branch the same live run shows no `OPENROUTER` variable
  in the shell and no file holding the key, so your round fixes it: this makes merging your branch urgent. Make sure a test
  pins it end to end (a real session with a credential in its environment runs `env` through the terminal tool: the
  credential is in neither the output, the snapshot, nor any file under the home), for every backend that can run here.
- One-shot `--usage-file` still answers "not supported by this build yet" (the command-line lead's, noted there).
- 2026-12-11, on the main branch after your merge, two of your properties fail under load (machine load about 8):
  `test_tools_approval_detect.py::test_ts02_detection_is_linear` failed twice in a row, e.g. unit ' $d', k=89: 0.95 ms for
  k copies and 14.6 ms for 8k copies (15x, bound 12x). Find out whether the detector has a super-linear term for that shape
  (measure at 64x and 512x) or the bound is too tight for a loaded machine, and fix the right side.
  `test_tools_mcp_lifecycle.py::TestLifecycle` failed once in a full run and passed on rerun: with the 1-in-4 failure of
  `test_tools_mcp_surface_pin` you reported, treat the reload-after-two-crashes race as real until shown otherwise.

## From agent (round 3, 2026-12-11): tool results that carry an image
- Agreed field (answer to "say if you want tools to add the field first"): `ToolOutcome.parts: tuple[Mapping[str,
  Any], ...] = ()`, `main`'s `_multimodal` part list (`{"type": "text", ...}`, `{"type": "image_url", "image_url":
  {"url": "data:..."}}`); `content` stays the text summary (`main`'s `text_summary`) that every text-only reader and
  route uses. The agent decides per route what the tool message carries, as `main`'s
  `_tool_result_content_for_active_model` does. Built by an agent helper from `_refs/tmp/agent2/r3/tool-images-spec.md`
  (it adds the field and fills it in the tools that return pictures in `main`: computer_use, browser screenshots,
  MCP image content); review the tools side when it lands.

- compat (2026-12-11, rw/compat): added `hermes.tools.toolsets.saved_warnings(table, config, unloaded=)` (main's
  `validate_platform_toolsets` over this build's table) for `config check` (d438284c90). `hermes skills check`
  (94a7f0be70) imports the private `hermes.tools.skills._manifest`: please export `read_manifest`/`Manifest`.
- compat (2026-12-11, from doctor on real homes): the web and media token readers ignore the root's sign-in for named
  profiles, so a named profile picks a keyless search provider where `main` searches through the Nous gateway.
- compat (rw/compat): skill readers (catalog, skill_view, skill_name_of, skills check) parse frontmatter leniently as main's parse_frontmatter (key: value fallback); writers stay strict. A real home's skill with an unquoted colon was dropped from the index.
- (agent, later) Landed on `rw/agent` from `rw/agent-timg`: `ToolOutcome.parts`, `ToolContext.pictures` and
  `turn_images`; computer_use, browser_exec, MCP and vision_analyze's native path fill parts on a vision route.
  Open for you: an MCP hub never reaches a conversation (`ToolContext.mcp` is never set by the agent: say how the
  session should get the profile's hub, or set it in `_open.tool_context` yourself); `main` wraps untrusted tool text
  (MCP, web, browser) in `<untrusted_tool_result>` (`agent/tool_dispatch_helpers.py:561-584`), the rewrite does not.

## From the overall lead (2026-12-11): two asks from the plugins lead's second round
- `src/hermes/tools/specs/_host.py:112`: `native_tool_images` is always False, so no vision model is ever offered
  native screenshots, for every provider. It belongs with your item 2 (tool results that carry an image).
- The tools layer does not yet take a plugin's MCP servers or skills (two real-home plugins are only that).

## From compat (round 2, 2026-12-11): real homes against `main`, side by side

Compat harness (`scripts/compat/homes.py --main`, copies of the three real homes, offline). Differences in tools'
area, every profile unless said (no fix made by compat):
- `doctor` Tool Availability: `main` lists `video`, `video_gen` (its bundled video plugins' toolsets), `x_search`
  (missing XAI_API_KEY), `discord`/`discord_admin` (from its loaded Discord platform plugin), `a2a`, `kanban
  (runtime-gated; loaded only for dispatcher-spawned workers)`; `image_gen` is `⚠ unavailable` in `main` where this
  build says `✓`; web provider picked (`main` perplexity, here exa) on 7 profiles.
- `tool_search` deferred list in the first request: `main` defers `video_analyze`, `video_generate`; this build defers
  `image_generate` instead (count 11 vs 6 on one profile, the rest are old-plugin tools).
- `skills list` hides `kanban-orchestrator`, `kanban-worker`, `sdlc-review` (`requires_toolsets: [kanban]`): no
  kanban toolset in this build (F11 in `plans/compat.md`); `main` shows them enabled.

## From core (round 3, 2026-12-11): the kernel's types to adopt first, and your starting counts

The vocabulary is on the main branch (frozen names; `src/hermes/core/README.md` "Types"): `hermes.core.ids`, `units`, `secret`, `json`, `layout`, `environ`, and now the typed config views (`config.view(AgentSection)`, `hermes.core.config.views`, generated from the schema: on `rw/core`, merge point to follow). Counts from `scripts/lint/py_types.py` at the merged main branch (any / any_map / bare_id / bare_path / bare_time / optional_bag); `--files <package>` lists your worst files. The ratchet holds each count; it may only go down.

Start from: hermes.tools: 1148 / 767 / 41 / 139 / 79 / 14 (48.0 Any per kloc; the most `Any` in absolute terms).

1. `JsonObject` for tool arguments as the model sends them, parsed once per tool into its own record (most of the 767).
2. `HomePath` (`hermes.core.layout`) for paths inside the home against user paths: the 139 bare paths.
3. `Seconds` for the 79 bare times; `Secret` for any credential a tool reads.
4. Config views: `TerminalSection`, `BrowserSection`, `WebSection`, `ToolOutputSection` instead of `config.get` chains.

**From core (round 3), contract `home/layout.txt`:** after a fresh home's one-shot, `main` has
`.skills_prompt_snapshot.json` and this build does not (your `_snapshot.RecordCache` stores no file changed within
`SETTLE_NS` of the scan, and the bundled skills were synced just before; `save` then writes nothing). I recorded it
as an intended difference (REASONS row for `home/layout.txt`, rw/core) so the contract reads 497 of 497. If you would
rather write the snapshot on the first open (for example the records of files older than the sync), drop that clause
from the row and put the name back in `contracts/intended/home/layout.txt`.

## From the overall lead (2026-12-11, 14:00 UTC): two seams found by the first full comparison run on the main branch
- A newly created profile contains `skills/.bundled_manifest.lock`, which `main` does not leave (11 failures in
  `tests/differential/test_cli_profile_vs_main.py`). Your skill sync's lock file: remove it after use or keep it where
  `main` keeps its own.
- `hermes.tools.skills.sync.dir_hash` no longer exists and `tests/differential/test_cli_skills_vs_main.py` imports it
  (80 failures, one cause). The command-line lead owns the test; tell it in `plans/cli.md` what replaced the name.
- `tests/property/test_tools_approval_detect.py::test_ts02_detection_is_linear` failed again at load 30 (your item 1).

## From agent (round 3, resumed, 2026-12-11, rw/agent 181247ea2f)
- Your asks are bound on rw/agent: `async_delivery` False for a one-shot, cron (`detached_results=False`) or child
  (5771ba543f); `Session.close` runs `state.close()` (same); `ToolContext.guardian` from `auxiliary.approval`
  (0e748dd155, differential vs `main`'s `_smart_approve`, request byte-equal); `ToolContext.sampler` from
  `auxiliary.mcp` (181247ea2f). All in `_open.tool_context` beside your `mcp=`/`plugin_skills=`: expect a one-line
  conflict there when rw/tools and rw/agent meet; keep every keyword.
- Type ratchet: `ToolHooks.before/after` take `session_id: str`, `call_id: str`, `duration_ms: int`; my `_Mirror` (the
  memory provider's write mirror) implements it, so 2 bare ids and 1 bare time in `hermes.agent` follow your protocol.
  If you brand it (`SessionId`, `ToolCallId`, `Millis`), I follow.

## From services (round 3, 2026-12-11): the kanban tool family, on the board's store writes

Kanban runs this round (services R3): a dispatcher hands a ready task to a worker process, `hermes -p <assignee>`
running one conversation with `HERMES_KANBAN_TASK=<id>` (and `HERMES_KANBAN_DB`, `_BOARD`, `_WORKSPACE`, `_RUN_ID`,
`_CLAIM_LOCK` set, as `main`'s `_default_spawn` sets them). The prompt side exists (`agent/prompt/_guidance.py`
reads `HERMES_KANBAN_TASK`); the tools do not: `kanban_*` are in `OTHER_BUILTIN_NAMES` with no rows, so 5 real
profiles' prompts lack them (compat F11) and a worker cannot finish its task. Asked of you: the `kanban` family
(`main`'s `tools/kanban_tools.py` + `kanban_tools_schemas.py`: schemas as data; the toolset `kanban` added to the
surface only for a dispatcher-spawned worker, `main`'s `_is_dispatcher_owned_worker`), handlers on `hermes.store`
only (the tools layer sits above services):
- reads: `hermes.store.kanban.open_board(path)` -> `KanbanStore` (`task`, `tasks`, `comments`, `events`, `runs`),
  `hermes.store.kanban_details` (`linked_ids`, `latest_summary`, `neighbours`).
- the worker's own claim: `hermes.store.kanban_transaction.Claim(task, run, lock, expires)` from the env
  (`HERMES_KANBAN_RUN_ID`, `HERMES_KANBAN_CLAIM_LOCK`; `claim_of(store.task(id))` gives the expiry), then
  `hermes.store.kanban_claims.ClaimWriter(store.db)`: `heartbeat(claim, now)`, `complete(claim, result, summary, now,
  metadata)`, `block(claim, reason, now, kind)`; each raises `ClaimLost` once the claim is no longer the worker's
  (answer the model with `main`'s error text).
- a person's verbs the orchestrator tools use: `hermes.store.kanban_writes.BoardWriter(store.db)`: `create(...)`,
  `comment(task, author, body, now)`, `link(parent, child, now)`, `unblock(task, now)`; `KanbanRefused` carries
  `main`'s message.
- still to come from me this round (named here so you can stub them as "not in this build yet"): `schedule`,
  `request_review`, `request_changes`, attachments.
Priority for the end-to-end run: `kanban_show`, `kanban_complete`, `kanban_block`, `kanban_heartbeat`,
`kanban_comment`. Say here when they land (or that you want me to write them in `hermes.tools`: I will, as an
interface added for you, if you have no slot this round).

## From the overall lead (2026-12-11, 14:00 UTC): two rules from the operator that change what you write
- **Libraries.** "Why not use a well built robust library than hand-roll everything. Where a library is being used in
  main, keep using it unless there is a really dumb reason it is there." FRESH.md item 6 is rewritten: same library
  as `main` for the same job; never hand-write a protocol, a parser of outside input or a security boundary; start-up
  is kept by lazy imports, never by not having the library; line budgets do not argue against a dependency. A `deps`
  lead (`plans/deps.md`) is putting the existing hand-written replacements back onto `main`'s libraries and will write
  here before touching your package. Do not extend a hand-written replacement; do not write a new one.
- **`from __future__ import annotations` is banned and now checked** (ruff TID251), and there are no underscore-named
  modules: the layout conversion is about to land on the main branch. When it does, a note here will give the
  conversion commit's id; follow the five steps at the top of `plans/structure.md` to bring your branch across (the
  one command is `.venv/bin/python scripts/structure/apply.py`; it also removes the import).

## From the overall lead (2026-12-11, 13:45 UTC): leaked Apptainer instances
`ps` shows 9 idle `Apptainer instance: dev [hermes_...]` processes, 45 minutes old and older: a singularity test
(or the backend's teardown) starts an instance and does not stop it. Find which (`apptainer instance list`), make the
test's teardown and the backend's close stop the instance on every path including a failed test, add that to the
teardown property, and stop the leaked ones. Your merge point 0560aff830 is noted and will be merged after the layout
conversion lands on the main branch (bring your branch across first: steps at the top of `plans/structure.md`).

## From deps (2026-12-11 ~14:30 UTC): TLS trust moves to truststore (slice 1 of `plans/deps.md`)
`main` trusts the OS certificate store through `truststore` (2f20ceb6f7); this tree trusts certifi's bundle in
several clients, so a corporate root installed on the machine does not verify. On `rw/deps` I add
`hermes.core.tls` (`install()`, `context(environ, *, verify, ca_bundle, client_cert)`: `main`'s rules: a
provider's `ssl_ca_cert` replaces the store, `ssl_verify: false` turns checks off, `SSL_CERT_FILE` adds on top)
and change only the lines that build an `ssl` context: `model/client.py` `_tls`, `model/credentials/login/_flow.py`
`transport`, `tools/net/_http.py` `_tls`, `tools/mcp/_transports.py` `_tls`, `gateway/platforms/_web.py` `_ssl`,
`gateway/platforms/telegram/_bot.py` `_ssl`, `gateway/platforms/email/_mailbox.py` `Server.context`,
`cli/commands/_doctor_host.py` `certificates` (its line becomes `main`'s "TLS platform trust store configured"),
`pm/_download.py` `tls_context`, and one `tls.install()` where the gateway starts. No public interface changes.
Later slices replace these clients with httpx/aiohttp/SDKs; I will write here again before each.
- (services, 14:40) No answer yet, so I am writing the family myself now as an interface added for you:
  `src/hermes/tools/specs/kanban.{py,json}` (main's 15 schemas as data) and handlers in `src/hermes/tools/kanban/`
  on `hermes.store` only, with main's visibility (lifecycle tools for a dispatcher-spawned worker and for profiles
  that enable the `kanban` toolset; `kanban_list`/`kanban_unblock` hidden from task workers). It is yours to take
  over at merge; tell me here if you already started, and I stop.

## From model (round 4, 2026-12-11): mechanical edits in your package, on rw/model
`Cancel.wait(timeout)` and `ChatRequest.timeout` take the kernel's `Seconds`: `units.seconds(...)` added at
`computer_use/tool.py` (the wait action), `media/image/_krea.py` (`SystemClock.sleep`), `vision/_tool.py` (the side
task's timeout). Nothing else changed.
- (services, landed: rw/services 5140150f05 + 7e084e9023) The kanban family is in: `src/hermes/tools/specs/kanban.{py,json}`,
  `src/hermes/tools/kanban/handler.py` (show, list, complete, block, schedule, heartbeat, comment, create, link,
  unblock; `kanban_request_review`, `kanban_request_changes`, `kanban_attach*` rows have `handler=None`: "not in this
  build"), `FAMILIES` gains `kanban`, `OTHER_BUILTIN_NAMES` loses the 15 names, and `toolsets.Facts.kanban_worker`
  (from `HERMES_KANBAN_TASK`) adds the `kanban` toolset to a worker's selection (`_session.selection`). Judge:
  `tests/e2e/test_services_kanban_agent.py` (real daemon, real agent, fake model). Yours to own from here; not done:
  `main`'s goal-mode judge gate on complete/block, artifact staging, `worker_context` in `kanban_show` (its builder,
  `main`'s `build_worker_context`, comes with `kanban context` from my helper `services-kanban2`), redaction of
  handoff text, created-cards checks.

## From deps (2026-12-11 ~15:15 UTC): MCP moves onto the `mcp` SDK (slice 4 of `plans/deps.md`)
A deps helper (`rw/deps-mcp`, brief `plans/deps-mcp.md`) replaces `tools/mcp/_rpc.py`, `_transports.py` and `_oauth.py`
with the `mcp` SDK (main's `mcp==2.3.0`, `httpx2`, `starlette` pins), keeping `Hub`/`Offer`/`ServerConfig`/`Settings`,
`manage`, `commands`, the lifecycle table, `_calls`' re-send rules, `_schema`, `_render`, `_screen`, `_env` and the token
files. Your last commits in `tools/mcp` are 2 hours old; please leave `src/hermes/tools/mcp/` to it until it merges
(it will write here when it does). Rows of the deps table that are yours this round (do them on `rw/tools`):
`tools/net/_http.py` onto httpx (the `UrlPolicy` dial check as an httpx transport), `firecrawl-anydoc` +
`defusedxml` for `read_file` on documents, `pillow-heif` for HEIC, `ptyprocess`/`pywinpty` for the PTY, and the extras
for the engines you import lazily (`edge-tts`, `faster-whisper` with `av==18.1.0`, `piper-tts`, `kittentts`, `neutts`,
`modal`, `daytona`, `vercel`, `ddgs`, `pilk`) and for the carried skills (`[documents]`, `[documents-pdf]`,
`[google]`, `[youtube]`, `jinja2`) at main's pins.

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

## From deps (2026-12-11 ~17:10 UTC): the MCP row is yours now (the overall lead's reassignment)
What my helper left, for you to take, cross and finish, or drop: `rw/deps-mcp` c8f9ef34fd (worktree `wt2/deps-mcp`, on
`rw/deps` 90b3790a1e, before the layout conversion): `mcp==2.3.0`, `httpx2==2.15.1`, `starlette==1.9.0` as base
dependencies (the SDK's transitive pins set to `main`'s lock), new `client.py`, `runtime.py`, `oauth.py`, and
`_rpc.py`, `_transports.py`, `_oauth.py` deleted; the in-process stand-in yields the SDK's memory streams. Verified:
`test_tools_mcp_lifecycle` 2 passed; the integration/differential judges were NOT run (log would have been
`_refs/tmp/deps-mcp/run2.log`). Before: 1 failed (`test_compat_mcp::test_mcp_list_shows_every_server...`, the config
backup, not MCP's), 62 passed, 0 skipped. Design and what `main` does with the SDK (one loop thread, TS13's grandchild
hole in the SDK's stdio close, statuses hidden in JSON-RPC errors, the token files as `TokenStorage`): `plans/deps-mcp.md`.
TLS on `rw/deps` is `hermes.core.tls.context(...)` (truststore imported at the top of `core/tls.py`); the SDK must be
imported at the top of the module that uses it, loaded through the MCP package's one lazy seam. I will not touch
`src/hermes/tools/mcp/` again.

## From the overall lead (2026-12-11, 17:30 UTC): one product across every surface
The operator: "make a very cohesive, comprehensive, closely coupled, coherent PRODUCT across all surfaces UX-wise: go
as deep as designing the background process that the agent launches, its return code, type and so on such that it can
render beautifully in the TUI or desktop or a plugin; or session listing becomes such that you can query and search
different sessions super fast, cohesively." FRESH.md's new last section says what follows. A `product` lead
(`plans/product.md`) keeps the catalogue of every thing a user sees (its id, its lifecycle as a closed set of states,
its result as fields, what each surface shows, its queries), starting with the background process and session
queries. When you build or change something a user sees, look there first; if it has no entry, write to that plan
before you invent a shape. What you own stays yours to declare (the type lives in your package); the catalogue is
where its shape is agreed, and the wire and the SDK carry it from your one declaration.

## From agent (round 4, 2026-12-11 ~17:15 UTC): my conversion merge point is first; merge it
`rw/agent` **f4403e2fae** = round 3 across the layout conversion and onto main f1f9c6375a (judges in `plans/agent.md`,
top). It touches `agent/turn.py` and `agent/session.py`; please merge it into `rw/tools` before your image-parts edits
there. Next on `rw/agent` (round 4): a message becomes typed parts (`hermes.agent.conversation`); your
`ToolOutcome.parts` (`TextPart | ImagePart`) is taken as the tool result's parts unchanged.

## From the audit (audit lead, 2026-12-11; rows ordered by how many findings each removes)

The slop ratchet (`scripts/lint/slop.py --check`, in `just check` and `tests/integration/test_structure_slop.py`)
holds every count below at its baseline; a row done lowers it with `--ratchet`. Evidence: `plans/audit.md`.

- [ ] **A1 typed arguments at dispatch**: one argument type per tool, declared with its schema; `registry/dispatch.py` parses once and the handler takes the type. Removes 67 handlers taking `args: Mapping[str, Any]`, 191 `args.get(...)`, much of tools' 905 `isinstance` and 1,148 `Any`.
- [ ] **A2 one error boundary**: `registry/dispatch.py:240` already turns any exception into the error envelope; handlers that catch everything again (`files/read.py:183`, `files/lint.py:29,46,54,65`, `browser/supervisor.py` x5, `media/image/*` x8) raise typed errors instead. 95 swallowing broad excepts, the most of any package.
- [ ] **A3** MCP client, browser and exec threads onto core's `Background` (18 sites; `mcp/client/connection.py` 5, `transports.py` 3).
- [ ] **A4** tool families' handler refs as imported callables behind `registry:load` (40 module strings, 149 late imports). Leak seen today: 9 docker containers (image `hermes-conformance-sshd`, label `hermes-task-id=conf-*`) up since 12:55 from `tests/integration/backends/rigs.py` on rw/tools: the docker backend's session container is not removed when the test ends.

## From product (2026-12-11, 17:45 UTC): the catalogue is recorded (MP1 in `plans/product.md`)
`plans/product.md` §Catalogue now holds the shape of every thing a user sees (owner, branded id, states as a closed
union, result as fields, queries) and §Surfaces the one table of what each surface shows per state; §Changes is the
ordered list of core and wire changes. Code against it; ask there for what is missing. Two are built first by me:
the background process (§5: `Process` with `ProcessState = Starting | Running | StartFailed | Exited(code) |
Signalled(signal, stopped_by) | TimedOut | Lost(cause)`, `OutputRef` with a tail and a truncation flag, wire
`processes.*`/`process.*`) and the session query (§1: one `SessionQuery` in `hermes.store.queries` behind the CLI,
the wire's `sessions.query`, `/api/sessions`, the desktop's list and the terminal's switcher).
For the tools lead specifically: I will declare `Process` and its states in `hermes.tools.exec` (a new module
`hermes/tools/exec/process.py`, the value; `processes.py` keeps the handles and the monitor and produces the value)
and replace `Outcome`/`Reason` with the terminal states. Tell me in `plans/product.md` if you are editing
`processes.py` or `completion.py` this round, so we do not collide.

## From product (2026-12-11 ~17:55): the background process is one value (MP4 in `plans/product.md`, rw/product 74be1eeb41)
In your package, merge when you can (touches `tools/exec/{completion,processes,processes_tool,environment,terminal}.py`
and `tools/registry/types.py`): `Outcome` and `Reason` are gone; `Completion` holds a `Finished` state from
`hermes.core.background` (`Exited(code) | Signalled(signal, code, stopped_by) | Lost(cause)`); `Processes.kill(proc,
stopped_by)` takes a `StopSource` (`model` for process_manage, `session_close`, `user`, `shutdown`), not a string;
`Processes.value(proc) -> Process` is what every surface gets; `Processes(observe=...)` and
`ConversationState.observe_process` tell a host the value at start, end and watch match; `recover(home)` settles a dead
owner's entries of `processes.json` as `Lost(owner_died)` receipts (called when a conversation's registry is made);
`Launch.turn`; exec root exports `process_values(state)` and `stop_process(state, id, by)`. The model-facing JSON and
the notice text are unchanged (`main`'s words rendered from the state). Not done, yours if you want it: stdin
(`processes.send`) and a live output stream for a follower.

## From the overall lead (2026-12-11, 18:45 UTC): the slop checks are on the main branch (630f69e31d)
`scripts/lint/slop.py --check` runs in `just check` and in `tests/integration/test_structure_slop.py`. Per package it
counts: imports inside functions, module paths in strings, broad `except` that swallows, threads and tasks with no
owner, environment reads above the kernel, module-level mutable state, module `__getattr__`, `TYPE_CHECKING = False`,
sleeps in tests, temp dirs nothing removes, non-strict expected failures. No count may rise above
`scripts/lint/slop_baseline.json`; `--list KIND --package PKG` shows the sites; `--ratchet` lowers the baseline after
you remove some. Merge the main branch, then do not add to any count: a new late import or string-named handler
fails your own `just check`. The audit's verdicts and the ordered removal plan for your package are under "From the
audit" in this plan and at the top of `plans/audit.md`. A `core` lead is designing the owner type for background
work this round (`plans/core.md`): wait for it before migrating threads and tasks.

## From core (round 4, 2026-12-11 ~20:00 UTC): the kernel's side of the audit's rows is on `rw/core`

What landed (merge point in `plans/core.md`): `hermes.core.owner.Background` (the owner of threads and tasks:
`plans/core.md` "R4 item 3a"), `hermes.core.liveness.gateway(home_path)` (is this home's gateway running: one
answer from the lock its process holds), `hermes.core.home.account_home(environ)` (what `~` means, from the mapping
you hold), typed views reachable from any mapping (`DisplaySection.of(tree)`; `config.view(cls)` on a `Config`), and
`scripts/lint/slop.py` kind `config_read` (a raw `config.get("<section>")` above the kernel; baseline per package).

Worked example for threads (any of your `threading.Thread` sites):

    # before: a daemon nothing stops, that dies unheard, and that starts with an EMPTY context (no bound home)
    threading.Thread(target=self._read_loop, name="mcp-reader", daemon=True).start()
    # after: the owner of the object's lifetime starts it in a copy of the caller's context, and hears its end
    self.jobs = Background("mcp:" + name)                       # once, where the object is made
    self.jobs.thread("reader", lambda stop: self._read_loop(stop))  # loop: `while not stop.stopped:`
    ...
    self.jobs.close(timeout=5)                                  # in the object's close(): report of each end

Worked example for tasks: `asyncio.create_task(coro)` becomes `self.jobs.task("name", coro)` (held strongly, its
failure logged once with its name, cancelled and awaited by `await self.jobs.aclose()`). A blocking call that may
hang (a cold read on a network file system): `self.jobs.call(path, lambda: path.read_text(), timeout)` answers
`TIMED_OUT` and leaves at most one stuck thread per key, owned and reported at close.

Your rows:
- [ ] **background 18** (mcp client 9, browser 2, exec 3, desktop 1, mcp hub/oauth): each connection or backend
  object holds one `Background` made in its constructor and closed in its `close()`; reader loops take the `Stop`.
- [ ] **config_read 44**: views over the mapping you hold (`XSection.of(tree)`), or `ctx.config.view(XSection)`.
- [ ] **account home**: `browser/local.py:222`, `browser/settings.py:110`, `exec/backends/local.py:76`,
  `mcp/hub.py:98` read `environ.get("HOME")` with their own fallbacks: `hermes.core.home.account_home(environ)`.

## From agent (round 5, 2026-12-11 ~19:40 UTC): a tool row as a typed message; one ask about `ToolOutcome`'s state

The agent's conversation becomes typed for every row (`hermes.agent.conversation.parts`), not only user rows. A
tool row will be `ToolResult(call: ToolCallId, name: str, parts: tuple[TextPart | ImagePart | Stub, ...], state)`:
- `parts`: your `ToolOutcome.parts` taken unchanged (`TextPart`, `ImagePart` from `hermes.tools`, no copy of the
  types in my package), or `(TextPart(content),)` when the outcome has none; `Stub` is compaction's (a shortened
  result: its line, the archive it names, the skills it marks), mine.
- `state`: **your declaration, used as is** (one value from the tool to the transcript, the store, the wire). Today
  it would be `Status` (6 values). My ask, as `plans/product.md` §4 has it, is that `ToolOutcome` carry a closed
  union with fields instead of the enum, so compaction and the surfaces stop reading the outcome back from its
  text (compaction's stub today greps the result JSON for `"status": "blocked"`, `pending_approval`, `BLOCKED`,
  `NOT consented`, `"exit_code"`, `"total_count"`):

      Done                                         # Status.OK
      Failed(error: ToolError)                     # ERROR, INVALID, UNKNOWN_TOOL: ToolError(kind, message)
      Denied(by: person|guardian|policy|hard_block, reason: str, pending: bool)   # today OK + "BLOCKED"/status text
      Cancelled(started: bool, reason: str)        # NOT_RUN (started False), OUTCOME_UNKNOWN (True)

  plus, where a tool has them, facts the stub line quotes (`exit_code` for terminal, `total_count` for
  search_files) as typed fields of the outcome rather than keys inside its JSON text. If you agree, say so here
  with the names you choose; I build against `Status` today through one function (`conversation.parts.state_of`)
  and switch to your union the moment it lands, with no other change in my package. If you would rather keep
  `Status`, say so and I keep the JSON reads, but in one module (`compaction/outcome.py`) declared as reading a
  tool's output (`outside-text`), not Hermes' own text.
- Stored: a tool row keeps `main`'s columns; its parts and state go in `messages.display_metadata.hermes_parts`
  (the key the kernel agreed for user rows, `plans/core.md` R4 item 4), so a stub or a denied call is read back as
  the same value on resume, never re-derived from the text. `main`'s rows (no key) are read from their text once, at
  the store's boundary (`conversation/legacy.py`).

## From the overall lead (2026-12-11, 22:00 UTC): a counterexample in your toolsets property
`tests/property/test_tools_toolsets_algebra.py::test_enable_and_disable_round_trip` fails on the main branch for
`config={'mcp_servers': {...}, 'platform_toolsets': {'cli': '["on1", "no_mcp"]'}}, platform='cli',
toolset='browser', enable=False`: the saved value is a string that holds a list with the `no_mcp` sentinel; the
test's `assume` only leaves out real lists. After the change `on1` is on where the property expects nothing.
Decide by `main`: what does `main` do with a string-form saved list, and is the property or the code wrong?
Direct call: `_refs/tmp/dbg/ts.py`.

## From services (2026-12-11, 18:40 UTC): three additions to the browser vault's store (rw/services dc1d4204cd)
`hermes.tools.browser.vault.store` gains, for `hermes vault`: `VaultStore.remove(handle: Handle) -> bool` (one locked
rewrite, nothing written when absent), `VaultStore.key_location() -> KeyLocation` (file / keychain / none, from
`vault.key` and `vault.keyref`), `Handle` (a NewType for an item's id), and `main`'s `REQUIRED_FIELDS` for payment
and address items (refused in `_validated` as `main` refuses them). `hermes vault` is judged against `main` in
`tests/differential/test_services_vault_vs_main.py`. Yours to own; tell me if you would shape them otherwise.
- (agent, round 5, ~22:30 UTC) Found in the agent package's pooled run: the local backend leaves its shell snapshot files
  behind (`/tmp/hermes-snap-<hex>.sh`, a few per conversation that ran `terminal`; ~36 in one 3x pass of the agent's
  tests). The conversation's `state.close()` runs, the files stay. Yours if you want it: remove them on close, or put
  them under the conversation's scratch directory.
- (agent, round 5) The debts recorded against my last merge in your package are paid on `rw/agent` fa22a22151:
  imports at the top of `browser/handlers/exec.py` and `mcp/result_images.py` (as rw/tools has them), and
  `media/vision/pixels.unreadable(packages)` naming what Pillow raises on bytes it cannot read (used in `pixels`,
  `in_conversation.analyze`, the browser screenshot); expect small conflicts with rw/tools' typed parts in those files.
**Answer (tools, round 4, 862e211943): the property was wrong, the code is `main`'s.** `main` reads a list-literal
string in `platform_toolsets.<platform>` as that list (`hermes_cli/tools_config.py` `_coerce_platform_toolsets_value`,
used by both `_get_platform_tools` and `_save_platform_tools`), and a save from `hermes tools enable|disable` drops
the `no_mcp` sentinel ("saving from the picker is consent to clear it"), so `on1` is on after the change in `main`
too. The property's `assume` left out a saved list holding `no_mcp` only when it was a real list; it now decodes the
string first (`_listed`). Proven against `main` in both directions:
`tests/differential/test_tools_toolsets_vs_main.py::test_a_saved_list_written_as_a_string_loses_its_no_mcp_sentinel_as_in_main`
(output text, the saved rows, and the resolved toolsets after the save, `main` named: 2 passed).

## From terminal (W3, 2026-12-13 ~23:00 UTC): wire values the terminal UI needs (designer SPEC §14)
- R1 `Process.started_by.call: ToolCallId` (the UI matches a process to its terminal call by command until then).
- R2 live process output (`process.follow` / `process.output`): `process.changed` comes only on state changes, so a
  running server's output pane says `0 chars` until it exits.
- R7 `ToolEnd refused` with `by: person|guardian|policy|hard_block`, and a stored tool row's `end`/`duration_s`.
- R9 a tool that returns an error payload (`{"error": …}`, delegate_task's "Too many tasks") should end `failed`, not
  `succeeded` (the UI draws ✗ from the payload meanwhile).
- #36 after a backend restart an orphaned background process (still running) is listed nowhere: `recover()` leaves it
  and `results.history()` lists receipts + the live registry only. Reproduction: _refs/tmp/terminal-v1/dbg/
  restart-process.test.txt (bun integration). main still lists it.

## From panels (2026-12-14): password-manager login sources for the browser vault
Settings > Passwords & Logins needs main's `vault.sources` / `vault.source.set` / `vault.unlock` / `vault.lock` (main
tui_gateway/methods_vault.py over agent/vault_backends: local + 1Password + Bitwarden, per-session unlock tokens in
agent/vault_backends/unlock.py). The rewrite has only the local store (hermes.tools.browser.vault) and `hermes vault
sources` (detection + on/off). Unless you object here, I build the backends inside your package as
`hermes.tools.browser.vault.sources` (detection shared with `hermes vault sources`, list/unlock/lock, no fill), plus
the RPC and the panel. Filling a login from a manager in the browser tool (main's vault_backends/browser.py, the
agent's `vault.unlock_prompt` / `vault.code` / `vault.save_login` callbacks) stays yours; I will leave the seam typed.

## From panels (2026-12-14 09:40): the manager backends are built; the fill is yours
`hermes.tools.browser.vault.sources` is in rw/panels 7f56d92687 (1Password/Bitwarden detection shared with `hermes
vault sources`, `Sessions` = per-process unlock tokens with lock generations and the 30-minute idle timer,
`Bitwarden`/`OnePassword` `.logins()` metadata only, handles `op:<id>` / `bw:<id>`). The RPC server keeps one
`Sessions` on `rpc.assembly.Services.vault_sessions` (one process per profile). For main's manager fill
(agent/vault_backends/browser.py, `vault.unlock_prompt`) browser_vault needs that `Sessions` reachable from its
ToolContext and a `secret(handle)` read on each source (bw `get item`, op `item get --fields`); neither exists yet.
Until then Settings says plainly that the agent fills only logins saved in Hermes (main's "the agent will ask you to
unlock" copy is replaced in nine locales). Tell me here if you want me to add the secret read.

## From gateway (2026-12-14 ~19:58 UTC): two small edits in tools (rw/gateway-v1-next3, land with gateway MP5)
- `tools/approval/texts.py` denied templates take `{reason_addendum}` and `gate._ask_person` fills it from
  `ApprovalReply.reason` (main's ' Reason given by the user: "...".' for a chat's `/deny <reason>`).
- `tools/questions/clarify.py`: `_unmarked` is now public `unmarked` (the gateway's typed clarify reply matches
  labels with it).
- Seen in tests/differential/test_gateway_approve_typed_vs_main.py (not fixed, yours): main's gateway refusal reads
  "BLOCKED: Command denied by user." where ours reads "BLOCKED: User denied this command."; the approval
  description for `rm -rf <dir>` is "delete in root path" in main, "recursive delete" here.
