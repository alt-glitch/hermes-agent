# desktop-v1-local: Local models (W4 helper)

Worktree: /home/dev/workspaces/_refs/wt2/desktop-v1-local, branch rw/desktop-v1-local (from rewrite/first-principles 400e4c27d2).

## Behaviours and edge cases from main's history (each needs a test)

| # | main commit | behaviour | test |
|---|---|---|---|
| E1 | e562947dca | discovery/status tolerate dangling symlinks, unreadable files and split GGUFs with missing parts (row skipped, no 500) | tests/integration/test_model_local_runtime.py::test_the_library_lists_only_whole_models... (replay red) |
| E2 | 48d89901c7, e2da92f0ae | a split model is priced and sized as the sum of all parts; it is staged only when every part is present | tests/integration/test_model_local_runtime.py::test_the_library_lists_only_whole_models... |
| E3 | 3582c17cbc | models left in `<root>/profiles/<p>/models` (and assets/) move into the machine dir `<root>/models`; same name already present is left | tests/integration/test_model_local_runtime.py::test_the_library_lists_only_whole_models... |
| E4 | 2e62565b51 | quickstart re-picks the model after installing the engine, before downloading; job target/model_id follow | tests/integration/test_model_local_runtime.py::test_quickstart_installs_prices_again... (replay red) |
| E5 | f560c14e73, 5764ae3168 | no automatic recommendation unless an eligible entry runs GPU-resident at >= 20 tok/s predicted; spilled never recommended | tests/integration/test_model_local_runtime.py::test_no_recommendation_refuses_quickstart...; tests/differential/test_model_local_vs_main.py::test_every_budget... (replay red) |
| E6 | 9835ebe15c, e8787cd7b5 | an optional draft that fails to download does not fail the model download | tests/integration/test_model_local_runtime.py::test_a_download_shows_progress... (replay red) |
| E7 | caa9a75527 | speed/ETA from an 8 s trailing window; none when paused/settled or unmeasurable | tests/integration/test_model_local_runtime.py::test_the_rate_is_a_slope...; paused job has no rate in test_a_download... |
| E8 | 687ca6ed88 | Linux RAM uses MemAvailable (0 is a value, not absent), MemFree only when MemAvailable missing | tests/differential/test_model_local_vs_main.py::test_meminfo_readings_match_main (replay red) |
| E9 | 58b420464b, 47703c53e5 | catalog refresh due at first use; a document with another schema_version is ignored, packaged catalog kept | tests/integration/test_model_local_runtime.py::test_a_catalog_of_another_schema_is_ignored |
| E10 | d2166e3880, 5e73cee58c, 5011ffb78c | api key never in argv when --api-key-file works; file used only when its bytes are the key; reused key file chmod 600 | tests/integration/test_model_local_runtime.py::test_install_activate_serve_eject_and_stop_like_main (replay red) |
| E11 | 63c16221fa | llama-server child env has no *_API_KEY/_TOKEN/_SECRET/PASSWORD/_CREDENTIALS | tests/integration/test_model_local_runtime.py::test_install_activate_serve_eject_and_stop_like_main (replay red) |
| E12 | b039e679ea | router spawned with --no-ui (plus --models-autoload, --metrics, --slots, --jinja) | tests/integration/test_model_local_runtime.py::test_install_activate_serve_eject_and_stop_like_main |
| E13 | 3c56591788, 745e3264ff | partial downloads stage outside the listed models dir; incomplete download never becomes a model | tests/integration/test_model_local_runtime.py::test_a_download_shows_progress... |
| E14 | 4352a7d053, 56b7a0fb37 | boot serialized across processes (lock); a second process adopts the running server | tests/integration/test_model_local_runtime.py::test_install_activate... (second LocalModels adopts); boot lock in service.ensure_server |
| E15 | 22b75e0b85, 65ff3ad353 | server.json identity by boot-relative start time; reused pid never adopted | tests/integration/test_model_local_runtime.py::test_an_orphaned_server_is_replaced_and_a_reused_pid_is_never_adopted |
| E16 | d729da70da | the process that boots the server stops it on exit; a live foreign owner's server is never stopped | tests/integration/test_model_local_runtime.py::test_an_orphaned_server...; test_install_activate... (live owner refuses stop) |
| E17 | 5df294493d | sideload falls back link -> symlink -> copy (os.link may be missing) | tests/integration/test_model_local_runtime.py::test_the_library_lists_only_whole_models... (os.link removed) |
| E18 | 6a3dcc39ab | activate/quickstart write the default model into the profile that asked | tests/integration/test_rpc_local_models.py::test_the_default_model_is_written_to_the_asking_profile_in_mains_keys; tests/integration/test_rpc_local_models.py::test_a_profile_browses... (server on/off into the profile) |
| E19 | ed4d3c9245 | same-tag update shows the same-build copy | apps/desktop/src/settings/local-models/runtime-section.tsx updateDescription (no test: update_available is never true yet, see gaps) |
| E20 | router | pause only during download phases; resume restarts the same job from durable bytes; a paused job keeps its counters | tests/integration/test_model_local_runtime.py::test_a_download_shows_progress...; e2e local-models |
| E21 | router | one quickstart at a time (409 "Setup is already running") | tests/integration/test_model_local_runtime.py::test_quickstart_installs_prices_again... |
| E22 | router | delete removes every split part and catalog assets; 404 when nothing on disk | tests/integration/test_model_local_runtime.py::test_the_library_lists_only_whole_models...; e2e delete |

## Plan
- [x] backend package hermes.model.local (fit, catalog, hardware, library, transfer, engine, server, jobs, hub, service) 57eb4eafdb
- [x] rpc types + handler + 18 local_models.* methods; packages/wire regenerated 57eb4eafdb
- [x] python tests (integration with local HTTP server, pm-installed fake engine), differential vs main 196a132a7b
- [x] desktop page src/settings/local-models/*, registry row (catalog.ts), Providers sub-view (providers.tsx) d44130052d
- [x] renderer e2e apps/desktop/src/tests/e2e/local-models.e2e.test.ts d44130052d
- [x] checks: ty/ruff/boundaries/slop/py_types same as base; just typecheck/fmt-check pass; just lint only base's apps/tui/scripts errors

## Shared files touched (minimal)
- src/pm/api.py: ensure_tool(progress=...), pinned(); src/pm/__init__.py: "api" in the submodule list
- src/hermes/model/__init__.py: "local" in the submodule list
- src/hermes/model/routing.py: _managed_local (llamacpp with no URL -> the managed server)
- src/hermes/rpc/assembly.py: Services.local_models (+lock), closed in App.close
- src/hermes/rpc/handlers/__init__.py: local_models.register
- src/hermes/rpc/methods.py: 18 rows appended; packages/wire/src/contract.ts regenerated
- apps/desktop/src/settings/catalog.ts (one sub row), apps/desktop/src/settings/pages/providers.tsx (one branch + import)

## Gaps (not done)
- Chat routing: `provider: llamacpp` with no base_url now resolves to the managed server (routing._managed_local,
  server.json through Runtime.live()). Not done: main's second and third rungs (detect an external llama-server on
  8080/detect_ports; wait for and kick a booting managed server when local_runtime.enabled).
- No presets.ini (per-model window, q8 KV, spill -ot, MTP flags), no growth, no idle unload sweeper, no residency cap:
  the router runs with --models-dir and stock fit.
- update_available is always false (pm exposes only the current pin; an outdated engine reads as not installed).
- AMD/Intel discrete GPUs behind Vulkan/HIP are budgeted as unified memory (no `--list-devices` probe);
  Windows commit room and iGPU allocation are not read.
- Pre-PM engine adoption (runtimes/llamacpp/b*/<backend>/manifest.json) not done.
- Other surfaces: model picker Local row, status bar GPU readout, chat loading bar, `hermes model` local flow.

## Log
- 2026-12-13: backend, rpc, tests (16 python, 4 vs main + 1 main-reads-ours), desktop page and e2e committed.
  Replays: f560c14e73, 687ca6ed88, 9835ebe15c, d2166e3880, 2e62565b51, 63c16221fa, e562947dca each turn a test red.
- 2026-12-13: routing (562ef056e7) and autostart at backend start (f2a7457fda). Three shuffled runs (seeds 11, 22, 33;
  modules and tests within modules shuffled) of the 18 local-model tests: 18/18 each, no leaked processes.
  Branch coverage (coverage.py from a scratch target, tests above): hermes.model.local 78% total
  (fit 94, transfer 92, catalog 91, library 84, jobs 82, server 80, service 80, engine 80, hub 72, hardware 58 = other
  platforms' branches); rpc handler 50% in-process (the wire test runs it in a subprocess).
  checks.sh at f2a7457fda: ty 14 (base 18), ruff clean, boundaries clean, slop and type counters equal to base;
  just typecheck/fmt-check 0; just lint 1 only for base's apps/tui/scripts/package.mjs (14 errors, untouched).
