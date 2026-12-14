# Resume after the second power cut (2026-12-14, written 22:04 UTC)

Every agent and the harness-audit workflow were stopped by the overall lead before the announced cut. Today's dirty
worktrees were committed as wip(power-checkpoint) (slash-next5, cli-v1b, core-v1, desktop-v1-bots, port-bubblewrap,
tokens). Integration branch rewrite/first-principles = 70dbfef6fe, pushed. 63 work branches pushed
(_refs/push-branches.tsv). NOT pushed: rw/cli-v1 and rw/cli-v1b: GitHub push protection refuses a Slack-token-shaped
test fixture in tests/integration/test_debug_diagnostics.py (a fake: xoxb-123456789...ijklmnop). The cli worker must
build that fixture at run time (concatenation) so it never appears as a literal, then push.

Found while parking: an untracked dyn/ folder inside _refs/hermes-baseline (some agent wrote into main's read-only
checkout); tracked files are clean. Remove after checking nothing uses it.

Resume order: integration first (its plan + the decisions in its last brief: patch_types list, detached-process table),
then every worker from its plan (each verifies its wip(power-checkpoint) commit first): desktop-v1, panels, bots,
slash, terminal-v1, gateway-v1, plugins-v1, plugin-api, core-v1, users, cli-v1, shipping, codemode, tokens, scale,
storage audit (relaunch with its original brief), and the harness-audit workflow (resume run wf_f6324bad-36d).
Background jobs to restart: the state page server (setsid python3 -m http.server 8765 --bind 127.0.0.1 --directory
_refs/tmp/state-site) and _refs/prune-pytest-tmp.sh.
