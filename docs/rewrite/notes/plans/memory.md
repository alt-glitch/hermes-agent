# Plan: memory (W6 split: the external memory providers that left main's core)

Worker `memory`. Worktree `/home/dev/workspaces/_refs/wt2/memory`, branch `rw/memory`, wrapper
`/home/dev/workspaces/_refs/wt2/memory.sh`. Base: plugins-v1 merge point 69c050dad8, then integration bf52a6ce76
merged (fast-forward), then 7428443ff2 (the ByteRover port, the worked example) merged.
Scratch `/home/dev/workspaces/_refs/tmp/memory/`. Brief: `briefs/WORKER-v1.md` + kickoff.
A fresh agent resumes from this file plus `git log rw/memory`.

## Merge points (newest first)

(none yet)

## Task (kickoff, 2026-12-13)
For honcho, mem0, hindsight, supermemory, openviking, retaindb, holographic (ByteRover is done by plugins-v1):
recover what main's catalog plugin does (source at its catalog pin in `tmp/plugins-v1/upstream/`; host contract:
prefetch, prompt block, tool, hooks, compaction, unavailable notice) and its fix history; port it onto API 1 so it
stands in for the plugin folder main put in the profile; prove it against main with a stand-in service (no real
network or keys), including the upgrade case (a profile main configured keeps working with no user action) and the
service-down case. Merge point after every one or two providers. holographic needing an API 1 extension: request
under "From memory" in plans/plugins-v1.md and continue.

## Counts (scratch copies of the 14 fixture profiles; counts only)
- 1 of 14 profiles selects an external provider: honcho (main's catalog plugin folder present, previous API,
  version 1.0.0 not the 1.3.0 pin; `plugins.enabled` names it; its key is HONCHO_API_KEY in the profile `.env`;
  no `memory.honcho` block, no honcho.json in the profile). 0 select mem0, hindsight, supermemory, openviking,
  retaindb, holographic, byterover. No provider data folders in any profile.
- The kickoff's "9 of 14" does not hold for memory providers (the audit ties that figure to the
  claude-subscription port, tools_plugins.md:139). Order: honcho first (1 profile), then the ties at 0
  smallest-first for early merge points: retaindb, supermemory, mem0, hindsight, openviking, holographic.

## Design
- A port lives in `plugins/<id>/` (plugin.toml `[[backend]] family = "memory"`), shipped in the wheel's
  share/hermes-agent/plugins/<id>, and stands in for the user's previous-API `<profile>/plugins/<id>` (discover.py
  `_port`): same id, same provider name, same settings and data paths, tool schemas byte-identical to the pin.
- Upgrade paths main handles (hermes_cli/memory_provider_migration.py):
  1. main already moved the home: `<profile>/plugins/<id>` (previous API) + `plugins.enabled` -> the port loads.
     Its Python packages (honcho-ai, mem0ai, supermemory) are not in the rewrite's environment: at agent start,
     under main's consent rule (provider in `_LEFT_CORE`, `security.allow_lazy_installs`), the port's side
     environment is prepared unattended, with main's backoff stamp `cache/left-core-<name>.failed` and its
     user-visible lines.
  2. main never moved it (`memory.provider: X`, no folder): main's agent-init `recover_at_startup` installs the
     catalog plugin and enables it. Ours installs the shipped port the same way (ops: a catalog name with a port
     installs the port offline), same gates and lines.
- Stand-in services: local HTTP servers playing each service's REST API, the real SDK (what main uses) talking to
  them; main's side gets the SDK through a scratch PYTHONPATH overlay (never written into main's venv).

## Checklist
- [ ] honcho (1 profile) -- runtime contract first; CLI (`hermes honcho ...`, 1.7k lines), setup wizard, OAuth
      listed as separate items
- [ ] startup migration (deps prepared / port installed unattended, main's gates and notices)
- [ ] retaindb
- [ ] supermemory
- [ ] mem0
- [ ] hindsight
- [ ] openviking
- [ ] holographic (25k lines; extension request if needed)
- [ ] proof per provider: differential vs main (upgrade case, service down), fix replays x5, branch coverage, 3
      shuffled runs

## Intent notes (behaviours and edge cases from main's history and the pins' tests)

## Progress log (newest first)
- 2026-12-13: worktree made; counts taken; byterover merged in as the worked example.

## From panels (2026-12-14): desktop memory row and the left-out copy
SPEC section 6 decision 10 leaves external memory providers out of v1.0 (the lead's kickoff to me repeats it). The
desktop's Settings > Memory will say "<name> is not available in this version of Hermes; built-in memory is used"
for a configured provider that has no port in this build, driven by a backend status read (memory.status: active
provider + each installed provider's state), so any port you land shows as available with no desktop change. Also:
agent/memory.py UNAVAILABLE tells the user to "check the provider's credentials/config", which is wrong for a
provider that is left out of this version (no credentials fix it); whoever owns that copy should give the left-out
case its own plain line.
