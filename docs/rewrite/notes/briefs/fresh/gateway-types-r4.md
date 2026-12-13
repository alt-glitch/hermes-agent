Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

Goal: Hermes is being written again from first principles with only the end-user experience kept (`main` is the
original, frozen at `/home/dev/workspaces/_refs/hermes-baseline`). You are a helper of the `gateway` lead
(`/home/dev/workspaces/_refs/notes/plans/gateway.md`) for one slice: types at the gateway's boundaries, item 5 of the
lead's brief (`/home/dev/workspaces/_refs/notes/briefs/fresh/gateway-r4.md`). Follow
`/home/dev/workspaces/_refs/notes/briefs/FRESH.md` (it points at COMMON.md), its "Types" section above all, and the
last section of `/home/dev/workspaces/_refs/notes/briefs/RESTART.md` (commit small and often: every working unit, at
least every 20 minutes; the process can stop at any moment and uncommitted work is lost).

Worktree `/home/dev/workspaces/_refs/wt2/gateway-types` (create it: `git worktree add -b rw/gateway-types
/home/dev/workspaces/_refs/wt2/gateway-types <the lead's head named in the kickoff>`, then the environment as in
`/home/dev/workspaces/_refs/mkwt.sh`, wrapper `/home/dev/workspaces/_refs/wt2/gateway-types.sh` copied from
`/home/dev/workspaces/_refs/wt2/gateway.sh` with the paths changed). Scratch `/home/dev/workspaces/_refs/tmp/gateway-types/`.
Your plan: `/home/dev/workspaces/_refs/notes/plans/gateway-types.md` (restate, then references, before code).

The slice, in this order, each committed on its own:
1. Platform credentials as the kernel's `hermes.core.secret.Secret`: `PlatformSettings.token` and `.api_key`
   (`src/hermes/gateway/config.py`) and what `PlatformSettings.env()` hands out for a variable that is a credential;
   every adapter under `src/hermes/gateway/platforms/` calls `.reveal()` only where the value goes on the wire or into
   the token lock's hash. Judge: a property or test that a settings object, a `Fatal` message and the gateway's log
   never contain a token's text (configure a token, make the platform fail, grep the log and `gateway_state.json`),
   shown failing on a broken variant that logs the raw value.
2. Branded ids with the kernel's pattern (`hermes.core.ids`: a `NewType` per id, one checking constructor each, no
   direct `ChatId(x)` outside the parse functions; `scripts/lint/py_types.py` counts the bypasses): chat ids, thread
   ids, user ids, platform message ids. They are fields of the plugin SDK's contract types
   (`sdk/python/src/hermes_plugin/platform.py`: `ChatRef`, `Sender`, `Inbound`, `ReplyTarget`, ...), so the brand
   types live in the SDK beside them and `hermes.gateway.types` re-exports them; the change is type-level only (a
   `NewType` is its base type at run time), so a plugin adapter built against the SDK keeps running. Write in
   `/home/dev/workspaces/_refs/notes/plans/plugins.md` under "From gateway" what changed for plugin authors (one
   paragraph). Each adapter brands what it parses from its platform's payload, once; the gateway's runtime, router,
   ledger and egress carry the brands. `ty check src sdk` and `ruff check` clean; the gateway and platform suites
   green.
3. `dict[str, Any]` at the config boundary: platform settings and the gateway's own settings parsed once at
   assembly into typed values (`GatewaySettings`, `PlatformSettings`), so the runtime stops reading `tree.get(...)`.
   Report the counts before and after (`rg -c 'dict\[str, Any\]' src/hermes/gateway`, the same for `Mapping[str, Any]`
   and bare `Any`); payload parsing inside an adapter is in scope only where it is one line to fix.
Out of scope: module moves (a structure codemod does them), behavior changes. The suites: run only through shards,
output to a file you read (`python3 /home/dev/workspaces/_refs/tmp/gateway/r4/shards.py --wrapper <your wrapper>
--jobs 4 --homes /home/dev/workspaces/_refs/tmp/gateway-types/shards <files>` with `SHARDS_ROOT=<your worktree>`; it
takes file paths: `ls tests/*/test_gateway_* tests/*/test_platform_* tests/*/test_cron_gateway.py`). Do not start
other agents. Report: commits, the judges with file paths, the counts before and after, the SDK note's location,
and what is not done.
