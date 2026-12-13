# Plan: gateway-v1-caps (helper of `gateway`, W5)

Worktree `/home/dev/workspaces/_refs/wt2/gateway-v1-caps`, branch `rw/gateway-v1-caps` (from rw/gateway-v1 dbb357fa7b).
Wrapper `/home/dev/workspaces/_refs/wt2/gateway-v1-caps.sh`. Scratch `/home/dev/workspaces/_refs/tmp/gateway-v1-caps/`.
Main env: `source /home/dev/workspaces/_refs/tmp/gateway/r5/env.sh`. Row count:
`.venv/bin/python /home/dev/workspaces/_refs/tmp/gateway-v1-caps/count.py .` (proven / 218 and the missing list).

## Merge points
(none yet)

## Goal
Every row of main's contracts/parity/main/platforms.tsv I own is proven by `test_capability[<row>]` (or the
platform-row differential file). Start: 148/218.

## Checklist (rows)
- [ ] discord: buttons, delete, edit, inbound:audio/document/image/video/voice, outbound:document/image/video/voice,
      reactions, typing, outbound:animation (draft from wt2/gateway-parity copied in; not voice, not threads)
- [ ] matrix: buttons, edit, inbound:audio/document/image/video/voice, outbound:document/image/video/voice,
      reactions, typing (draft copied; not threads)
- [ ] teams: buttons, inbound:audio/document/image/video, outbound:document/image/video/voice, typing
      (delegated to helper agent; its notes: plans/gateway-v1-caps-teams.md; it writes teams.py, teams_standin.py,
      platforms/teams/*, test_platform_teams.py only)
- [ ] slack: buttons, drafts
- [ ] whatsapp_cloud: buttons (button cap in AdapterCaps, delivery respects; main 984e6cb5b8)
- [ ] relay: platform row, buttons, delete, drafts, edit, outbound:document/image/video/voice, reactions, typing
- [ ] bluebubbles, google_chat: outbound:animation (main send_animation, GIF delivery)
- [ ] platform rows sms, ntfy, api_server: tests/differential/test_platform_<name>[_aspect]_vs_main.py each
- [ ] proof: capability file + all test_platform_*_vs_main.py + touched platforms' integration/property tests,
      3x shuffled via scripts/test/shards.py; checks.sh vs wt2/gateway-v1 nothing rising

## Edge cases from main's history (per row, filled as read)

## Status log
- start: draft diff applied (tests/differential/capabilities/discord.py, matrix.py, discord_standin.py,
  matrix_standin.py); ledger count with draft 173/218 (not yet run).
