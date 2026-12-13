# Resume checkpoint after the power cut (2026-12-13, written 14:25 UTC by the overall lead)

The host lost power at about 13:52 UTC. Every agent, background job and test run died. The filesystem and git were checked clean afterwards. Everything is committed and pushed to origin (github.com/alt-glitch/hermes-agent, public fork).

## Integration branch
- `rewrite/first-principles` = **ee6dcbafa3** on origin (pushed with _refs/push-sync.sh, scans clean). Contains the scrub merge (no machine names). NOTE for integration: its staging branch rw/w0 must merge this head before its next fast-forward.
- Not yet landed but recorded merge points: telemetry 044f33e706 (merged in rw/w0 as ad33437b2b, waiting for the main-checkout fast-forward), plugins 69c050dad8, slash 2dc6e727f6, desktop MP1 candidate 39c93e22a5 (E2E pending), gateway MP2 pending (MP1 9635a5d443 must NOT land without d3dfd4369c).

## Branches pushed (51), from _refs/push-branches.tsv

| branch | sha | commits not in integration | state |
|---|---|---:|---|
| `draft/codex-wip-1213` | 64adff0347 | 1 | committed work |
| `rw/agent` | ca4568dd80 | 6 | committed work |
| `rw/cli` | 197e80bf60 | 17 | committed work |
| `rw/cli-sess` | 81046e34b4 | 18 | **wip(power-checkpoint)** on top |
| `rw/cli-v1` | 490a5ad6a9 | 2 | **wip(power-checkpoint)** on top |
| `rw/compat-d` | 4ffb478bc5 | 1 | committed work |
| `rw/core-store` | 2acf1fef8f | 1 | **wip(power-checkpoint)** on top |
| `rw/deps-mcp` | c8f9ef34fd | 1 | committed work |
| `rw/desktop` | 66f0e3dfea | 35 | committed work |
| `rw/desktop-main-e2e` | c59bfac228 | 32 | committed work |
| `rw/desktop-panes` | 0dafbc3d80 | 9 | committed work |
| `rw/desktop-ui-settings4` | 736a632ce3 | 9 | committed work |
| `rw/desktop-v1` | 38f2232e16 | 86 | committed work |
| `rw/desktop-v1-feat` | 955f670089 | 17 | committed work |
| `rw/desktop-v1-local` | f2a7457fda | 7 | committed work |
| `rw/desktop-v1-star` | 8bebf73f62 | 5 | committed work |
| `rw/desktop-v1-telem` | 86eb71a6c6 | 6 | committed work |
| `rw/desktop-v1-telem2` | aabbcb8a48 | 18 | **wip(power-checkpoint)** on top |
| `rw/gateway-parity` | dec1b64822 | 1 | **wip(power-checkpoint)** on top |
| `rw/gateway-v1` | bd827118a0 | 6 | committed work |
| `rw/gateway-v1-caps` | 27b2d0d707 | 2 | committed work |
| `rw/gateway-v1-routes` | fc92dcd863 | 7 | **wip(power-checkpoint)** on top |
| `rw/gateway-v1-tg` | 0e16711436 | 3 | committed work |
| `rw/imports` | 49f939e437 | 1 | **wip(power-checkpoint)** on top |
| `rw/mcp-sdk` | af49dc6d3e | 1 | committed work |
| `rw/memory` | 4aeb86c227 | 2 | committed work |
| `rw/model-httpx` | d9b4215d77 | 4 | committed work |
| `rw/plugins-v1` | d7ac761ff4 | 4 | committed work |
| `rw/plugins-v1-lsp` | 41818bbe0a | 1 | **wip(power-checkpoint)** on top |
| `rw/port-elevenlabs-sound-effects` | a1b815ab57 | 3 | **wip(power-checkpoint)** on top |
| `rw/product` | 804b690eb3 | 1 | committed work |
| `rw/services` | bc42134f90 | 48 | committed work |
| `rw/services-fallback` | b9ccc8fbf3 | 41 | committed work |
| `rw/services-kanban2` | 277146c579 | 21 | committed work |
| `rw/shipping` | 5140f9c74e | 6 | **wip(power-checkpoint)** on top |
| `rw/slash` | ee1bd08c15 | 4 | **wip(power-checkpoint)** on top |
| `rw/slash-proof` | 8aeb8e1761 | 1 | committed work |
| `rw/structure` | b74d492205 | 4 | committed work |
| `rw/terminal` | 07c1690105 | 1 | **wip(power-checkpoint)** on top |
| `rw/terminal-old` | 61dd769f58 | 1 | **wip(power-checkpoint)** on top |
| `rw/terminal-v1` | 11510a495a | 24 | committed work |
| `rw/tools` | cc0845f4fd | 96 | **wip(power-checkpoint)** on top |
| `rw/tools-backends` | 658dfe46a1 | 22 | committed work |
| `rw/tools-browser` | 8023344a2d | 8 | committed work |
| `rw/tools-handlers` | 93c43ad307 | 84 | committed work |
| `rw/tools-mcpsdk` | df13272e34 | 81 | committed work |
| `rw/tools-media` | 997f99c138 | 96 | **wip(power-checkpoint)** on top |
| `rw/tools-speech` | c63564313c | 54 | committed work |
| `rw/tui-views` | 0be34cb739 | 1 | committed work |
| `rw/users` | 23cf349abd | 14 | committed work |
| `rw/w0-e2e` | cc6524987e | 2 | committed work |

"wip(power-checkpoint)" = the worktree's uncommitted changes saved as found, untested. "committed work" = the worker's own commits; verified only where a merge point is recorded in its plan.

## Resume order, once power is stable
1. Integration (W0) first, alone for its first hour: merge `rewrite/first-principles` into rw/w0, fast-forward the telemetry landing, then land in one batch: plugins 69c050dad8, slash 2dc6e727f6, desktop MP1 (after its E2E), gateway MP2 (with d3dfd4369c). One full suite on the result. Push with _refs/push-sync.sh after each fast-forward.
2. Then the workers, each from its plan in _refs/notes/plans/ (the plan is its memory; verify its wip(power-checkpoint) commit first): desktop-v1, slash, terminal-v1 + the designer (plans/terminal-v1.md, _refs/tmp/terminal-design), gateway-v1 (its routes work is on rw/gateway-v1-routes in wt2/gateway-v1-hooks), plugins-v1, users, cli-v1, shipping.
3. Then the plugin-ports workflow: relaunch with Workflow resumeFromRunId wf_b45ccced-29c and args [elevenlabs-sound-effects, elevenlabs-music, google-meet, camofox, bubblewrap, advanced-delegation, google] (elevenlabs-sound-effects has a started worktree; the script continues it).
4. Older branches with power-checkpoint commits from earlier rounds (cli-sess, core-store, gateway-parity, imports, terminal, terminal-old, tools, tools-media): integration checks each against HEAD and records it in BRANCHES.md as landed or superseded.
5. Before restarting, re-check the 5-hour usage window and the disk (df -h /): the last run had ~14 agents.

## Not running
- The state page on the tailnet (http.server on 127.0.0.1:8765 behind tailscale serve on Windows port 8445) died with the power. To restore: setsid python3 -m http.server 8765 --bind 127.0.0.1 --directory /home/dev/workspaces/_refs/tmp/state-site; the Windows serve config may persist.
