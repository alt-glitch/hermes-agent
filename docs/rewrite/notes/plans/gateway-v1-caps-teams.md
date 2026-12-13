# gateway-v1-caps-teams (helper of gateway-caps)

Task: prove teams rows buttons, inbound:audio/document/image/video, outbound:document/image/video/voice, typing
in tests/differential/test_platform_capabilities_vs_main.py (-k teams).
Worktree /home/dev/workspaces/_refs/wt2/gateway-v1-caps (shared). I write only: tests/differential/capabilities/teams.py,
tests/integration/teams_standin.py, src/hermes/gateway/platforms/teams/*, tests/integration/test_platform_teams.py.
Scratch /home/dev/workspaces/_refs/tmp/gateway-v1-caps/teams/. Main env: source /home/dev/workspaces/_refs/tmp/gateway/r5/env.sh

## Plan
- stand-in: CONNECT also for smba.trafficmanager.net (the connector's real host), cert SAN for both hosts,
  SSL_CERT_FILE in proxy_env; connector paths accept the /teams prefix. Both sides reach the connector by name.
- main: real connect (aiohttp bind on a free port), sends via App.send; inbound via _on_message(ctx) (SDK-parsed).
- ours: real connect + listen; inbound delivered signed to our webhook.

## Edge cases from main's history
(filled as read)

## Status
- [ ] rig written
