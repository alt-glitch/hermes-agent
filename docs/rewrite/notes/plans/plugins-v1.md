# Plan: plugins-v1 (W6: tools, plugins and the plugin SDK at parity)

Worker `plugins`. Worktree `/home/dev/workspaces/_refs/wt2/plugins-v1`, branch `rw/plugins-v1`, wrapper
`/home/dev/workspaces/_refs/wt2/plugins-v1.sh`. Brief: `briefs/WORKER-v1.md` + the kickoff (W6). Scratch
`/home/dev/workspaces/_refs/tmp/plugins-v1/`. Not mine: `src/hermes/tools/mcp` (integration worker, MCP SDK).
Older plans (design still in force): `plans/plugins.md` (API 1 design, R2 decisions), `plans/tools.md`.
A fresh agent resumes from this file plus `git log rw/plugins-v1`.

## RESUME HERE (session 2026-12-19 13:30- UTC; read this block first)
- 18:00 36fddb4f0f computer_use device="user" WIRED AND OFFERED (as main when the device declares computer_use and
  this host offers computer_use): handler OnDevice slot + DeviceShell; Cua takes a Driver; dispatch routes
  computer_use with device through route_call (no host Bot Desktop lease); consent "Use your screen: <action>";
  check_arguments reads the served device property. E2E real cua-driver on Xvfb (one authorize, standard mode,
  user's xmessage window captured and its PNG fetched back); mutations e1-e4 red; related suites pass; checks.sh
  ALL CLEAN (runs/checks-cu.txt). shuffle11 (8 files, mp tree 36fddb4f0f) RUNNING: runs/shuffle11/summary.txt.
  When 3 seeds green with 0 threads/pids: record MP15 = 36fddb4f0f (carries baa4449ceb). Told harness-tools.md and
  desktop-v1.md (does the renderer set computer_use in device.declare?).
  LEFT for computer_use: (d) device-only offer when THIS host has no driver (main's apply_device_parameter adds the
  schema with agent_side=False wording; ours: specs/computer_use.py:15 availability is per host, surface built in
  agent/session.py:103 offered()); (e2) a screenshot over the app's ~1 MiB output cap end to end (the chunking is
  proven in the differential's Windows stand-in only).
- 17:30 baa4449ceb computer_use device transport (NOT offered yet): tools/desktop/computer_use/device_driver.py
  (DeviceDriver over a typed Shell seam; chunked fetch; main's scripts). Differential vs main's _DeviceCuaSession
  through one scripted computer: REAL cua-driver 0.52 on Xvfb (display found by its abstract socket: the
  /tmp/.X11-unix file is not visible here) + Windows stand-in; mutations d1-d5 red (replay-cua.txt). LEFT (in
  order): (a) Cua takes a client (McpClient gains dead()/can_run_unasked(); Cua.close sends end_session only when
  can_run_unasked); handler.py:389 _backend picks desktop.device when ctx.device_call (shell = device_backend(ctx,
  ctx.device_call).run with cwd=temp_dir, stop=ctx.cancel; can_run_unasked = route.grants.standing() and
  route.connected()); handler.py:426 death check via client.dead(). (b) dispatch.py _DESCRIBE "computer_use":
  ("Use your screen: <action>", json) (harness-tools' file: tell them). (c) descriptor.py:51 tool_names adds
  computer_use when device.computer_use; schema.py:43 offer(). (d) main also offers computer_use, device-only
  (agent_side=False wording), when THIS host has no driver (specs/computer_use.py:15 availability is per host;
  needs the conversation's device at surface time: agent/session.py:103). (e) e2e over --ws with a scripted
  Desktop whose device.exec runs bash with the real driver on Xvfb: one authorize per computer_use call, a
  screenshot over the app output cap intact, close without grant sends nothing.
- 16:45 MP14 RECORDED at 5e592791e1 (see Merge points). Claimed computer_use device="user" in harness-tools.md
  (16:00). Plan for it (advisor): new transport file under tools/desktop/computer_use (do not edit harness-tools'
  tools/device files beyond descriptor.tool_names/schema); script-level differential vs main's _DeviceCuaSession
  (recording env_for_call, canned exec replies; linux, windows=True, long temp dir); then one e2e with a stand-in
  cua-driver (one authorize per call, screenshot over the exec output cap intact, bounded refused, standard under
  yolo, close without grant sends nothing, no-JSON reply restarts); acceptance from main's 5 fix commits' tests
  (0ed062aa17 4ca20f9c09 1c3a67d21f 7dba44ecff 06624290ce). Flip tool_names LAST with the e2e.
- 15:42 c1532c14e5 SecretPurpose.SUDO + Secret.command + connector "Password needed" (main-equal differential, 2
  cases; told harness-tools.md, whose interactive sudo prompt cb5e94f30a asks without a purpose yet). Dropped from my
  list: file tools without python3 (harness-tools MP7 9e55c8965a did it). Replied gateway-platforms (Outbound.file
  in native: no compat path).
- 15:20 MP13 RECORDED at 29f95e10cd (see Merge points). After it: 72890ffecae hub_index rows typed JsonObject (6
  Any rows gone; skills differentials pass). Next: Desktop presence sender is desktop-v1's (not built there yet);
  lead question on the phone answering prompts (Needs the operator); then look for remaining W6 parity gaps.
- 15:00 rw/plugins-v1 = 29f95e10cd. Since MP12b: d08f7644e1/33e93c6642 vault "Input needed"; 2bbee04210..dead8090b4
  presence (desktop_active, quiet_while_active, active_seconds; client.activity); 58b072674d -z memory notice;
  e6a213bf5c merged integration c2d5d582d4 (batch 21; it landed MP12 2ac6dd1439, NOT MP12b: MP13 carries MP12b);
  9e35791a99 turn_origin relabel (delegation_result/process_notification, 4 more differential cases, r1/r2 red:
  replay-presence/result-origin.txt); 0a88ded00f lint; 29f95e10cd comment (cron.delivery.notify unread anywhere:
  told gateway-platforms.md; push unaffected, main's privacy filter drops it).
  Evidence: checks.sh e6a2 ALL CLEAN (0 rows; renderer casts fixed by desktop MP9), 9e35 slop tests row fixed by
  0a88. shuffle8 (10 files, dead8090b4, mp tree) 3x: 0 failed, 0 threads, 0 pids. Mutations: replay-input 4/4,
  replay-presence 9/9 + 2/2. area16 (84 files) RUNNING in mp tree at e6a213bf5c since 14:44: runs/area-mp13b-*.log.
  When green: record MP13 at e6a213bf5c (or at the head after a rerun of the presence file), tell integration.
- 14:20 area15 (mp tree 76991b793d, 80 files) DONE: clean but bubblewrap differential (2 F + 2 E, main's side
  "Tool 'terminal' does not exist": host class) and test_plugins_left_out memory x7 = REAL regression from the
  integration merge (cli file_log sends warnings to files; -z lost the left-out notice): fixed 58b072674d (oneshot
  sink writes MemoryUnavailable to stderr; 40/40). 2bbee04210 presence slice built (rpc client.activity, Attendance,
  SDK TurnEnd.client/present, connector desktop_active/quiet_while_active/active_seconds); differential 13 cases
  green; 0fd.. push differential's main side now gets gateway facts. Related suites: runs/slice2-related.log.
  NEXT: mutations for presence (replay-presence/), checks.sh at head, shuffle x3 (mobile, question hooks, vault,
  presence), then record MP13 (slices 1+2 + left-out fix), tell integration.
- 13:58 33e93c6642 a real Chromium code prompt reaches a recording plugin with its site (site-only mutation red).
  FOUND (not mine, also in the end report): SUDO_PASSWORD is accepted and shown in `hermes status` but nothing feeds
  it to sudo, and no turn prompts for a sudo password (main does both): silent change for an existing user
  (harness-tools.md 13:50). No mid-turn password-manager unlock prompt either (users.md 13:58).
- 13:50 d08f7644e1 slice 1 DONE: browser vault prompts ping "Input needed" with main's bodies (Secret.purpose/site
  typed; SDK QuestionOpen.purpose/site 1.6; the login password asks no second ping). Differential vs main's
  vault.code + vault.save_login (2 cases), vault integration (real Chromium) + question hooks assert the purposes.
  Mutations 4/4 red (tmp/plugins-v1/replay-input/result.txt). Told users.md (vault.py call lines), desktop-v1.md
  (purpose available for cards), harness-tools.md (rewrite has NO interactive sudo password prompt; main has one).
- 13:35 merged integration 3f8e17d5ec as 47a4b65800 (clean, 187 commits; wire contract --check 0, tern --check 0).
  checks.sh at 47a4b65800: ALL CLEAN but renderer casts 45>42 (desktop's; runs/checks-47a4.txt). 76991b793d: tap
  search test asserts each repo once + main's tap order through result order (integration's 09:45 ask; mutation
  user-taps-first red; 3/3 green).
- mp14 waiter KILLED 13:33 (never got a slot). LEAD-1219 item 11: workers never queue full suites; merge points =
  checks.sh + area + replays + shuffle x3. wt2/plugins-v1-mp is on branch rw/plugins-v1-mp13 at 76991b793d (just
  install + tui build 0); area15 (80 files = area14 + gateway left-out, skill hub, rpc plugins, defaults) running
  there since 13:43: runs/area-mp13-{0,1,2}.log, done marker runs/area-mp13.done. Do not move the mp tree until done.
- Next (advisor 13:40): (1) prompt kinds on the phone: sudo "Password needed", vault "Input needed" with main's
  bodies, via a typed purpose on Secret + QuestionOpen (not name matching), differential vs main's
  _server_request_payload; (2) presence quieting server half (wire report + plugin fact + desktop_active rule,
  scripted client); (3) answering from the notification: read main's connector openapi.yaml first; core's
  turn.respond{request} is the candidate; (4) proof debt: shuffle x3 + connector branch coverage for activity,
  follow-up, question suites before MP13.

## Previous resume (session 2026-12-19 08:40-13:00 UTC)
- ~13:00 MP12b RECORDED at e814d38808 (supersedes 2ac6dd1439). Session ends here. Next session: (1) mp14 (MP10
  eb0a69b884, waiter pid 2929546, runs/mp14.txt) - when it ends classify; if it never got a slot, requeue at
  MP12b; it does not cover the 25c222ef28 merge. (2) watch plugin-api.md / gateway-v1.md / core-v1.md for objections
  to Origin, tool.start, stream.start, ToolHooks.start. (3) connector gaps: presence (desktop-v1), cron
  cron.delivery.notify (cron worker), vault "Input needed" (needs a core fact on question.open). (4) bubblewrap
  differential: main's side times out on this host under load; consider raising nothing, ask harness-tools if the
  hung `bwrap --unshare-user --ro-bind / / true` probes are host-wide.
- ~11:40 MP12 RECORDED at 2ac6dd1439. Checked (advisor): a real cron run's ToolCall.platform is "cron"
  (cron/run.py SessionOptions platform="cron"), so the follow-up guard holds; review forks and /btw do not fire
  model.request (only Turn.call does), so no phantom agents; Session.id never changes (no mid-turn rename here).
  Left: presence quieting (desktop-v1), cron.delivery.notify (cron has no setting; origin always notify=True),
  vault prompts titled "Secret needed" vs main "Input needed", phone answering a prompt. mp14 (MP10) still queued.
- 10:40 MP10 RECORDED at eb0a69b884 (Live Activity). MP8/MP9 recorded too. Done this session: question.open/close
  + question pings, plugin.cron + follow-up reply, Live Activity, review of plugin-api's default pass (plugin-api.md),
  python3-in-remote-terminal finding sent to harness-tools.md, presence ask sent to desktop-v1.md.
  ~11:00 MP11 RECORDED at acee0bc69a (stream.start + "writing"). Left in the connector: presence quieting (waits on
  desktop-v1), Outbound.origin for cron->push (plugin-api item 7; a follow-up/cron push files a separate
  "Push delivery" conversation), phone answering a prompt from the notification (no app connection to a prompt API).
- 09:50 MP8 RECORDED at d5c30230ce (question.open/close + desktop question pings). Next: connector follow-up reply
  (main device/continuation.py: a pending device request schedules a one-shot cron job `hermes-mobile-device-access-
  <request_id>` in 1m, deliver push, toolsets [mobile_device], via cron.plugin_api.ensure_named_job; the port has
  bridge.defer_reply/reply_due/mark_reply but never schedules: a pending answer is silently lost). Needs a plugin
  cron seam (plugin.cron.ensure(name, ...)). Presence quieting: needs desktop-v1 to report client idle (main
  gateway/session_presence.py) + an RPC/engine fact: cross-worker, deferred.
- Host rebooted 19-12 08:34 (LEAD-1219). rw/plugins-v1 = 5dd476f121 clean; integration still d2b7a2f0f0.
- MP7 area10 classified 08:50 (quiet host, load <1): every area10 failure passes alone at 5dd476f121
  (advanced_delegation show/presets, memory_config_writes, fallback chain, setup_secrets, memory_provider trivial);
  REPL [slash-confirm] failed once then passed alone (cli-v1's known flake, base on 70dbfef6fe). MP7 = LANDABLE.
- (10:40) mp13 (MP7) waiter stopped before it got a slot; wt2/plugins-v1-mp moved to branch rw/plugins-v1-mp10 at
  eb0a69b884 (just install + tui build 0) and mp14 QUEUED there 10:40 (runs/mp14.txt, homes runs/mp14, waiter pid
  2929546). MP10 contains MP7-MP9, so mp14 is the full-suite evidence for all four. Do NOT move wt2/plugins-v1-mp
  until mp14 ends. When it ends: classify vs the bubblewrap/load classes in the MP7/MP9 entries.
- checks.sh rerun at 5dd476f121 with `just types` (LEAD-1219 item 3): ALL CLEAN except integration's three renderer
  rows (casts 45>42, record 15>11, jsonParse 9>8 = panels/desktop, not mine) (runs/checks-5dd4-types.txt).
- Next (advisor 08:55): connector seams plugin-api deferred, taken myself as additive events (told plugin-api.md):
  1 human-input event (clarify/sudo/secret -> phone), 2 presence quieting + cron origin, 3 continuation (device
  result after the turn ended), 4 Live Activity (owned poster thread, injected clock). Then device file tools without
  python3 on the user's computer (main needs only a POSIX shell).

## Older resume (01:35: MP5 RECORDED landable at a97cb88c9d; see Merge points)
## (session 2026-12-14 22:30 - 2026-12-15 00:25 UTC; read this block first)
- SESSION 2026-12-15 01:15-: 2770e3b881 skills.sh/GitHub identifiers the index lists install from the index's
  folder (resolved_github_id, repo/path, then main's slug/generic/root discovery for skills.sh rows only):
  tests/differential/test_skills_index_install_vs_main.py 7 cases; replays 5/5 red
  (tmp/plugins-v1/replay-index/result.txt: 76019320fb x2, f8d479b69b, d2c05341fc, 429f966018). Parity kept, not
  fixed: `skills update` of a skills.sh install still uses skills.sh discovery (main's update asks only the recorded
  source's adapter, whose candidates can hit a same-named top folder too).
- bada54c049 platform differential for real-profile browsing (macOS/Windows/Linux profile folders, macOS
  `defaults` and Linux `xdg-settings` defaults, PATH program; 39 cases = main). Branch coverage: device 87%
  (cov/branch-coverage-device-2770.txt), real-profile 78% (was 72%; cov/branch-coverage-realprofile-2770.txt).
  Runner: tmp/plugins-v1/cov/cov-area.sh OUT 'globs' tests... Shuffle x3 (device + real-profile + index install):
  runs/shuffle5/summary.txt.
- 7abca6da79 left-out memory test asserts the provider's own home files survive; REASONS row for the Codex
  app-server runtime (the only section-6 item without one). Left-out suites at head: 41 passed.
- 7c2eee0941 `--source github` = main's GitHubSource over DEFAULT_TAPS + user taps (archives, one per repo per
  search, failed ones not retried; one folder deep; ./_ skipped; fm name/description/tags), `--source hermes-index`
  searches the index (was empty), named registries list no index rows. Search differential +5 cases (main's GitHub
  API stand-in lists exactly 5 tap skills); replays 5/5 red (tmp/plugins-v1/replay-github/result.txt).
- 9aa6a0170d connector bridge differential (72 requests + key reuse = main's bridge 2.0.3). Connector branch
  coverage 65% -> 78% (bridge 48 -> 88; cov/branch-coverage-connector-bridge.txt). Replays: the catalog clone is
  one squashed commit (no fix history), so 5 of main's guards taken out instead, 5/5 red
  (tmp/plugins-v1/replay-bridge/result.txt). Proof sets now: secrets, skills search, skills index install,
  device (replays 6/6, 87%, shuffle5), real-profile (replays 6/6, 78%, shuffle5), connector (5/5 guards, 78%).
  Connector shuffle x3 (5 files incl. the bridge differential): 3x0 failed, 0 threads, 0 leftover pids (runs/shuffle6/summary.txt).
- 498bd5342f (after the MP6 freeze -> MP7) official optional skills on live main (main 4227336677): search lists
  folders this install lacks (GitHub tree, 1 h memo .hub/index-cache/official_optional_dirs.json), install reads the
  folder at that tree, live stubs install upstream as trusted; the official source is asked first by the
  identifier's last segment (main's order: `skills-sh/x/y/pdf` installs official `pdf`); stubs named by upstream
  folder. Index-install differential 12 cases, search differential asserts the live row; replays 5/5 red
  (tmp/plugins-v1/replay-live/result.txt). 9aa6a0170d (tests only) also goes to MP7.
- RPC SkillOffer trust: main's desktop declares trust_level in its types but no component renders it: no gap.
- (superseded by 9aa6a0170d) Connector proof: no honest branch figure (subprocess gateway tests break stderr-exact asserts under coverage:
  revisit with cov-area.sh, which no longer sets `source` and so prints no CoverageWarning); replays: catalog clone
  is one squashed commit, so main's fix history for it is in main's repo only if the plugin lived there.
- (done 01:35) MP5 recorded landable at a97cb88c9d; area8 classified; mp11 waiter stopped (full suite pending,
  LEAD-1215 item 1). The mp tree is free.
- Open (found 00:40, not fixed): a skills.sh search row installs by discovery (github_offer("skills-sh/...")
  finds the folder by name), not the index's `resolved_github_id` directory as main's HermesIndexSource.fetch
  does; two same-named folders in one repo could install the other one (hub_index.target / hub_sources.fetch:348).
  Also: gateway/api/sessions.py:336 deletes sessions without releasing a device route (gateway process holds none
  today; same class as the auto-prune residual).
- Next (03:00): classify area9 + record MP6 (full suite pending per LEAD-1215 if mp12 has no slot); connector
  shuffle x3; then MP7 (= 9aa6a0170d + 498bd5342f + whatever follows). Done this session: index install, proof sets,
  left-out rerun, GitHub-API search, live official skills. Older list: for `--source github` (main's GitHubSource with its default taps,
  skipped while the index answers); RPC SkillOffer `trust` (wire field, desktop shows main's trust badge) if
  desktop-v1 wants it; device routes of sessions pruned by the maintenance process; connector M2b items waiting on
  plugin-api (Outbound.origin asked 20:15, no answer yet).
- 22:32 killed the mp9 waiter (593319; never got a slot; tree 26 commits behind integration afaa4c6fb6). Full runs
  on this host hang in `hermes import` sync(2) (integration.md 20:5x) until W0's restore fix lands: MP4 is recorded
  on checks.sh + area suites, the full run queued as confirmation only.
- rw/plugins-v1 head before this session: b48f39d613 (`command` secret source, 6 differential cases) on b2f3e85101
  (token rotation clears the sealed cache) on 3c0e2911e5 (Bitwarden outages). All go into MP4.
- b9b31b4439 merged afaa4c6fb6 (contract regenerated, tern rebuilt --check 0). mp tree ff'd to it (TUI built):
  checks.sh ALL CLEAN (runs/checks-b9b3.txt). Area 108 files in 3 processes: runs/area-b9b3-{0,1,2}.log
  (area5-files.txt; shard 1: only core_redact linearity x2 at load 60).
- 17bd219382 device route released on sessions.delete + session.prune (main 295d4d1aaa; red before).
- 17c2936604 secrets.sources naming an unknown source (a previous-API plugin's register_secret_source, never loaded
  here) gets main's warning once (main prints it twice): test_cli_secrets_report_vs_main new case, red without.
- 0c370a03d8 (+ ty fix) tokens typed at a terminal: getpass echo_char="*" = main's masked prompt; Ctrl-C at any
  secrets prompt exits 130 with nothing written (main: traceback). tests/differential/
  test_cli_secrets_setup_tty_vs_main.py 12 pty cases; replays red (no echo_char; no _asking). Told cli-v1 (its sites).
- Replied plugin-api (default-plugin install: theirs) and harness-tools (Finished.recreated fine).
- MP4 RECORDED at b9b31b4439 (Merge points; told W0 23:10). mp tree: branch rw/plugins-v1-mp5 at 78bfd3d246,
  checks + area6 (113 files) running in background: runs/checks-78bf.txt, runs/area-mp5-{0,1,2}.log.
- 2f1192ce5f turn.send to a deleted conversation takes no route back (red without). dffcee6ea3 REASONS rows.
- Skills search at main's semantics (tests/differential/test_skills_search_vs_main.py, 16 cases, mutations red):
  78bfd3d246 index hit (main's ranking/merge/limit, browse.sh live, optional tags, index identifiers; trust stays
  derived: REASONS row), 64088c8f81 registry fallback/--source (new hub_search.py: skills.sh, ClawHub walker +
  exact slug + listing, LobeHub; Budget-bounded pool), 293bea452f short-name resolution for install/inspect (CLI
  + RPC). Not built: main's UrlSource search (a SKILL.md URL as the query), GitHub API search for --source github
  (ours: index rows + taps), optional skills on live main not in this install (_list_remote_skill_dirs), the
  human-readable search/browse screens (handed to cli-v1 23:40), RPC SkillOffer has no trust field.
- Plugin-source overclaim corrected: the unknown-source warning fires only when secrets.sources lists the name and
  a built-in source is on; a home whose only source is a plugin's sees the previous-API start-up notice (REPL and
  desktop), nothing on plain CLI commands.
- Device route residual: auto-prune runs in the maintenance process, not the RPC server, so a route of a session
  pruned there stays in the server's memory until it exits (a send to it is refused and takes nothing back).
- 6d26eae9a3 type counts back (any_map/bare_time rose at 78bf: checks-78bf.txt). 59e8cb87d2 report test refuses git
  https (main's --version update fetch left git-remote-https: ERROR at teardown in area-mp5-0). 386fadb952 TTY test
  waits for the re-asked region prompt (race at load 65). Ctrl-C TTY cases were red in area-mp5-1 at load 60 (pass
  alone x2): read area-mp5-1.log when it ends.
- ebc2d31375 merged integration b7ff34b396 (has W0's sync(2) fix 4e7a7c249d; clean merge; contract + tern --check 0).
- area-mp5 (78bf, 113 files) findings, all fixed: report --version teardown leak (59e8cb87d2), TTY re-asked prompt
  race (386fadb952), Ctrl-C cases hung: a background-job test run has SIGINT ignored and the pty harness passed it
  on (ec05a61745: launcher resets SIGINT/SIGQUIT; reproduced and fixed under `bash -c '... & wait'`). Nothing else.
- MP5 CANDIDATE = ec05a61745 (mp tree, branch rw/plugins-v1-mp5; TUI built). checks.sh ALL CLEAN
  (runs/checks-ec05.txt). Full run mp10 QUEUED 23:5x (runs/mp10.txt, results runs/mp10; tree must not move).
  Area7 (25 files: changed tests + every repl_pty user): runs/area-ec05-{0,1,2}.log.
- ba4b381bff (after the MP5 freeze, goes in MP6): --source <provider> narrows the index before ranking/cut, no
  registry asked (main e75b5a2d38, 5457c48df2).
- Skills search proof: replays 6/6 red (tmp/plugins-v1/replay-search/result.txt: 13dcfc112b, trust sort before cut,
  _exact_name_hits slug pass, e75b5a2d38, 5457c48df2, two-word ClawHub slug); branch coverage hub_index 85 /
  hub_search 87 = 86% (cov/branch-coverage-search-ba4b.txt); shuffle x3: runs/shuffle4/summary.txt (runner
  scripts/shuffle.sh).
- area-ec05 shard 2: test_services_fallback_vs_main [empty] F + 2 teardown E + 1 collateral E in test_skill_hub = main's
  "dependency lock still held after 10.0s" and its background installer left on the home (load); passes alone 14/14.
- Correction: main's UrlSource.search returns [] (nothing to port). Still not built: GitHub API search for
  --source github (ours: index rows + taps), optional skills on live main (_list_remote_skill_dirs).

## Earlier resume (session 2026-12-14 18:20-20:55 UTC)
- State at 20:55: rw/plugins-v1 = 3c0e2911e5 (clean). MP4 candidate FROZEN in wt2/plugins-v1-mp at 612ba0a636 (branch
  rw/plugins-v1-mp4). Its full suite mp9 is QUEUED (waiter pid 593319 since 18:27; results runs/mp9, log runs/mp9.txt;
  slots held by integration run 13 and core-v1). Area run runs/area-bcb0.log (one process, main configured) running.
  When mp9 ends: classify vs integration full12 (tmp/w0/land/full12-keep) and runs/area-bcb0.log; record MP4 under
  Merge points with checks-bcb0.txt + shuffle3 + replays + coverage below; tell W0 (integration.md). If integration
  moved first: merge it into rw/plugins-v1, refreeze, requeue.
- Area at the frozen tree DONE (runs/area-bcb0.log, 801 tests, main configured): 3 failed, all
  test_cli_repl_vs_main: ctrl-c-streaming and clarify-interrupted pass alone (load ~35); [secret] fails alone too
  (328-317 != 12: the token reading depends on the checkout's path length, W0's 14:55 note, sent to cli-v1; passes
  in the main checkout per W0 18:0x). Not this branch's code. The two secrets files changed under the run pass at
  612ba0a636 (rerun).
- Checked (advisor 21:00): `chat -q` pulls the vault twice with cache_ttl_seconds 0 on BOTH sides (main 2, ours 2,
  failing and working vault): no regression. b2f3e85101 token rotation also clears bws_cache.enc.json.
- After MP4: 3c0e2911e5 (Bitwarden outages) + b2f3e85101 start MP5.
- Next, in order (advisor): device route release on session delete (DeviceRoutes.release not wired); what a profile
  with main's `command` secret source or a plugin-registered source gets here (needs a plain start-up line + test if
  silent); interactive secrets prompts under pty_pair; then `hermes skills search` parity (analysis below).
- rw/plugins-v1 merged integration 87288d4c0f as a47dcba344 (18 conflicts; bots files + 3 bot tests = integration's,
  the bots worker owns them; requirements test = integration's PyYAML-free one; contract regenerated; rest both kept).
- 3bec9e5aff: device dispatcher is a typed ToolContext.device_dispatch set by agent.setup.tool_context (no module
  path string: hermes.tools module_string back to baseline; ToolContext with user_device but no dispatcher refuses
  to build). 7dcb5ec4d1 tern bundle rebuilt for the wire. 3e8e960c9e late_import hoisted (silent_runs), browser
  dialog timeout Seconds (bare_time back under baseline).
- checks.sh at 7dcb5ec4d1 (runs/checks-7dcb.txt): ty/ruff/boundaries/patterns clean, just typecheck/lint/fmt 0;
  slop late_import 104>103 and bare_time 80>79 -> both fixed by 3e8e960c9e (rerun pending: runs/checks-3e8e.txt).
- FROZEN: wt2/plugins-v1-mp on branch rw/plugins-v1-mp4 = 3e8e960c9e (venv = integration's package set; TUI built;
  tern --check ok). Full suite mp9 QUEUED (detached waiter; results runs/mp9, log runs/mp9.txt; timings from
  tmp/w0/land/full12-keep). Area run there: runs/area-3e8e.log (100 files: tmp/plugins-v1/area3-files.txt).
  Do NOT move wt2/plugins-v1-mp until mp9 ends.
- When mp9 is in: classify (base = integration full run 12/13 in tmp/w0/land), record MP4 at 3e8e960c9e below, tell W0.
- W0 10:25 own_store facts: FIXED 68eb942fb5 (kept copy _refs/main-store/runtime.facts.json).
- 98fc49285d start-up secret-source report on stderr (main's lines, ErrorKind + hints, bws summary, PULLED memo so
  the report and the command share one pull); test_cli_secrets_report_vs_main.py 9/9, replays red (no print; no
  summary). 334743aa65 secrets status/sync x2 (17 cases), 33baf021fa token x2 + bitwarden install (9 cases):
  tests/differential/test_cli_secrets_status_vs_main.py. Left of `hermes secrets`: bitwarden setup, onepassword setup.
- f031cda1b9 Bitwarden endpoint validation (main's validate_server_url/apply_server_url_to_env: a configured bad
  endpoint fails, an inherited one is dropped with main's warning + log line; 5 cases, red without the check).
  6a1921e632 bitwarden/onepassword setup (12 non-TTY cases). `hermes secrets` is now complete (16 commands).
- mp tree now at 6a1921e632 (ff'd; mp9 not started); checks.sh all clean (runs/checks-6a19.txt). Area run stopped
  (mp9 covers it). mp9 waiter pid 593319 queued since 18:27 (lost slot 2 to core-v1 at 19:30).
- 317a774864 connector `push` platform (deliver: push): differential vs main's standalone sender (cron job under
  `hermes gateway run` -> relay; opened notification + filed conversation equal; red without the cron unwrap).
  Asked plugin-api (plugin-api.md 20:15) for Outbound.origin (main's in-gateway cron metadata: job_id/notify/run
  session). 62a65a6c62 the connector port was missing from pyproject data-files (wheel installs had no connector;
  test_plugin_release red since mp8 = mine). 9bed70d02f test_sleep row fixed (until()).
- mp tree at 9bed70d02f; checks.sh all clean (runs/checks-head.txt). mp9 still queued (waiter 593319).
- Advisor review (20:25) acted on: 4179908a05 report printed in run() before parsing (main prints it before help,
  usage errors, plugin commands and with --ignore-user-config; probed); for_home pulls afresh again (PULLED only for
  a CLI command: for_command), test_secrets_pull_scope.py red with the memo put back; stop_daemons after every main
  run in the secrets differentials (main's background default-plugin installer caused a teardown ERROR once).
  bcb0342af2 bitwarden install refuses a profile run elsewhere (main's _on_this_host wraps every subcommand).
- FROZEN for MP4: wt2/plugins-v1-mp at **bcb0342af2** (integration still 87288d4c0f). checks.sh all clean
  (runs/checks-bcb0.txt); collect-only 9017 tests, 0 errors. Area run with main configured, one process:
  runs/area-bcb0.log (106 files: tmp/plugins-v1/area4-files.txt). mp9 waiter 593319 alive (queued 18:27).
- Secrets subsystem proof (rw/plugins-v1 6d32b7bccb): main fix replays 6/6 red (98ae01e6e4, 6fcaaf893e, 0616584a46,
  a6d3eff7f3, e34c712de5, e106c18822; tmp/plugins-v1/replay-secrets/result.txt, tree clean after); branch coverage
  79% (cli/commands/secrets 78, secrets 84, bitwarden 80, redaction 59; cov/branch-coverage-secrets-6d32.txt,
  subprocess coverage, 0 failures); 3 shuffled runs: runs/shuffle3/summary.txt (running).
- Open in `hermes secrets` (not proven): the interactive paths (region menu, project pick, hidden token prompts:
  getpass here vs main's masked_secret_prompt that echoes `*`), main's encrypted last-good Bitwarden cache
  (secrets.bitwarden.encrypted_cache) and 429 retry with backoff, the `command` source, plugin-registered sources.
- Left-out matrix vs SPEC section 6 items 9-11 audited (read-only, 20:20): every item has its test.
  plugins listing / install / enable / commands / memory fallback: tests/e2e/test_plugins_left_out.py (parametrized
  over scope.LEFT_OUT + LEFT_OUT_MEMORY); chat platforms Feishu/QQ/Weixin/X Chat, Teams pipeline, Codex app-server:
  tests/integration/test_gateway_left_out.py; desktop add-ons over RPC: test_rpc_plugins (1450e0f381); migrate help:
  test_cli_table intended pages (4d07af6874); lsp: test_plugins_left_out lsp cases.
- shuffle3 (3 seeds, 85 tests: secrets x5 files, pull scope, device, push platform): 0 failed, 0 threads, 0 leftover
  pids (runs/shuffle3/summary.txt) after 612ba0a636 (status differential ran both sides at one path: Rich wrapped a
  long TMPDIR path; test-only, ff'd into the frozen mp tree before mp9's slot).
- 3c0e2911e5 Bitwarden outages: 429 retry, last-good fallback (plain / sealed), secrets.bitwarden.encrypted_cache in
  main's bws_cache.enc.json format (main's file opens here): tests/differential/test_secrets_outage_vs_main.py (8).
  Replays now 8/8 red (+ b89713fc9b, 1521c85db6). NOT in MP4 (frozen at 612ba0a636): next merge point.
- Area run area-bcb0 (mp tree, one process, load ~35) is slow: 27% at 20:43; read its -rfE summary when it ends.
- NEXT (analysed 20:50, not started): `hermes skills search` parity. main (tools/skills_hub_search.py
  parallel_search_sources + unified_search; hermes_cli/skills_hub.py do_search, `--json` gives name, identifier,
  source, trust_level, description): with the hermes index reachable the API sources (github, skills-sh, clawhub,
  lobehub, well-known) are skipped, but official, hermes-index, url AND browse-sh are searched live every time
  (browse-sh is not in _API_SOURCE_IDS: its catalog /api/skills, _first_matching over name/title/description/
  hostname/category/tags); a non-empty query the index answers with nothing then fans out to skills-sh (SEARCH_URL
  q/limit), clawhub (catalog walker + _exact_slug_meta for 2+ terms + listing API fallback), lobehub (index +
  _first_matching), well-known, within 8 s (_INDEX_MISS_FALLBACK_BUDGET). Merge: dedupe by identifier keeping the
  higher trust, stable sort by trust desc (order within a rank = source completion order: compare as sets), limit.
  The rewrite (hub_index.search) has index + optional + taps only, ranked by name match. Plan: port the four search
  adapters into hub_registries, the orchestration into hub_index.search; differential = main's do_search(as_json)
  under a driver that rebases httpx hosts to a stand-in (as test_skills_registries_vs_main does) vs ours with
  Endpoints, for: an index hit + browse.sh hit, an index miss found on skills.sh/lobehub/clawhub, a 2-term exact
  ClawHub slug, `--source X` filters. Also bare-slug install falling through to ClawHub.
- Open: interactive `hermes secrets` prompts (pty); main's masked prompt (`*` per key) vs getpass across the CLI
  (cli worker's area: told in report).

## Previous resume (session end 2026-12-14 ~10:20 UTC)
- Candidate merge point: rw/plugins-v1-mp3 **c0a37acdcd** (= 7ba411d793 + the lazy device dispatcher fix; base
  integration 57533b934e). checks.sh at 7ba411d793 all clean (runs/checks-7ba4.txt); c0a37acdcd only moves one
  import in tools/registry/dispatch.py (ruff/ty clean). test_core_tools_surface::test_building_imports_no_handler was
  red at 7ba411d793 (my 1e458d27e3) and is green at c0a37acdcd.
- Running detached: mp8 full-suite waiter pid 1678121 (`ps -eo pid,args | grep -E '^ *[0-9]+ bash
  /home/dev/workspaces/_refs/full-suite.sh --wrapper .*plugins-v1-mp\.sh'`; one waiter only; it runs the tree as it
  is when it gets a slot = c0a37acdcd): runs/mp8.txt, results runs/mp8. Area run in the same tree: runs/area-7ba4.log
  (started at 7ba411d793; dispatch.py changed under it at ~10:15, so treat a device/surface failure there as mixed).
  Do NOT check anything out in wt2/plugins-v1-mp until mp8 is done.
- When both are in: classify failures (base: runs/land1-rerun, runs/mp3-classified.md; load flakes seen: core_redact
  linearity, file_publication windows-retry; one ERROR once at 7ba411d793 in
  test_tools_secrets_vs_main::test_a_sources_bootstrap_token_never_reaches_a_command_as_main[False], passed on
  rerun, text never read: mine if it recurs), record the merge point at c0a37acdcd under Merge points (entry written,
  add numbers), tell W0. Known difference to list with it: main's start-up secret-source report on stderr (FOUND
  below) is not printed here (b443aaf132 logs it).
- rw/plugins-v1 head (next merge point): integration 51fcf3f27c merged as a159761d15 (8 conflicts, both sides kept;
  contract regenerated), e2556d72a1 lazy device dispatcher (+ Ran in the device test), 6c6951d9aa secrets CLI slice 1,
  + enabled-start disable differential. Merge-touched suites pass (device, served-session secrets, rpc plugins,
  contract, child_env, docker, core surface).
- Core (From core 10:40): Cancel.set will take a Stop when core MP1 lands: my device backend passes `stop` callables,
  not Cancel.set strings; recheck after it lands.
- Next work, in order: (1) main's start-up secret-source report on stderr before every CLI command (FOUND below), with
  an in-process "pull once per home" memo so no second bws call; (2) rest of `hermes secrets` (status, sync, token,
  setup, install) in tests/differential/test_cli_secrets_vs_main.py; (3) push platform when plugin-api lands items
  1-2 (they took them, From plugin-api 10:00).

## Resume 2026-12-14 08:55 after the power loss (fourth)
- wip(power-checkpoint) b2a15d72cd verified and split: kept rpc/device.py move_to (9b3bff45b0, main 7cc6e76ec7,
  tests/integration/test_rpc_device_routes.py 8 cases), device exec cancel-at-timeout + terminal guard never
  sandboxed on device (c98951336c, from stash@{0} which held the backend half), stand-in bounded (384c904fdb).
  Dropped from the checkpoint: src/hermes/tools/bots/{message,roster}.py relay edits and test_rpc_transports
  `activity` (the bots worker's, with a stash-pop conflict marker; they are on rw/desktop-v1-bots 959102b867).
  Replays: old code -> the 3 new tests red (the timeout one by its 45 s bound). Device suites 20 pass + differential.
- mp7 (queued 07:40 at 084a6b8448) died with the host: mp7.txt empty. Replaced by mp8.
- Local rw/plugins-v1 no longer contains the pushed wip b2a15d72cd (reset, re-committed as 9b3bff45b0..384c904fdb):
  the next push of rw/plugins-v1 is not a fast-forward. stash@{0} "WIP on rw/plugins-v1: a125097587" is now
  c98951336c (do not reapply; never `git stash` here: stashes are shared across worktrees). Told bots (bots.md).
- Device exec margin vs main: main cancels at the command's timeout (base environment's own timer); here the
  app gets 2 s grace past timeout_s, then device.cancel + exit 124. No partial output either way.
- Secret-source values masked in every tool result (users' 08:02 ask, main redact_secret_sources): ab7092c906
  (hermes.secrets.redaction, Setup.source_secrets -> ToolContext.exact_secrets, dispatch._masked + terminal/file
  redactors take them first). Differential case added to test_tools_secrets_vs_main.py (9/9 pass; red with the
  fix taken out). Found while testing: the rewrite's commands never see a source's values unless granted in
  terminal.env_passthrough (child_env allowlist, TS12); main passes them. Deliberate (not mine); the test grants them.
  Area run at ab7092c906: runs/area-ab70.log (72 files, area2-files.txt).
- c881b6df04 lint (secrets __all__ += redaction; move_to takes the declaration: rpc bare_id back to 7);
  be9c27f710 renamed bootstrap token (`*_token_env`) never granted to a command (main Tier 1; differential x2).
  checks.sh at ab7092c906 had boundaries 1 + rpc bare_id 8>7, both fixed by c881b6df04 (runs/checks-ab70.txt).
  Related suites pass except core_redact linearity properties at load 35 (load; not touched).
- Told desktop-v1 (desktop-v1.md 09:20): server sends device.cancel at timeout_s + 2 s.
- 09:15 mp8 was queued twice at 384c904fdb (a nohup copy survived): both killed before taking a slot.
- Integration moved to 57533b934e (docs only): merged as 0b0e17b86e.
- 7b980ded01 Report.in_effect: a gateway/ACP profile (env already overlaid, override_existing false) still masks
  (tests/integration/test_secrets_masked_in_served_sessions.py); 6887dd021e machine tokens never granted in
  child_environ (cron scripts bypass grants.permitted; TS12 property extended); 604563d790 background-process
  notices mask source values. Each red before its fix.
- checks.sh at 604563d790: all clean (runs/checks-6045.txt). Device suites 21 pass.
- mp8 full run QUEUED ~09:50 at 604563d790, detached (setsid), frozen as rw/plugins-v1-mp3 in wt2/plugins-v1-mp
  (TUI bundle rebuilt at 384c; wire unchanged since): runs/mp8.txt, results runs/mp8. Area: runs/area-6045.log.
  When mp8 is in: classify vs runs/land1-rerun + base list, record the merge point at 604563d790.
- 065124f2d5 (after the mp8 freeze): panels 2+4, PluginOffer image/docs_url/screenshots + included port dressed
  from its catalogue entry (test_rpc_plugins.py new case; contract regenerated). Told panels.md.
- b73e95921c rpc `browser.real_profile` {available, blocker} (main's /api/status fields; differential x3). Told
  desktop-v1. Posted the push platform's needs to plugin-api.md (10:15): plugin enablement predicate, home channel
  default "device", standalone sender, delivery transcript session, human-input hooks, presence, cron run facts.
- 4d07af6874 `hermes migrate <agent>` help: the left-out agent-importers plugin no longer promised a catalog
  install (6 intended help pages + REASONS row; test_cli_table reads contracts/intended/cli when present).
- 1450e0f381 RPC left-out: plugins.inspect/install refuse a left-out catalog name with its sentence before any
  fetch; offers carry `unavailable` (test_rpc_plugins new case; namesake example moved accent-picker -> singularity).
- checks.sh at 1450e0f381 all clean (runs/checks-1450.txt). mp8 REQUEUED ~10:05 at 1450e0f381 (rw/plugins-v1-mp3
  refrozen, TUI rebuilt for the wire change): runs/mp8.txt / runs/mp8. The area runs in my worktree were mixed
  (edited while running): ignore area-ab70/area-6045; mp8 covers them. One-offs seen there: device_routes errors
  from a half-edited vault.py (gone), file_publication windows-retry (passes alone: load), core_redact linearity (load).
  When mp8 is in: classify, then record the merge point at 1450e0f381 (= everything since 0e5049f30a).
- Connector M2b push platform WAITS on plugin-api items 1 (enablement by the plugin: a /pair pairing) and 2 (home
  channel default) posted 10:15 (correction 10:35). Told cron (cron.md 10:30): cron scripts take env_passthrough
  without grants.permitted. Told panels: `unavailable` on offers.
- 7ba411d793 (in mp8): values an earlier pass applied stay masked when the session's own pull fails (_Applied
  owner per home; red before, override true/false).
- 6c6951d9aa `hermes secrets onepassword set/remove/disable`, `bitwarden disable` (differential 11 steps).
- FOUND (parity, mine): main prints its start-up secret-source report on stderr before EVERY CLI command when a
  source is enabled (hermes_cli/env_loader.py:1333: "  <label>: applied N secrets", "  <label>: <error>",
  "  <label>: → <hint>" (_remediation_hint), warnings, "  Secret sources: <conflict>"), once per process. Probe:
  bitwarden enabled without token -> `hermes config path` / `egress status` / `chat -q -Q` all print the two
  lines. The rewrite logs them (b443aaf132, whose premise "main never prints" was wrong for these commands). Build:
  one boot pass in the CLI entry for the active home that prints main's lines, with the later sites reusing it
  (no second bws call: the egress differential counts calls). Until then the secrets CLI differential covers a
  file with no source enabled.
- Next: the rest of `hermes secrets` (status x2, sync x2, token x2, setup x2, install): Bitwarden status/sync/disable/token
  (--no-verify), 1Password set/remove/status/sync/disable, then setup with every flag; differential vs main with
  the stand-in bws/op; token/disable clear caches (bws_cache.json) and a rotated token never serves the old pull. legacy.py stand-aside is moot here: previous-API plugins never load, so the legacy
  hermes-mobile-push can never be sending (its condition is always false; main would send too).

## Resume 2026-12-14 07:30 after the host reboot (third)
- rw/plugins-v1 merged integration ce4cc541d0 as 0e5049f30a (REASONS conflict: integration already had the update
  --yes / uninstall rows; dropped the duplicates). Tree identical to rw/plugins-v1-mp2 dbb414d3dc (wt2/plugins-v1-mp,
  frozen). mp venv = integration venv package set (uv pip freeze equal); TUI bundle rebuilt there.
- mp7 full run queued at dbb414d3dc 07:40 (runs/mp7.txt, results runs/mp7); area run at 0e5049f30a: runs/area-0e50.log
  (65 files, tmp/plugins-v1/area-files.txt).
- mp2 gained 084a6b8448 (cherry-pick of the secrets good-copy fix 3b1f..., before mp7 started): `secrets.for_home`
  loaded config with keep_good=True, so `hermes memory status` wrote a config good copy (test_compat_memory red on
  my branch, green on integration). mp7 runs at 084a6b8448.
- Base failures seen (told integration.md/plugin-api.md): 3 files `import yaml` (no PyYAML in the venv);
  test_rpc_conversation::test_voice_record_transcribes_one_take_and_stop_ends_a_long_one fails on integration too.
- R7/harness 50 user-device, agent half DONE on rw/plugins-v1: 1e458d27e3 (hermes.tools.device: descriptor,
  schema, prompt, route/grants, device backend, dispatch seam; own env slot exec.devices; FileJobs mixin),
  b0... consent-card test, 23e171f027 (rpc: device.declare, hello.desktop device.*, rpc/device.py sticky routes,
  DesktopRequests.request with codes + desktop.cancel, Session.run_turn(device=) offering + overlay block, wire
  client passes 4403/4404/4500), a125097587 (differential vs main: property, block, fingerprint, consent summaries,
  refusal sentences). Proof: tests/integration/test_tools_user_device.py (9), tests/e2e/test_rpc_user_device.py
  (real ws server + scripted Desktop running bash: write lands on the user's computer, not the server; Off refuses
  in main's words, nothing asked), tests/differential/test_tools_user_device_vs_main.py. Replays (6/6 red,
  tmp/plugins-v1/replay-dev/result.txt): 5d70920c37, a8d15754bc, b9203ccd98, 06b9904d6d, 0258c683a0, 3c7f8fb421.
  Differences from main, deliberate or open: the block rides the request overlay (end of the system message), not
  mid-prompt (no prompt repin); computer_use with device="user" not built (a device offers the five tools);
  device file tools run through the remote peer, which needs python3 on the user's computer (main needs only a
  POSIX shell: a Windows Git Bash without python cannot read/write files there) -> Needs the operator / later;
  release of a route on session delete not wired (DeviceRoutes.release exists); Desktop half (executor, switch,
  card, desktop.cancel) is desktop-v1's (posted the wire 08:30 in desktop-v1.md/rpc.md).
- Order now (advisor 07:45): user-device (harness 50; wire chosen by me, posted to desktop-v1/rpc), connector M2b
  (no-new-SDK pieces first), secrets child-env scrub then commands, left-out matrix check (folder/config unchanged,
  RPC offers, migrate help text), real-profile blocker field on the RPC the Settings row reads. Panels: one-line
  answers in panels.md. Never touch src/hermes/tools/bots/*.

## Resume 2026-12-14 ~22:05 after the second power cut (W6 kickoff: blocking failures, connector, device, real
profile, secrets, left-out tests)
- land1 (rw/plugins-v1-land 20f7811436, full run at host load ~100) finished: 29 failed, 8115 passed. Classified
  (runs/land1-rerun/): TUI bundle not built in wt2/plugins-v1-mp x5 (env: `just tui build`), azure-identity extra
  missing from that venv x5 (env), 3 Hypothesis counterexamples that reproduce on integration 70dbfef6fe too
  (base: runs/hypothesis-base-examples.txt, database copy runs/hypothesis-db-1214), REPL secret + start-modern
  (base on 70dbfef6fe), 5 that pass on integration (ctrl-c-streaming, cli_vault, setup x3: venv extras
  differ, keyring installed here; rerun with the venv synced to the integration's exact package set:
  runs/land1-rerun/five-samevenv.txt), load (linearity properties, docker).
- wt2/plugins-v1-mp now has rw/plugins-v1-r3 checked out (land + R3 owner objects) with integration 70dbfef6fe
  merged (abf867a9e9, REASONS rows from both sides), the late import hoisted (9cef047874; also 79cef17757 on
  rw/plugins-v1), and start-modern fixed (b33192c731: the REPL differential owns its runtime store, main's
  cua-driver row added; red on 70dbfef6fe). The mp venv was synced to the integration venv's package set
  (tmp/plugins-v1/mp-freeze.txt) so its results compare with the integration's.

## Merge points (newest first)

- **MP14 = rw/plugins-v1 5e592791e1 (LANDABLE; recorded 19-12 ~16:45 UTC; contains MP13 29f95e10cd; base
  integration c2d5d582d4, nothing newer to merge).** Adds: (1) c1532c14e5 SecretPurpose.SUDO + Secret.command +
  SDK QuestionOpen.command: the connector pings "Password needed" with main's body and the command (redacted,
  400 chars); prompts differential 2 sudo cases equal main. Until harness-tools passes the purpose (their
  sudo.py:224 asks `Secret("sudo password", ...)` with the default purpose; told 15:40), a real sudo prompt pings
  as "Secret needed". (2) 72890ffecae hub_index rows typed JsonObject (6 Any rows gone). (3) 75e0bbd5dc
  test_rpc_presence_vs_main: 400 seeded input/report/away/read sequences through our Presence (injected clock)
  and main's own report()/ClientPresence: every read equal, all four outcomes reached; mutations p10 (a report
  never moves back, main 456141668f) and p11 (a report always beats newer input) red. (4) 5f6f64555e --ws cases:
  the sending Desktop closes before the reply; another Desktop's report active / idle / none: equal main.
  (5) 5e592791e1 a `turn.send` with `notice: true` is not the person's hand (presence.by_hand): case
  notice-away-then-relayed red before, main-equal after. (6) 51050b34eb/2f9e40fc7e/91c8bc3a89 cdp.call_once
  raises cdp.Disconnected (an OSError) for any websockets failure: `hermes browser export-signins --json` printed
  a traceback when the copy browser died at start; now `{"status":"error",...}` as main (stand-in endpoints test;
  mutation c1 red). (7) 04d16da5bf PORTING maps turn_client/active_clients/session_viewers/turn_origin.
  Checks: checks.sh at 5e592791e1 ALL CLEAN, 0 rows over (runs/checks-5e59.txt); contract --check 0.
  Area17 (26 W6 files: secrets, real-profile, skills, packages, user device; mp tree c1532c14e5,
  runs/area-mp14-*.log): clean except real-profile, HOST CLASS: 6 in test_tools_browser_real_profile + 1
  export_signins differential. Chromium 1254 (baseline-runtime) segfaults on the second launch of any one
  --user-data-dir on this host today, outside Hermes too: `chrome --headless=new --disable-gpu
  --remote-debugging-port=0 --user-data-dir=D about:blank` twice on one D: run 1 ok, run 2 SIGSEGV. These suites
  last ran in an area run on 12-15 (area10); no log here shows when they last passed. So: the real-profile happy
  path is UNVERIFIED at MP14 on this host; call_once's happy path is covered by test_tools_browser_cdp.py (32
  pass with skills search). Under the crash the export differential still differs only in the error text (ours
  "no answer", main "[Errno 111] Connection refused"). Shuffle x3 (shuffle10: presence x2, cdp x2, prompts, push,
  skill hub; 5e592791e1): see RESUME for seed 33. Head commits after area17 ran alone: presence 21 + sequences,
  cdp_disconnect 3x, cdp + skills search.
  Known differences to say with it: until desktop-v1 ships the presence sender, a locked screen is not seen (a
  reply within active_seconds of typing still reads "at the computer"); a turn run by another Hermes process (a
  gateway's) sees only that process's connections, where main's one gateway saw every transport; per-session
  viewers are not offered to plugins (`present` lists every connection).
  Still open, named: test_rpc_conversation drops-mid-turn KeyError at events[-2] (no "message" key) under load 55
  in area16, not reproduced alone; event not yet named.
  Touches outside plugins: rpc/presence.py + server.py dispatcher (by_hand), tools/browser/cdp.py (Disconnected).

- **MP13 = rw/plugins-v1 29f95e10cd (LANDABLE; recorded 19-12 ~15:20 UTC; contains MP12b e814d38808, which batch 21
  did not take: it landed MP12 2ac6dd1439; merged integration c2d5d582d4 at e6a213bf5c).** Adds:
  (1) d08f7644e1, 33e93c6642: browser vault prompts ping the phone as main's vault.code / vault.save_login ("Input
  needed", main's bodies; a login's password asks no second ping): Secret.purpose/site typed, SDK 1.6
  QuestionOpen.purpose/site. (2) 2bbee04210..dead8090b4, 9e35791a99: presence. RPC `client.activity` (main's wire)
  + per-connection presence by main's connection-level rules (hermes/rpc/presence.py), the turn's client kind,
  `hermes.agent.Attendance` given to run_turn/deliver, SDK 1.6 TurnEnd.client/present/origin and Client; the
  connector marks Desktop replies desktop_active, honours platforms.push quiet_while_active / active_seconds, and
  relabels a delegation's or process notice's reply as main's _present_for_unattributed_turn. (3) 58b072674d
  `hermes -z` says a memory provider's start-up warning on stderr again (cli file logging had swallowed it: the
  left-out memory notice, SPEC 6). (4) 76991b793d tap search test asserts what the parallel read guarantees.
  Checks: checks.sh at 29f95e10cd ALL CLEAN, 0 rows over (runs/checks-29f9.txt; e6a2 too).
  Area16 (84 files, mp tree at e6a213bf5c, runs/area-mp13b-*.log): clean but bubblewrap differential (3 F + 3 E,
  main's side "Tool 'terminal' does not exist": host class) and test_rpc_conversation drops-mid-turn (KeyError on
  events[-2] at load 55; passes alone 3/3 at head: an event-order race in that test, not this slice).
  Head-only commits re-run at 29f95e10cd (runs/head-29f9.log: presence 17, push, push platform, question hooks,
  rpc completions, agent session, mobile connector, follow-up run): all pass.
  Shuffle x3 (shuffle8: presence, prompts, push, activity, follow-up, question surface, connector, question hooks,
  browser vault, left-out; dead8090b4): 0 failed, 0 threads alive, 0 leftover pids.
  Mutations red: replay-input 4/4 (purpose by kind; password pings; vault no purpose; hook drops purpose) + site-only
  m5; replay-presence 9/9 (away/withdraw keep input, empty+can_alert withdraws, send not input, can_alert ignored,
  no id bound (main 09136943b6), threshold ignored, any string is on, tui a computer) + result-origin 2/2.
  Branch coverage connector + rpc/presence.py 84% (was 78%; cov/branch-coverage-connector-29f9.txt).
  What a user can now do: a phone stays quiet (or is marked "at the computer") while they sit at the Desktop, as
  with main, once the Desktop reports presence; already today a reply within 5 min of typing on the Desktop is
  marked so; a browser login prompt reads "Input needed" on the lock screen; a left-out memory provider is named at
  `hermes -z` start-up again.
  Touches outside plugins (owners told): rpc methods/server/assembly/handlers turns/live engine+sessions, new
  rpc/presence.py (desktop-v1.md, core-v1.md), agent/session.py + __init__ (Attendance), agent/oneshot.py
  (core-v1.md), tools/questions/types.py + browser/handlers/vault.py call lines (users.md).

- **MP12b = rw/plugins-v1 e814d38808 (LANDABLE; recorded 19-12 ~12:10 UTC; contains MP11).** = MP12's
  content (below) plus b08bff81eb and e814d38808, after an advisor review found three gaps in MP12:
  (1) the "only device tools" claim was vacuous (tools deferred behind tool search): the follow-up run e2e now
  searches 7 capability words and finds only mobile_*, and a tool_call of terminal is refused; mutation m7 (cron
  run ignores job.toolsets) red (replay-followup/result.txt). (2) the no-origin delivery's comparison with main's
  _standalone_send is back as its own case (o4 red, replay-origin). (3) tool.start fired before scripts/approval:
  moved to main's on_tool_start place (ToolHooks.start(ToolStart), dispatcher, after the guard); m8 red.
  Gateway cron tests assert no /activity post (a cron run is not on the Live Activity).
  Checks: checks.sh at e814d38808 ALL CLEAN but integration's 3 renderer rows (runs/checks-e814.txt).
  Area14: 77 files (every tests/*/test_plugins_*.py, agent session, rpc conversation, REPL prompts, approval gate,
  code mode, cron integration + gateway cron e2e, cron deliver, gateway egress, relay), started 12:07 on the
  clean tree, runs/area-e814-{0,1,2}.log; RESULT: 76 files clean; only test_plugins_bubblewrap_vs_main.py red
  (10 F + 12 teardown E at load 150: main's side "Tool 'terminal' does not exist" / "bwrap probe timed out after 5
  s", teardown = hung `bwrap ... true` probes). Alone at load 38 (area-e814-bwrap-rerun.log) 5 F + 4 E, same
  class; a pair rerun at load 35: root-cwd passes, code+file tools fails on MAIN's side only ("remote sandbox setup
  failed: Command timed out after 10s"; ours answers). Host class as at MP7/MP9; nothing here touches bubblewrap.
  -> MP12b LANDABLE after MP11 (land e814d38808, not 2ac6dd1439).

- **MP12 = rw/plugins-v1 2ac6dd1439: SUPERSEDED by MP12b below before it was checked (do not land 2ac6dd1439) (recorded 19-12 ~11:40 UTC; contains MP11; merged
  integration 25c222ef28 at 45d1535c4b).** Adds: e62babaf8f the follow-up job really runs (e2e through `hermes gateway
  run`: offered only device tools, reads the phone's answer, reaches the relay as "Device update"); b967ec97d2 API 1.6
  `tool.start` (notify observer after tool.before let a call run; main's on_tool_start) and the connector uses it
  instead of the tool.before gate (connector is default-on now); 3c0dc019a5 surface rule test (telegram/discord/""
  never ping; cli/tui/desktop do; with real handlers + stand-in relay); adb8aa5a0b API 1.6 `Outbound.origin`
  (Origin(job_id, session_id)) set by gateway cron Courier via Reply.origin; the push platform links the run's
  conversation and files nothing (failure notice: filed as "cron" delivery, as main); 2ac6dd1439 docs.
  Checks: checks.sh at 2ac6dd1439 ALL CLEAN but integration's 3 renderer rows (runs/checks-2ac6.txt). Area13 (72
  files: every tests/*/test_plugins_*.py + agent session, rpc conversation, REPL prompts, approval gate, code mode,
  cron integration; runs/area-3c0d-*.log, started at 3c0dc019a5): camofox server-down + push-platform failed in the
  run (the latter: I edited/mutated the tree mid-run), both pass alone (area-3c0d-rerun.log); bubblewrap = known
  host class (5 s bwrap probe at load 60). Gateway cron/egress/platform/relay suites pass after adb8aa5a0b.
  Mutations red: replay-origin/result.txt 3/3 (Reply drops origin; failure names the run; copy filed anyway);
  replay-activity m5 (no stream.start), m6 (tool.start before gate); replay-questions m2b (any surface pings).
  Edits outside plugins (told owners): agent/turn.py (stream.start, core-v1.md), gateway/delivery/writes.py +
  gateway/cron_host.py + gateway/types.py (origin, gateway-v1.md 11:10), SDK platform.py/hooks (plugin-api.md).
  What a user can now do: a scheduled job's push opens the run itself in the app (no extra "Push delivery" chat); a
  late phone answer comes back as a Device update that really runs; the Live Activity shows "writing".

- **MP11 = rw/plugins-v1 acee0bc69a, LANDABLE after MP10 (recorded 19-12 ~11:00 UTC; contains MP10).** Adds:
  plugin API 1.6 `stream.start` (StreamStart(session_id), main's on_stream_start: Turn.call fires it before a shown
  model call; previous-API diagnosis maps on_stream_start), and the connector's Live Activity "writing" status from
  it (the last Live Activity gap). Checks: checks.sh at acee0bc69a ALL CLEAN but integration's 3 renderer rows
  (runs/checks-acee.txt). Tests: test_plugins_question_hooks (stream.start once per shown call, 4), agent session,
  rpc conversation, delegation, REPL prompts, mobile activity + prompts differentials: all pass. Mutation: no
  stream.start -> red (replay-activity/result.txt). Full suite: mp14 (queued at MP10 eb0a69b884) is the evidence
  for everything but these two files (agent/turn.py 2 lines, agent/plugin_hooks.py).

- **MP10 = rw/plugins-v1 eb0a69b884, LANDABLE after MP9 (recorded 19-12 10:40 UTC; contains MP9; integration still
  d2b7a2f0f0).** Adds: 0ecfa1e84c the mobile connector's Live Activity (main push/activity.py): the reporter ported
  (pacing, backoff/retry, compression/restart/drop rules, 32 agents, per-install snapshots; its thread owned by the
  activation, stopped at close) and wired from API hooks (model.request begins a watched turn; tool.before/after,
  question.open/close, turn.end/session.end); 79c1c48d3b a one-shot run is not on it (source read once stored; red
  before); eb0a69b884 push differential's relay counts /notify only. Checks: checks.sh at 79c1c48d3b ALL CLEAN but
  integration's 3 renderer rows (runs/checks-79c1.txt; eb0a69b884 is a test-only change). Tests:
  test_plugins_mobile_activity_vs_main.py 10 (8 scenarios on main's reporter under b.sh = ours, post for post; a
  real desktop RPC turn's essentials = main's reporter's for the same moments; a -z run reports nothing). Area12 (17
  files: every mobile test, question hooks, cron seam, agent hooks, rpc conversation, REPL prompts, approval gate,
  left-out, upgraded data; runs/area-79c1-{0,1}.log): only the push differential, fixed by eb0a69b884 (3/3 after).
  Mutations 4/4 red (tmp/plugins-v1/replay-activity/result.txt). Full suite: pending.
  What a user can now do: see the desktop's or terminal's running agent, and when it waits on them, on the iPhone's
  Live Activity, as with main. Known difference: no "writing" status (no hook when a reply starts streaming).

- **MP9 = rw/plugins-v1 68b1757d57, LANDABLE (recorded 19-12 10:20 UTC; contains MP8; integration still d2b7a2f0f0).** Adds: 6c4e6002d4 the mobile
  connector's follow-up reply (main device/continuation.py): a device request still pending after the tool's wait is
  noted, and once the phone answers/refuses/never does (claim + result routes, a deadline timer with backoff owned
  by the activation's `Followups` = plugin.state, cancelled at close) it is handed to the scheduler as main's job
  `hermes-mobile-device-access-<id>` (in 1m, once, deliver push, toolsets [mobile_device], main's prompt with the
  turn's message as the original request); SDK 1.6 `plugin.cron.ensure(...)` / `scheduling_allowed()` (host:
  hermes.plugins.runtime.cron.HostCron through the cronjob tool's create path; FakeCron/FakeJob; FakePlugin.state);
  2d2a9450fe docs; 68b1757d57 guard test. Checks: checks.sh at 68b1757d57 ALL CLEAN but integration's 3 renderer
  rows (runs/checks-68b1.txt). Tests: test_plugins_mobile_vs_main (now also the scheduled job vs main's, main's
  harness registers its push platform as main's loader does), test_plugins_mobile_followup (8),
  test_plugins_cron_seam (2). Mutations 6/6 red (tmp/plugins-v1/replay-followup/result.txt: no defer, no route
  hand-over, no name lookup, no deadline timer, cron-run guard, no-push guard). Area11 (87 files: plugins, cron,
  rpc conversation, hooks, import cost; 3 processes at load 60-85; runs/area-68b1-{0,1,2}.log): only
  test_cron_gateway_bots desktop-note (passes alone) and bubblewrap differential (the 5 s bwrap probe timing out at
  load 70, "bwrap probe timed out after 5 s", fails alone too at that load: host class, see MP7). Full suite: pending
  (two slots busy; mp13 for MP7 still queued).
  What a user can now do: ask "where am I?" while the phone sleeps and get the answer on the phone a minute after it
  wakes, as with main.
  Known difference: the follow-up's push files a separate "Push delivery" conversation (no Outbound.origin; same as
  every `deliver: push` cron job here since MP4).

- **MP8 = rw/plugins-v1 d6b4724c40 (moved 10:40 from d5c30230ce: + 959355b419 terminal/TUI sessions ping too with main's batch shape, d6b4724c40 lint), LANDABLE after MP7 (recorded 19-12 ~09:50; contains MP7 5dd476f121; integration
  still d2b7a2f0f0, nothing to merge).** Adds: c5cbf2d7b6 plugin API 1.6 `question.open` / `question.close` (every
  wait on a person: approval, clarify, secret; the answer never reaches a plugin; = main's on_human_input_* and
  on_session_prompt*; previous-API diagnosis maps those four hooks; refused below api 1.6) and the mobile connector
  pinging the phone for a desktop session's clarify card ("Question", first question + options + multi-select line,
  answer_mode text) and secret prompt ("Secret needed"), nothing for a terminal session's (main's rules);
  d5c30230ce hermes_plugin.hooks imported at module top in agent/plugin_hooks.py (late_import 59 -> 51, below
  baseline 57). Checks: checks.sh at d5c30230ce: ALL CLEAN except integration's 3 renderer rows from `just types`
  (runs/checks-d5c3.txt). Tests: tests/differential/test_plugins_mobile_prompts_vs_main.py 3/3 (vs main's connector),
  tests/integration/test_plugins_question_hooks.py 3/3; neighbours (agent plugin hooks e2e, curator, previous-API,
  mobile push + push platform differentials, mobile connector, skill setup, rpc conversation) all pass. Mutations:
  no question.open from core -> red; any-surface gate -> red (tmp/plugins-v1/replay-questions/result.txt). Full
  suite: pending (mp13 queued for MP7).
  What a user can now do: a desktop user away from the computer gets a phone notification when the agent asks a
  question or needs a key, as with main.
  959355b419 (advisor: main's CLI, TUI and desktop are all `local` gateway viewers asking the clarify batch as one
  request): cli/tui/desktop sessions ping, payload = main's batch preview (question_id + answer_mode text), secret
  prompt redacted; differential: desktop + tui clarify, secret, main's messaging-platform rule (main side only:
  loopback, the only scriptable chat platform, runs its turns as "cli"). Checks at d6b4724c40: slop 0 rose, type
  rows 0, ty/ruff clean (TS untouched since checks-d5c3.txt).
  Known differences: the phone cannot answer a prompt from the notification here (no app connection to the
  gateway's prompt API; same for approvals since M2a); browser-vault prompts (login, password, one-time code) ask
  through Secret, so they ping "Secret needed" with their description where main sends "Input needed" lines
  (vault.code / vault.save_login): Secret carries no purpose to tell them apart.

- **MP7 = rw/plugins-v1 5dd476f121, LANDABLE (area10 classified 19-12 08:50: all pass alone on a quiet host, slash-confirm = cli-v1's flake; full suite mp13 queued 08:49, pending per LEAD-1215 item 1; checks.sh with just types 19-12: only integration's 3 renderer rows, runs/checks-5dd4-types.txt)** (frozen 03:55 in wt2/plugins-v1-mp, branch rw/plugins-v1-mp7; integration
  d2b7a2f0f0 merged clean; `just install` + `just tui build` 0). SUPERSEDES MP6: do NOT land 2ce02e82e0 alone (its
  `--source github` read 29 taps one after another with no deadline: 33 s cold at load 150). = MP6 + 9aa6a0170d
  (connector bridge differential) + 498bd5342f (official optional skills on live main; official asked first by
  name) + 14a415f099/4a442b862a (taps read at once within main's 30 s, every failure remembered; main's
  official_optional_dirs.json format). checks.sh ALL CLEAN at 5dd476f121 (runs/checks-head.txt). PENDING: area10
  (134 files: runs/area-5dd4-{0,1,2}.log, marker runs/area-5dd4.done). Full suite: pending per LEAD-1215 item 1
  (not queued: the host is at load 120-210 and two slots are busy). Then record and tell W0.
  Bubblewrap classification (for MP6 and MP7): every failure is the 5 s bwrap probe timing out on either side (our
  port's "probe timed out after 5 s" in 2 diffs, main's missing `terminal` in 4, main exit 2 once); the probe takes
  0.00 s when the host is quiet; teardown leftovers are probe processes. Host, not this branch.

- **(superseded by MP7 at 03:55: do not land alone) MP6 = rw/plugins-v1 2ce02e82e0 (recorded 03:30 UTC 15-12; branch rw/plugins-v1-mp6 in wt2/plugins-v1-mp;
  integration e9b9db51cf merged clean as 55f75938a4; `just install` + `just tui build` 0).** = MP5 a97cb88c9d +
  2770e3b881 (skills.sh/GitHub identifiers the index lists install from the index's folder, main 76019320fb
  f8d479b69b b6058d755b d2c05341fc 429f966018) + 7c2eee0941 (`--source github` = main's GitHub taps, `--source
  hermes-index` searches the index) + 2ce02e82e0 (typed IndexEntry) + bada54c049 (real-profile platform
  differential) + 7abca6da79 (left-out memory data survives; Codex app-server REASONS row). Checks: checks.sh ALL
  CLEAN at 2ce02e82e0 (runs/checks-head.txt). Area9 (133 files, 3 processes, load 100-130; runs/area-2ce0-*.log):
  shards 0 and 2 clean; shard 1 only bubblewrap differential (8 F + 4 teardown E: main's side lost `terminal` when
  its 5 s bwrap probe timed out, the leftovers named are those probe processes) and core_redact linearity x3.
  Rerun alone at load 150-210 failed more of the same (everything timing-bound fails at that load); this branch's
  diff against integration touches no bubblewrap, exec or redact file (skills, secrets, rpc sessions/turns/skill_hub
  handlers, tests only), and W0 batch 17 saw the same classes. Full suite PENDING (LEAD-1215 item 1: mp12 queued
  02:12, no slot in 65 min, waiter stopped 03:17); the integration batch run is the evidence. Proof: index-install
  replays 5/5, search replays 5/5, branch coverage device 87 / real-profile 78, shuffle5 3x0 failed 0 leaks.
  What a user can now do: install a skills.sh skill the index resolved and get that folder, not a same-named
  decoy; `hermes skills search --source github` finds the curated GitHub taps' skills as main does; the desktop's
  hermes-index filter lists the index. Known differences: `skills update` of a skills.sh install still looks the
  skill up by name (main's update does too).

- **MP5 = rw/plugins-v1 a97cb88c9d, LANDABLE (recorded 01:35 UTC 15-12; branch rw/plugins-v1-mp5 in
  wt2/plugins-v1-mp; base integration b7ff34b396, already merged).** Checks: checks.sh ALL CLEAN (runs/checks-a97c.txt).
  Area8 (131 files, 3 processes, load 78-85; runs/area-a97c-{0,1,2}.log): shard 0 clean; 3 failed + 1 teardown
  error, each passes alone at this tree with main configured: bubblewrap socket/fifo differential (MAIN's side lost
  `terminal`: main's plugin probe `bwrap --unshare-user --ro-bind / / true` has a 5 s timeout (official-plugins
  bubblewrap/sandbox.py:1154) and timed out at load 80; the teardown error names those two probe processes; batch 17
  saw the same class), REPL [slash-confirm] (load; W0 batch 17 same), core_redact linearity sk_nl
  (6.17 < 6 at load; passes alone). Full suite PENDING (LEAD-1215 item 1: mp11 queued 00:26, no slot in 50 min,
  waiter stopped 01:20); the integration batch full run is the evidence. Plain-speech: `hermes skills search` and
  `browse` answer as main's (index, registries, --source, short names), `hermes secrets` prompts masked at a
  terminal with Ctrl-C clean, deleted sessions release their device route. Known differences to say with it: a
  skills.sh search row installs by folder discovery in its repo, not the index's resolved_github_id (two same-named
  folders in one repo: the other could install; fixing for MP6); `--source github` searches index rows + taps, not
  main's GitHub API; optional skills present only on live main are not listed; RPC SkillOffer has no `trust` field;
  a session pruned by the maintenance process keeps its device route until the RPC server exits (sends refused).
- (detail of MP5) **MP5 CANDIDATE MOVED to rw/plugins-v1 a97cb88c9d** (00:50; branch rw/plugins-v1-mp5 in wt2/plugins-v1-mp; do
  NOT land ec05a61745: it capped browse at 50 index rows). = the ec05a61745 entry below + ba4b381bff (provider filter
  before the cut, main e75b5a2d38/5457c48df2), 51ab16054d (browse takes main's _BROWSE_LIMITS / RPC listing
  _BROWSE_API_LIMITS, browse sorted as main's _rank_and_page), 6d7769d643 (installed flag matches any identifier
  spelling: main f73b3147f3/82d7e2dba7), a97cb88c9d (slop). checks.sh at a97cb88c9d ALL CLEAN
  (runs/checks-a97c.txt). PENDING: area8 (131 files = area6 + area7, detached: runs/area-a97c-{0,1,2}.log, done
  marker runs/area-a97c.done) and full run mp11 (queued detached 00:50: runs/mp11.txt, results runs/mp11). Record
  MP5 as landable when both are classified; tell W0.
- (superseded) **MP5 = rw/plugins-v1 ec05a61745** (frozen in wt2/plugins-v1-mp, branch rw/plugins-v1-mp5; = MP4 + integration
  b7ff34b396 merged (ebc2d31375, clean; contract/tern --check 0)). Adds: device route released on sessions.delete /
  session.prune (17bd219382) and not re-taken by a late send (2f1192ce5f); secrets: main's unknown-source warning
  (17c2936604), tokens typed at a terminal masked with `*` + Ctrl-C exits 130 with nothing written (0c370a03d8),
  REASONS rows (dffcee6ea3); skills search at main's semantics: index hit (78bfd3d246), registry fallback and
  --source registries (64088c8f81, new hub_search.py), short-name resolution for install/inspect (293bea452f), type
  counts (6d26eae9a3); tests: report --version leak (59e8cb87d2), TTY re-ask race (386fadb952), pty harness resets
  SIGINT (ec05a61745). Checks at ec05a61745: checks.sh ALL CLEAN (runs/checks-ec05.txt). Area: area-mp5 (113
  files at 78bf; every finding fixed in the commits above) + area-ec05 (25 files: changed tests + every repl_pty
  user): only test_services_fallback_vs_main (main's dependency lock + background installer under load 60-100;
  14/14 alone) and REPL ctrl-c-streaming (3/3 alone, also from a background job). Skills proof: replays 6/6,
  branch 86%, shuffle x3 0 failed / 0 threads / 0 pids. Full run mp10 QUEUED (runs/mp10.txt).
- **MP4 = rw/plugins-v1 b9b31b4439** (frozen in wt2/plugins-v1-mp on branch rw/plugins-v1-mp4; integration
  afaa4c6fb6 merged, contract regenerated, tern rebuilt). Everything since 3428f40243 that mp3 listed below, plus:
  device dispatcher injected (3bec9e5aff) + fail-closed routing (14640aef29), `hermes secrets` complete (start-up
  report 98fc49285d/4179908a05, status/sync/token/install/setup, endpoint validation f031cda1b9, Bitwarden outages:
  429 retry, last-good fallback, sealed cache 3c0e2911e5/b2f3e85101, main's `command` source b48f39d613), the
  connector's `push` platform (317a774864) and its wheel data-files (62a65a6c62), late_import/bare_time (3e8e960c9e),
  own_store facts copy (68eb942fb5). Checks at b9b31b4439: checks.sh ALL CLEAN (runs/checks-b9b3.txt: ty, ruff,
  boundaries, patterns, slop 0 rose, type rows 0, just typecheck/lint/fmt-check 0). Area 108 files in 3 processes
  at load 60 (runs/area-b9b3-{0,1,2}.log): 0 failures except tests/property/test_core_redact.py
  test_cost_is_linear_on_repetitions (esc, pw_space; alone: sk_dot) = load (W0 run 13 has the same class; not
  this branch's code) and test_cli_repl_vs_main[secret] (the token reading depends on the checkout path's length:
  W0 14:55, cli-v1's; passes in the main checkout). Secrets proof: replays 8/8 red, branch coverage 79%, shuffle3 0 failed / 0 leaks.
  Full suite: NOT RUN (host sync(2) hang; integration.md 20:5x); to queue when W0's restore fix lands.
  Known differences to say with it: a `deliver: push` cron run files a separate "Push delivery" conversation;
  main's encrypted-cache key derivation matches (its file opens here).
- **Superseded (never landed): rw/plugins-v1-mp3 at c0a37acdcd (wt2/plugins-v1-mp, frozen; = 7ba411d793 + lazy device dispatcher):**
  everything since 3428f40243 landed: mobile app connector M1+M2a, bots seam (message_agent files: the bots worker
  continues them), real-profile browsing + `hermes browser`, secret sources (Bitwarden/1Password after .env) with
  their values masked in every tool result / process notice / served-profile session (ab7092c906, 7b980ded01,
  604563d790, 7ba411d793) and machine tokens never reaching a child (be9c27f710, 6887dd021e), user-device execution
  agent half (harness 50: 1e458d27e3..384c904fdb, c881b6df04), Market art + included-port category (065124f2d5),
  `browser.real_profile` RPC (b73e95921c), migrate help for the left-out importers (4d07af6874), left-out plugins
  refused over RPC (1450e0f381); integration 57533b934e merged (0b0e17b86e).
  checks.sh at 1450e0f381: all clean (runs/checks-1450.txt; 7ba411d793 touches only hermes.secrets + a test).
  Targeted suites green per commit (device 21, secrets differential 11, served-session 4, rpc plugins + contract,
  cli table migrate rows, child_env property). Differences from main to list with MP4: a `deliver: push` cron run
  files a separate "Push delivery" conversation where main's in-gateway send links the run (needs Outbound.origin,
  asked of plugin-api); `hermes secrets` interactive prompts unproven; Bitwarden encrypted last-good cache and 429
  retry not built.
- **LANDED (integration 3428f40243, at 15a6393f73; land2 run cancelled when the lead landed it):** rw/plugins-v1-r3 cbb242f38e
  (wt2/plugins-v1-mp, frozen until land2 ends) = rw/plugins-v1-land 20f7811436 + R3 owner objects d5cc5b37b4
  (plugins/tools module_state rows 0) + integration 70dbfef6fe (abf867a9e9) + 9cef047874 (late import hoisted)
  + b33192c731 (REPL differential owns its runtime store: start-modern green, red on 70dbfef6fe) + 15a6393f73
  (skill_manage TS05 precondition) + cbb242f38e (requirements fixture pins psutil, not PyYAML).
  checks.sh at b33192c731: ty clean, ruff/boundaries/patterns clean, slop 0 rose, type rows 0, just
  typecheck/lint/fmt-check 0 (runs/checks-r3m.txt). Area suites (plugins, skills, browser, computer use, core
  tools surface, cli migrate; 357): 354 passed + 3 setup errors fixed by cbb242f38e (3/3 pass after)
  (runs/area-r3m.log). REPL differential file: 43/44, the one failure (slash-confirm) fails on 70dbfef6fe too
  (runs/slash-confirm.txt). land1 classified above. Full suite: runs/land2.txt.
- **Candidate (pending full run land1):** rw/plugins-v1-land 20f7811436 = f96e83a019 (R1 data folder/chromium/
  core-era keys/session.end, R2 left-out + REASONS, R4 own stores, lsp, migrate) + ad25c81f10 (stock surface
  test owns its store) + integration 617b7e9216 + a lint line. checks.sh: ty 2, ruff/boundaries/patterns clean,
  slop/type rows only the base's (kanban module_string, plugins/tools module_state, rpc optional_bag 29>6,
  tests.integration ruff back to 4) (runs/checks-land.txt). Area suites at f96e83a019: all pass
  (runs/area-f96e83a019.txt). Full suite: runs/land1.txt (--timeout 14400; host load ~100).
- **Next (on rw/plugins-v1 367ef31ce6, integration merged):** R3 owner objects (1e5248823e: module_state back to
  0), mobile connector M1+M2a (needs rw/gateway-v1-routes 55b7adf4f7 landed first), API 1.6 profiles/silent_runs,
  roster + Bot Chat section + message_agent decisions gated on a BotDoor, REPL/chat -q memory notice (-Q clean),
  session.end finish guard, push flush. checks.sh after the merge: ty 2, boundaries clean, slop/type rows = base.

- **69c050dad8** (rw/plugins-v1; integration 000d923813 merged in 3d407e5e46). Contains: every session's tools see
  the install's optional packages (bdfa718623, the NoProvisioner fix, with tests/e2e/test_tools_packages.py);
  plugin Python dependencies in per-plugin side environments with main's consent (23fc6d08f5, 74c291c331);
  bundled disk-cleanup and security-guidance + API 1.4 Plugin.home (410d93ed4f); previous-API plugin diagnosis
  (1f3f717438); skills hub well-known, ClawHub, LobeHub, browse.sh and `skills publish` (0a14d17fa0, 81d13b159a);
  merge repairs 83ef616303, 63f50f0bac, 69c050dad8.
  Checks: checks.sh at 69c050dad8 and again at e56953e1f4: ty 14 (base 15), ruff/boundaries/patterns clean, just
  typecheck/lint/fmt-check 0; slop and type rows only the base's (kanban/slash module_string, plugins/tools
  module_state, rpc optional_bag 29>6) (tmp/plugins-v1/runs/checks-head.txt).
  Full Python suite at 69c050dad8: 7871 passed, 28 failed, all 28 base or load (tmp/plugins-v1/runs/mp3-classified.md).
  Area suites (plugins, pm, skills, migrate; 269 tests) pass at 63f50f0bac (runs/merged1.txt).
- After it, verified by area suites and 3 shuffled runs only (next full run pending): byterover port 7428443ff2,
  unbound backend families refused b2b2fa0366, disk-cleanup command tests e56953e1f4.

## Resume 2026-12-13 after the power cut (order of work)
Merge point 69c050dad8 landed. Merged integration 9442ebf908 into rw/plugins-v1 (989fca54cf). mp4 full run at
e56953e1f4: 36 failed, 7878 passed (runs/mp4.txt): browser_exec/vault/computer_use (store, item R4), setup_vs_main,
kanban, slop/type rows and load flakes; none in code this branch touched (classify at the next merge point).
- [x] R1 answer "From ports" (answers in plans/ports.md "From plugins"): main's plugin-data folder opened in place
      + program("chromium") (b877ac0168, tests/e2e/test_plugins_upgraded_data.py); `google_meet` alias
      (c0e835a625, 4b3c290c17); session.end at real ends only (3b938618f8, 4b3c290c17,
      tests/integration/test_plugins_session_end.py). mcp-serve/langfuse: not built (left out).
      Open: google-meet 2 (prepare an enabled port's pins at start: built, taken back out until a port with pins
      exists to test it, needs main's once+backoff record); Desktop half -> R10; settings choices / surface
      platform -> API 1.6.
- [x] R2b (users' 19:50 note): the REPL and `chat -q` now show the memory-provider notice (left-out sentence or
      main's unavailable warning): app.py `_render`, single.py `_drain` (stdout before the reply, as main).
      Test: test_plugins_left_out.py::test_chat_q_prints_the_memory_notice_before_the_reply.
- [x] R2 graceful degradation (c0e835a625, 4b3c290c17; tests/e2e/test_plugins_left_out.py, one case per item):
      left-out plugins listed `not in this version`, start-up notice once per profile, install/enable refuse,
      memory providers fall back with the notice, `hermes migrate <agent>`, `hermes lsp`. REASONS rows added.
      Not done: `hermes migrate` help text still says "installed from the plugin catalog when missing" (contract
      text; needs an intended file). wt2/plugins-v1-lsp's dependency change is saved as 41818bbe0a on rw/plugins-v1-lsp (worktree clean).
- [x] R3 slop module_state rows: done 1e5248823e (landed in 3428f40243; see the R3 entry below).
- [x] R4 browser/computer-use tests own their runtime store: done 3d70d8e1a9 (see below).
- [~] R5 M1 done (adfa88ea9c..2e1f785c25, merges rw/gateway-v1-routes 55b7adf4f7 so it lands after the gateway's
      MP): port plugins/hermes-mobile-app-connector (pairing, bridge, 16 tools, 9 routes), API 1.6 Plugin.profiles
      + Sessions.silent_runs. Proof: tests/differential/test_plugins_mobile_vs_main.py (33-step scripted phone,
      main's FastAPI routers under b.sh vs the real gateway + hermes -z: equal; red on one changed message),
      tests/integration/test_plugins_mobile_connector.py. M2a done (a7072fb605): reply + approval notifications
      through the relay (tests/differential/test_plugins_mobile_push_vs_main.py, sealed previews equal to main's).
      Open (M2b): the `push` platform (`deliver: push`), clarify/sudo/secret prompts (need human-input hooks),
      cron deliveries (need the job's delivery platforms), desktop-presence quieting (viewer facts), Live
      Activity snapshots (push/activity.py), the follow-up cron reply after a device result (continuation.py,
      needs a cron-create API), legacy hermes-mobile-push stand-aside (legacy.py).
- [x] R5 mobile app connector on gateway `[[http]]`: M1 + M2a landed (3428f40243); push platform 317a774864 in MP4.
      Source: _refs/repos/hermes-official-plugins@b108680 hermes-mobile-app-connector 2.0.3 (= what the fixture
      homes and baseline-home have installed; 3/3 fixture homes install+enable it). 4.8k lines: dashboard routes
      (openapi.yaml is the contract: /pair GET/POST/DELETE, /setup, /sessions/silent, /devices/{id}, .../pending,
      .../results/{request_id}, /requests/{request_id}; errors {"detail"}), device bridge (SQLite queue under
      plugin-data/hermes-mobile-device-access, legacy name: reach through plugin.home), 16 mobile_* tools
      (toolset mobile_device, async, check_fn has_paired_device), push platform `push` (send-only, deliver: push),
      hooks (approval req/resp, model.request, turn reply, tool start/pre/post, stream start, human input
      request/resolved, session prompt/settled), relay deliveries + AES-GCM previews (cryptography>=50,<51) + Live
      Activity snapshots, continuation (a device result schedules one cron reply). Plan: copy the domain modules
      (push/pairing, privacy, device/bridge, continuation) into plugins/hermes-mobile-app-connector as a port,
      replace the Hermes layer with API 1.5 bindings; M1 = routes + bridge + tools (differential: main's FastAPI
      routers driven by TestClient under b.sh vs the gateway listener, scripted phone); M2 = push platform +
      hooks + relay (stand-in relay). Merge rw/gateway-v1-routes 55b7adf4f7 for `[[http]]` (land after gateway MP).
- [x] R4 browser/computer-use tests own their store (3d70d8e1a9, tests/integration/own_store.py): 28 pass alone;
      one computer_use capture failed once with "window ... is stale" (cua-driver timing), passed on rerun.
- [x] R3 done on rw/plugins-v1 as 1e5248823e: owner objects (_Claims, _Profiles, _Displays; one instance each,
      the runtime/shared.py pattern), module_state rows back to 0; 108 tests pass (runs/r3.txt). To land: cherry-pick
      onto rw/plugins-v1-land after land1, area suites, own small merge point. (Earlier note kept below.)
- R3 earlier note: the 2+5 module_state rows are process-wide rendezvous (one memory-provider claim
  per provider object across profiles; one Chromium per user-data dir; one virtual display per profile). An owner
  object means threading a process-level registry from the surface (Session/engine) through ToolContext and
  Plugins; renaming the dict into a class attribute would only hide it. Proposed: `hermes.tools.ProcessResources`
  (browser profiles, displays) built once by each surface's assembly and passed in ToolContext; memory claims on
  `Plugins` keyed by provider object, with ports/bundled (shared module across profiles) refused by owner.
- [moved] R6 Bot Mode message_agent: owned by bots since 2026-12-14 (plans/bots.md); history: Offered in a Bot Chat, answers "not sent" without a live owner (e04e47a4a1,
      tests/e2e/test_message_agent_offered.py). Done: roster + Bot Chat prompt section equal to main's (7bf8afd6ff, 8568b2f27f;
      tests/differential/test_tools_bot_roster_vs_main.py, tests/e2e/test_bot_chat_prompt.py); the tool's decision
      layer equal to main's refusals/routing/signature (d5b0d78d69, test_tools_message_agent_vs_main.py). Asked the gateway
      worker (plans/gateway-v1.md "From plugins ~19:30") how delivery reaches other profiles' Bot Chats in the
      gateway process. Next: the tool spec gated to Bot Chat (SurfaceContext.bot_chat), the handler (envelope,
      16000 cap, fan-out <= 8, local name resolution with aliases and ambiguity), turn author envelopes + chain
      gate, transports, receipts. Not yet: capability epoch line + rebuild. main: tools/message_agent_tool.py (231), bots/dm_delivery (927: local transport =
      background `hermes -p <name> chat --in ~ -c "Bot Chat" --create-if-missing -Q --query-file`, peer =
      `hermes peer dm`, relay = other Desktop machines), dm_chain + agent/bot_chain (hop cap from
      gateway.bot_loop_guard.max_hops, identical-ask dedupe, reply-to-bot goes notify-only `[no reply needed]`),
      dm_coordination (fan-out <= 8, cancel own delivery_id), delivery_status (receipts), dm_outcome,
      roster_probe (Bot-Mode-managed = any profile with `bots` meta; roster, @handles, display names; the
      "## Messaging other agents" protocol section in the Bot Chat system prompt + capability epoch).
      Rewrite has: gateway/bots/botchat (Bot Chat door via rpc turn.send, idempotent DeliveryId), store.bot_chat,
      `hermes chat -c/--create-if-missing/-Q/--query-file`, `hermes peer` table, gateway/api/sessions (peer dm
      receiver). Missing: roster/protocol section, the tool and its gate, transports, chain gate, receipts.
      Slices: (1) roster + gate + tool + local transport + chain gate, differential vs main on generated
      two-profile installs; (2) fan-out, cancel, receipts/outcome; (3) peer transport; (4) relay (desktop worker). R7 user-device execution (asked the desktop worker to take the Desktop half, plans/desktop-v1.md ~19:45). R8 real-profile browsing. R9 secrets (with users).
- [moved] R10 (plugin-api G6, lead 19:10) Desktop half of agent plugins (desktop plugin SDK: page loading, tool-media renderer, ctx.rpc, events,
      host actions), agreed with the desktop worker.

## Checklist

### 1. Package provisioner in every session (S, broad) -- done bdfa718623
- [x] One provisioner factory (`hermes.tools.packages.for_home`), the session default; voice/setup sites use it.
- [x] modal 1.6.2, daytona 0.225.0, vercel 0.7.2 declared opt-in at main's pins.
- [x] tts-premium / mistral extras: not needed, the rewrite reaches ElevenLabs and Mistral over REST
      (tools/media/stt/cloud.py:256, tts/voices.py:85). neutts: main pins it `python_version < '3.14'` and the
      runtime is 3.14, so it can never install here; not declared (would bloat uv.lock with torch for nothing).
- [x] `contract.sdk()`: typed Provisioner, import first, install only on ImportError.
- [x] tests/e2e/test_tools_packages.py: hermes -z and the RPC server see an installed extra (red on old default).

### 2. Plugins
- [moved] (plugin-api, API 1.6, lead 19:10) API 1 extensions the ports need (hooks, provider kinds image/video/web/TTS/STT, ...)
- [x] `[[backend]]` web_search, image, speech: refused with the reason (b2b2fa0366; tests/e2e/test_plugins_backends.py).
      Binding them (plugin image/web/TTS providers) is part of 'API 1 extensions the ports need'.
- [x] plugin Python dependency install: per-plugin pm side env, constraints = Hermes' versions, main's consent
      (23fc6d08f5, 74c291c331; tests/e2e/test_plugins_requirements.py)
- [x] catalog installs what it can: a catalog name with a shipped port installs the port offline (ops.resolve,
      existing); a catalog entry whose pinned tree has plugin.toml installs; previous-API trees are refused with
      the doctor hint (1f3f717438). Each new port (byterover) widens it.
- [x] old-API plugin diagnosis with migration message (1f3f717438; tests/e2e/test_plugins_previous_api.py)
- [x] disk-cleanup, security-guidance bundled, listed in every profile, opt-in (410d93ed4f;
      tests/differential/test_plugins_bundled_vs_main.py; replays 17d55a2032 3b6b0e24e4 33f3d96b99 b3946bb032
      0631710ae4 all red). API 1.4 `Plugin.home`.
- [moved] (ports workflow + plugin-api; default-plugin install: plugin-api, 22:40) ports: 25 official, 4 default (google, mobile connector, qqbot, weixin), 8 memory providers
  - [x] byterover (7428443ff2; tests/differential/test_plugins_byterover_vs_main.py): a port in plugins/<id>
        serves homes main already moved onto the catalog plugin, so no migration code is needed for them.
  - [left out] retaindb, supermemory, mem0, hindsight, openviking, holographic, honcho (operator 13:50; fallback + notice proven in test_plugins_left_out.py)

### 3. Missing tools and features
- [left out] LSP post-write diagnostics tier + 6 `hermes lsp` commands (operator 13:20; REASONS row; tests/e2e/test_plugins_left_out.py lsp cases). The earlier helper left only a design and a
      behaviour list in `plans/plugins-v1-lsp.md` (pygls 3.0.0 + json5 0.17.3 added to pyproject in worktree
      `wt2/plugins-v1-lsp`, uncommitted); no code. Build it here from that list.
- [moved] Bot Mode `message_agent`: the bots worker's (plans/bots.md)
- [x] user-device execution (`device="user"`), agent half: 1e458d27e3..384c904fdb, 3bec9e5aff, 17bd219382 (route release); the Desktop executor + desktop E2E are desktop-v1's. Earlier survey: Survey of main (2026-12-14): tools/user_device/ (672 lines:
      descriptor fingerprint + build scope, the per-agent `device` enum property on terminal/read_file/write_file/
      patch/search_files (+computer_use when the app found cua-driver), routes/GrantBook (session grant with TTL,
      kept grants for background processes, CallGrant re-authorize once on 4403), dispatch (strip `device`, refuse
      without a route / withdrawn / not connected with main's three sentences, `device.authorize` with summary +
      detail (1,000,000-char cap), run the same handler under the device task key `user-device:<id>:<task>`,
      release a once-grant unless a background process stayed), paths (Git Bash `/c/...`, `~` from the descriptor)),
      agent/user_device_prompt.py ("## User's computer" block, stored-prompt match), gateway/user_device_bridge.py
      (226: sticky per-session route from `client.capabilities {device}`, off_profiles/connection_id, withdraw on
      Off, every request names the owning profile, only the declaring transport may answer), terminal_backends/
      device.py (158: `device.exec` with grant, 126 + "[the user's computer did not run this" prefix, cancel,
      chunked base64 fetch). Wire: server->client requests device.authorize/exec/cancel/release.
      GAP in the rewrite: its RPC has no server->client request; prompts travel as QuestionOpened events answered
      by `turn.respond`, so device.* needs either a request channel on the wire (rpc owner) or a question-shaped
      design; and the Desktop executor half is unclaimed (asked desktop-v1 2026-12-13 ~19:45, no answer). Next
      step when picked up: the agent half against a scripted client playing the Desktop (differential with main's
      tui_gateway driven by the same script), after the wire shape is agreed with the rpc/desktop owners.
- [x] real-profile browsing (2d5591f485) + `hermes browser close-profile`/`export-signins` (f72b5565b0) on
      rw/plugins-v1. Proof: tests/integration/test_tools_browser_real_profile.py (6), differential
      tests/differential/test_tools_browser_real_profile_vs_main.py (9, main under b.sh on the same machine
      fixture). Replays of main's fixes, all red (tmp/plugins-v1/replay-rp/result.txt): a50b41f843 (source identity
      in Local State), 0f7981b8a1 (#96729 owner-only), 80f4f989d3 (fallback to a fresh browser), 6e854595e2
      (consent-off cleanup), #95549 (channels before stable), pin fails closed. Open: the Desktop Settings row
      (stub) needs main's real_browser_profile_blocker on an RPC method (asked desktop-v1 23:20); macOS/Windows
      default detection is ported but only Linux is exercised here.
- [x] (complete since MP4/MP5: 16 `hermes secrets` commands, start-up report, outages, `command` source, TTY prompts; proof replays 8/8, 79%, shuffle3) 1Password/Bitwarden secret sources (history below): new package
      `hermes.secrets` (layer 2, boundaries.toml; owner plugins): main's apply_all precedence (preserve_existing >
      override_existing > mapped > bulk, first claim wins with a conflict line, bootstrap token and launch-only
      keys protected, FOO_<PROFILE> alias), Bitwarden through the one `bws` runner (moved to
      hermes.secrets.bitwarden; tools/exec/egress/bitwarden.py is now a thin EgressError wrapper; sideways edge
      tools -> secrets), 1Password `op read -- ref` per name, memory + home cache files bws_cache.json /
      op_cache.json with the TTL. Applied after `.env` in agent/setup.py (config re-read when a source set a
      variable: config.yaml may name it), gateway/process/serve.profile_environ, cli config/effective.environment,
      rpc/acp/sessions. Config keys secrets.sources/preserve_existing/profile_alias added as UNSEEDED (views
      regenerated). Proof: tests/differential/test_tools_secrets_vs_main.py (8 cases, chat -q under b.sh and here
      with stand-in bws/op; mutations of mapped-over-bulk and preserve_existing go red). NOT done: main's
      per-source wall-clock budget thread (subprocess timeouts bound it instead), encrypted cache
      (secrets.bitwarden.encrypted_cache), the `command` source, plugin-registered sources, the 16 `hermes
      secrets ...` commands (setup/status/token/sync/...), the child-env scrub of bootstrap tokens. Proposal
      written to users.md/core-v1.md (~00:10).
- [x] skills hub: well-known (0a14d17fa0), ClawHub, LobeHub, browse.sh fetch + index rows routed to them, and
      `skills publish --to github` (main's fork/branch/upload/PR; ClawHub = website). Differential tests:
      test_skills_well_known_vs_main (5), test_skills_registries_vs_main (7), test_skills_publish_vs_main (3);
      e2e test_skills_publish (6). Replay: ClawHub `?owner=` for an ambiguous slug (#104117) red when removed.
      Since done: registry fan-out on an index miss and --source registries (MP5), short names, index-directed
      install (MP6), GitHub taps search, live official optional skills (MP7). Left: `skills update` of a skills.sh
      install looks the skill up by name (main's update does too).

### 4. Proof per area (replays x5, branch coverage vs 75%, 3 shuffled runs)
- Replays: disk-cleanup 5/5 red (17d55a2032 3b6b0e24e4 33f3d96b99 b3946bb032 0631710ae4); ClawHub #104117 red.
- Branch coverage of this branch's new modules under their tests (b2b2fa0366, before e56953e1f4's disk-cleanup
  tests): 75% total; requirements 85, previous 90, hub_registries 81, publish 75, security-guidance 91, disk-cleanup
  hooks 81 / library 58 (then covered by tests/integration/test_plugins_disk_cleanup.py), byterover 75.
  Report: tmp/plugins-v1/cov/branch-coverage-b2b2fa0366.txt; runner tmp/plugins-v1/cov/cov.sh.
- Shuffled single-process runs x3 at e56953e1f4 (13 files, 67 tests, audit shuffle plugin, seeds 11/22/33): all pass,
  0 threads alive at session end, no process left naming the run folder (tmp/plugins-v1/runs/shuffle/summary.txt).

## R6 message_agent: design for the next slices (written 2026-12-13 ~20:10)
main's pieces and where they go here (owner in brackets when not mine):
1. Gate: the tool only in a Bot Chat session on a Bot Mode install. Append the spec after the surface build, as
   `Memory.with_tools` does (agent/setup.py `surface`), when `_bot_mode(setup, session_id)` is non-empty; the
   handler re-checks (title via hermes.store, `Roster.managed`). Schema = main's message_agent_tool_schema()
   (capture it under b.sh like tmp/plugins-v1/scripts/mobile_schemas.py did; FAN_OUT_MAX 8).
2. Handler (hermes/tools/bots/message.py): cancel branch; message required; envelope (message, then
   "Constraints:"/"Reply needed:" lines); 16000-char cap; split_targets (dedupe by destination, a friendly name
   with a comma resolves whole); _resolve_local_name (handle -> folder id, exact folder id, alias forms; ambiguous
   = None); peer targets `<peer>/<agent>` or a bare registered peer (ambiguous with a local claim refused);
   self-message refused; "@x messaged you this turn" rule; signature "Message from 🤖 <display> (@<handle>): "
   + `[no reply needed] ` when expects_reply is false; errors carry `reason` (bots/failure_reasons.py
   classify_agent_error) and `teammates`/`peers` lists.
3. Author envelope + chain gate (agent/bot_chain.py, agent/turn_author.py): a turn started by a delivery carries
   author {id: bot:<profile>, name, is_bot, hops}; hop cap gateway.bot_loop_guard.max_hops, identical ask in one
   chain refused, a message to the bot that started this turn goes notify-only. Needs the receiving turn to know
   its author: the delivery door must pass it (gateway worker, asked in plans/gateway-v1.md ~19:30).
4. Transports: main admits a LOCAL message only through the target's live owner (its gateway's profile authority);
   with none it answers "canonical Bot Chat target is unavailable ... NOT sent; safe to resend" (verified under
   b.sh; implemented as `no_owner`, d5b0d78d69). So: in the gateway, the BotDoor capability (botchat.admit on the
   target profile, DeliveryId idempotent, a waiting runner/notice carrying the reply back as the sender's wake)
   [gateway: answer pending]; outside it, `no_owner` unless a gateway serves the target (then dial it: the RPC
   listener of that gateway); peers via
   `hermes -p <me> peer dm <target>` with the DM on stdin. Ack JSON = main's (status queued, delivery_id, to,
   reply_delivery notification|poll, detail, process_id, queued_at).
5. Receipts/outcome (bots/delivery_status.py, dm_outcome.py) and the Desktop relay (bots/relay.py) last; the relay
   needs the desktop worker.
Proof plan: differential on generated two-profile installs (main's tool via b.sh with its fallback runner vs ours),
for the ack, the teammate's Bot Chat row (prefixed text) and the sender's wake text.

## Needs the operator
- (19-12 13:58, for the lead) Is the phone app's own chat connection in v1.0? main's iPhone app answers an approval
  or a question from its notification over main's gateway connection (approval.respond / clarify.respond on the
  dashboard's authenticated socket; the connector's openapi has no answer route). The rewrite serves the
  connector's REST routes (pairing, device queue) but not main's chat protocol for the app, so a phone can be told
  of a prompt (ids equal to main's) but cannot answer it. The dashboard is out of scope; the app's chat looked to be
  part of it. Not built; nothing in the connector changes either way.
- (resolved: operator 2026-12-13 13:00, pairing in v1.0, routes on the gateway listener; built M1/M2a/push) hermes-mobile-app-connector (a default plugin, present in 14 of 14 fixture homes): the phone pairs and polls
  through the dashboard's REST routes (`/api/plugins/hermes-mobile-app-connector/pair`, `/devices/...`,
  dashboard/*.py in the plugin). The rewrite serves no dashboard REST (the web dashboard is out of scope), so
  there is nothing for the mobile app to reach. Decide: serve the plugin REST routes (from `hermes serve` or the
  gateway listener) for the mobile app, or drop mobile pairing from v1.0. The port is blocked until then.

## Sizes found (to plan the rest)
- 8 memory providers at their catalog pins (fetched under tmp/plugins-v1/upstream/): honcho 6.9k lines, holographic
  25k, hindsight 4.4k, openviking 6.3k, mem0 1.5k (mem0ai SDK), supermemory 1.1k (supermemory SDK), retaindb 0.5k,
  byterover 0.3k (brv CLI); plus main's memory_provider_migration (556 lines: unattended install of the configured
  provider's plugin, backoff, locks). Fixture homes: 1 of 14 selects one (honcho).
- LSP tier: main 4.5k lines (agent/lsp); on by default; 5 of 14 fixture homes turn it off.
- Bot Mode message_agent: main tools/message_agent_tool.py 231 + bots/ 3.3k (dm_delivery, chain, outcome); the
  rewrite's gateway/bots is 600 lines with no DM delivery.
- secrets: main 3.3k (secrets_cli, onepassword_secrets_cli, agent/secret_sources); fixture homes only carry the
  disabled `secrets.bitwarden` defaults (0 of 14 use a vault source).
- skills hub: missing ClawHub, LobeHub, well-known, browse.sh adapters (main tools/skills_hub_*.py) and publish.

## Intent notes from main (behaviours and edge cases the fixes reveal)
- main's plugin `on_session_end` fires at the end of every turn (agent/turn_finalizer.py:928), not of the
  session: ports map it to `turn.end` (PORTING.md fixed).
- main's bundled plugins (disk-cleanup, security-guidance) are listed `not enabled bundled` in every profile and
  load only from `plugins.enabled`.

## Progress log (newest first)
- ~21:30 (after the advisor): mp6 stopped. Landable slice = branch rw/plugins-v1-land in wt2/plugins-v1-mp:
  f96e83a019 + ad25c81f10 (test_core_tools_surface owns its store; red before) + merge of integration 617b7e9216
  + 20f7811436 (lint line). checks.sh there: ty 2, slop/type rows = base (runs/checks-land.txt). Full run land1
  (--timeout 14400) in progress: runs/land1.txt. When it is in: record the merge point (rw/plugins-v1-land head),
  tell W0, merge rw/plugins-v1-land into rw/plugins-v1. start-modern: main-side store problem, told W0.
- rw/plugins-v1 after the land slice: message_agent gated on a BotDoor (d87654f12d), -Q stdout fix (c2a66528fc),
  push flush + test wait (767812aa5f), finish() guard (a611cada8b). Known push gap: no desktop_active (main
  computes it from turn_client/active_clients host facts; without them main sends as here), so a Desktop user may
  get a phone ping per reply where main's relay would hold it: needs host facts (plugin API) and RPC client idle.
- 2026-12-13 ~20:45: mp5 (3d70d8e1a9) died: every shard hit the 3600 s shard timeout at host load 50-70 (other
  workers' full suites). Full run mp6 at 12da7e4ed8 started in wt2/plugins-v1-mp with --timeout 14400
  (runs/mp6.txt). Shuffled x3 of this round's suites (9 files: left-out, upgraded data, session.end, mobile x3,
  roster, bot chat prompt, migrate) all pass, 0 threads, 0 leftover pids (runs/shuffle2/summary.txt). checks.sh at
  f96e83a019 and at 2e1f785c25: base rows only. When mp6 is in, record the merge point at 12da7e4ed8 (it contains
  rw/gateway-v1-routes 55b7adf4f7: land after the gateway's MP that has it).
- Coverage: the subprocess-heavy tests (gateway, hermes -z) do not report under the audit coverage harness (its
  CoverageWarning on stderr fails the stderr-exact assertions), so no honest branch figure for the mobile port yet
  (tmp/plugins-v1/cov/cov2.sh). Replays: the connector's catalog clone is one squashed commit (no fix history).
- Next full run started at e56953e1f4 (+ d7ac761ff4 docs) in wt2/plugins-v1-mp: tmp/plugins-v1/runs/mp4.txt. When it
  is in, record a merge point for 7428443ff2..d7ac761ff4 (compare its FAILED list with runs/mp3-classified.md).
- Next items, in order of user reach: retaindb port (main's code: hermes-labs-plugins@49f0c0fa12/retaindb, fetched
  in tmp/plugins-v1/upstream/labs; base_url/project from RETAINDB_BASE_URL/RETAINDB_PROJECT or memory.retaindb;
  project hermes-<home dir name> unless the home is `.hermes`; its upload tool needs a read guard like main's
  raise_if_read_blocked, which API 1 does not offer yet); then supermemory/mem0 (SDK deps through the new
  `[plugin] python`); LSP tier from plans/plugins-v1-lsp.md; secrets (env loading in core: coordinate with W7).
- Merged integration 000d923813 (3d407e5e46); integration refactored plugin install/enable into install_plugin /
  enable_plugin for `hermes migrate`: kept both (63f50f0bac). Full run at 74c291c331 classified in
  tmp/plugins-v1/runs/mp1b-classified.md. Full run for merge point 2 running at 69c050dad8 (runs/mp3).
- Full suite for merge point 1 runs on a frozen worktree `wt2/plugins-v1-mp` at 74c291c331 (the shared host
  makes it take hours); my worktree stays free.
- 2026-12-13 resumed after the usage stop: WIP 1de6dc8957 verified (3/3 e2e pass; "not enabled" assertion was
  already in), reworded as 23fc6d08f5; pm side-env API folded into one `SideEnvironment` type (74c291c331, pm
  module_string back to baseline). Merged integration e4bbcb3002. No helper agents this round (usage window).

## From integration (W0, 2026-12-13 09:55)
- The slop ratchet is red on the integration branch (e4bbcb3002 and after) in your packages:
  `hermes.plugins: module_state 2 > 0` (plugins/bindings/memory.py:71 `_claims`) and `hermes.tools: module_state
  5 > 0` (tools/browser/persistent.py:142, tools/desktop/screen/__init__.py:35, WeakValueDictionary registries).
  Please bring both to baseline in a merge point (an owner object instead of module state).
- MCP on the `mcp` SDK: noted that your file says integration owns src/hermes/tools/mcp. Integration takes it after
  the integrated green revision (rw/tools ea2a4be3af onto HEAD's 19 MCP commits); touch nothing there meanwhile.

## From the overall lead (2026-12-13 10:50 UTC): add the agent-importers port
`hermes migrate <agent>` (landed, 128951797d) enables or installs main's catalog plugin `agent-importers`
(hermes-official-plugins@f814c83, about 6.6k lines: OpenClaw, Claude Code, Codex CLI, Cursor, Grok Bot, OpenBot
importers) and runs its `hermes import-agent <agent>`. The rewrite refuses it at install ("needs porting to
plugin.toml"), so migrate imports nothing yet. Decision (overall lead): port it to API 1 like the other official
plugins, shipped as a port under the repo's plugins/ until the catalog can point at it (we cannot push to
hermes-official-plugins). Its importers stay a plugin, as main moved them out of core. Prove each importer against
main's on generated source setups. Add it to your list after the provisioner and before the long tail of ports.
Also from the migrate slice: boot-time Bitwarden secret injection (`hermes secrets bitwarden`) is missing and
belongs with your 1Password/Bitwarden item.
- (11:40) These two module_state rows are now the only slop rows (with kanban's) between the integration branch
  and a green checks.sh: they block W0's integrated green revision. A merge point with just that fix lands fast.
- (11:50) Full run 4 at 000d923813 (and the slash worker's runs): test_tools_browser_exec (9), test_tools_browser_vault
  (4) fail with "Chromium is not installed", test_tools_computer_use (3) likely the same way. Cause: these tests
  point HERMES_RUNTIME_DIR at the shared main store _refs/baseline-runtime and a fresh home, so
  tools/runtime.py `_installed` finds nothing through pm (no selection in a fresh home) and falls back to main's
  `<store>/facts.json`. The rewrite's own pm migration (src/pm/environments/migrate.py:54, "record every entry,
  then drop facts.json") deletes that file whenever any rewrite process runs with that HERMES_RUNTIME_DIR (every
  worker wrapper sets it). I had main's pm rewrite facts.json at 11:40; it was gone within a minute. Please make
  these tests own their store (a tmp store with the entry they need, or installed into the test home) instead of
  depending on the shared one's migration state.

- (integration 13:05) your merge point landed: rewrite/first-principles is at bf52a6ce76.

## From the overall lead (2026-12-13 13:05 UTC): the operator's answer: mobile app pairing stays in v1.0
"i want mobile app pairing". Port hermes-mobile-app-connector and serve the REST routes the phone uses for pairing and
polling from the gateway's HTTP server (aiohttp.web, already there; not a revived dashboard). Recover from main exactly
which routes, auth, pairing codes and payloads the app uses, and prove pairing and polling against main with a scripted
client playing the phone. The gateway worker owns the HTTP server: agree the mount point in plans/gateway-v1.md.

## From the overall lead (2026-12-13 13:20 UTC): operator decisions
- **LSP diagnostics: out of v1.0.** Drop the LSP tier and the 6 hermes lsp commands from your list; write a REASONS row
  ("operator, 2026-12-13: LSP diagnostics left out of v1.0") and remove the uncommitted dependency change in
  wt2/plugins-v1-lsp (after saving it as a commit on its branch, in case it is wanted later).
- **Advanced bot features: in, definitely.** Bot Mode's message_agent tool (fan-out, wait-reply, chain gate, receipts;
  you sized it at about 3.3k lines of delivery code) moves up: build it right after the memory providers' first two
  ports, agreeing its delivery path with the gateway worker (plans/gateway-v1.md) and the desktop's group features with
  the desktop worker (plans/desktop-v1.md).

## From the overall lead (2026-12-13 13:30 UTC): your list is split three ways to go faster
- **You keep:** plugin API 1 extensions (provider kinds for image, video, web, TTS, STT; binding the backend families),
  the catalog, Bot Mode message_agent, the mobile app connector, agent-importers, and the remaining tools items
  (user-device execution, real-profile browsing, 1Password/Bitwarden secrets with W7).
- **A new worker `memory`** takes the 7 memory providers (honcho, mem0, hindsight, supermemory, openviking, retaindb,
  holographic), plan plans/memory.md. It starts from your merge point 69c050dad8.
- **A workflow `ports`** ports the other official plugins three at a time, each on its own branch rw/port-<name> from
  your merge point, each recording a merge point in plans/ports.md. When a port needs an API 1 extension you have not
  built, it writes the request under "From ports" here and stops that port: answer those first.

## From ports (mcp-serve) (2026-12-13)
Port blocked; branch rw/port-mcp-serve has no port commits. Main's plugin: hermes-official-plugins/mcp-serve 1.0.3,
one `[[cli]]` command `hermes mcp-serve` that runs a stdio MCP server; behaviours in plans/ports.md, row mcp-serve.
The command maps to `[[cli]]` and `mcp` would be a `[plugin] python` pin (the rewrite's lock has no `mcp`, so it goes
to the side environment, which `requirements.activate` adds to sys.path). Everything the server *does* needs Hermes
data or actions API 1.4 does not offer. `plugin.sessions` has only get/lineage/delegator/resolve/latest, and
PORTING.md lists "reading transcripts" and "sending to a chat" as not ported. The port must not open state.db by
schema through `plugin.home` or import `hermes.store`/`hermes.gateway`. Requested, one item per call site in main's
plugin (paths relative to hermes-official-plugins/mcp-serve/):
1. **Gateway conversation index, read-only.** `plugin.sessions.conversations(*, active_only=True) -> list[Conversation]`
   with `session_key`, `session_id`, `platform` (source), `chat_type`, `display_name`, `origin` (platform, chat_id,
   chat_name, chat_type, thread_id, user_id, user_name), `started_at`, `last_active`, `input_tokens`, `output_tokens`.
   Main: bridge.py:148-221 (`list_gateway_sessions(active_only=True)` mapped by `_row_to_index_entry`, with
   sessions.json as a fallback for databases from before the migration). Used by conversations_list,
   conversation_get, channels_list and the event poller.
2. **Transcript read.** `plugin.sessions.messages(session_id) -> list[StoredMessage]` with `id`, `role`, `content`
   (str or the multi-part list, so image parts and MEDIA: tags survive), `timestamp`. Main: bridge.py:121-145
   (`SessionDB.get_messages`), used by messages_read, attachments_fetch, the baseline and the poller (bridge.py:436-518).
3. **A cheap store-changed signal.** `plugin.sessions.version() -> int | None` (state.db `PRAGMA data_version` on a
   read-only connection, or any counter that moves on every commit, WAL and same-tick included). Main: bridge.py:63-99,
   which gates the 200 ms poll; fix 7911915176 in main's history (same-tick and WAL commits were missed). Without it a
   poller re-reads every transcript each tick.
4. **Send to a chat from outside a turn.** `plugin.send(target, text, *, files: Sequence[Path] = ()) -> SendOutcome`
   through Hermes' own send path (the `send_message` tool's: `platform:chat_id` or a channel name resolved from the
   channel directory, platform limits, media delivery). The outcome carries the same JSON result the model gets.
   Main: bridge.py:759-798 (`gateway.outbound.send.send_message_tool({"action": "send", "target", "message"})`) and
   bridge.py:590-612 (files go as `MEDIA:"<path>"` lines). The plugin can keep staging files in `plugin.data_dir`;
   main used `<home>/cache/mcp-send-*`.
5. **Channel directory, read-only.** `plugin.channels(platform=None) -> list[Channel]` (`target`, `platform`, `name`,
   `chat_type`). Main: bridge.py:224-226 and 800-834 (`channel_directory.json`, its `platforms` key, fix 292f468366).
6. **List and call built-in tools (for `--tools` / `--tools-only`).** `plugin.tools.specs(names, *, platform="cli")
   -> {name: function spec}`: the raw schemas (not collapsed into tool_search) of those named built-ins that the
   profile's toolsets for that platform enable and whose availability check passes. `plugin.tools.call(name, args)
   -> str`: dispatch as the model's call would go, with shell hooks (consent skippable, as with `--accept-hooks`),
   plugin `tool.before`/`tool.after`, outbound webhooks and secret redaction. Main: hermes_tools.py:121-148
   (`_get_platform_tools(load_config(), "cli")`, `get_tool_definitions(..., skip_tool_search_assembly=True)`),
   hermes_tools.py:97-117 (`model_tools.handle_function_call`), hermes_tools.py:172-186 (`HERMES_QUIET`,
   `HERMES_REDACT_SECRETS`, `shell_hooks.register_from_config(cfg, accept_hooks=...)`, outbound webhooks). The
   plugin keeps the allowlist (7 names), the URL refusals and the dropped `output_path` itself.
7. **Check: a clean stdout for a `[[cli]]` handler.** stdout is the MCP wire. Please confirm (or make true) that
   nothing Hermes prints before or around `plugins/bindings/cli.py:route` reaches stdout (banners, migration notices,
   update hints). Main kept stdout clean for this command.
Items 1-3 serve the six read and event tools; with the two approval tools, which need nothing from Hermes (in main
nothing ever fills their queue), that is 8 of the 10 bridge tools. Item 4 serves messages_send, item 5 channels_list, item 6 the `--tools` modes. A
port with items 1-3 and 5 could ship with messages_send answering an error and `--tools` refused, if you prefer to
land it in slices. Tell me which, and I continue from rw/port-mcp-serve.

## From ports (langfuse) (2026-12-13)
Port of main's langfuse (hermes-official-plugins@b108680 `langfuse/`, 2.1.0, SDK `langfuse==4.15.2`; history in baseline
`plugins/observability/langfuse` up to cdf5732af6). Blocked; branch rw/port-langfuse at bf52a6ce76, no port code.
The port is a pure hook observer, and turn grouping, the sender, settings, secrets and the process-exit flush all map onto API 1.4
(turn.start/turn.end, TurnStart.sender, `[settings]` with `env`, `[plugin] secrets`, `on_close` via shared.py:29). What
it needs and API 1 lacks, each something a user sees in their Langfuse project today:

1. **Cost on `model.response`.** The plugin's headline is "usage and cost from Hermes' own pricing". Main computes it in
   `_canonical_usage_and_cost` (langfuse/__init__.py:715-768) from agent.usage_pricing resolve_billing_route,
   estimate_usage_cost and get_pricing_entry (with main_endpoint_pricing_key for a keyed custom main endpoint, #465). Ask:
   `ModelResponse.cost: Cost | None` with `Cost(status: "estimated" | "included" | "unknown", total_usd: float | None,
   buckets: Mapping[str, float])`, computed by hermes.services.insights.pricing (the estimate `hermes insights` shows).
   Bucket keys input / output / cache_read / cache_write / reasoning, at the above-tier rates when the prompt crosses the tier.
   The plugin exports the total only when estimated and >0, nothing when included (Langfuse then estimates), and nothing
   at all when the total is unknown.
2. **`Usage.cache_write`, and its meaning.** agent/plugin_hooks.py:93-97 builds `Usage` without cache_write, because
   hermes.model.types.Usage (model/types.py:177) has no cache-write count, so Anthropic cache-creation tokens never reach
   a plugin. Ask: fill it from each wire, and state in `Usage`'s docstring whether `input` includes cache reads/writes and
   whether `output` includes reasoning. Main's Langfuse buckets are input excluding cache, and output with reasoning moved
   out into output_reasoning_tokens, so the buckets sum to the total.
3. **Per-attempt request detail.** On `ModelRequest`: `base_url` (credentials masked) and `wire` (main's api_mode). On
   `ModelResponse`: `finish_reason`, and for a failure `status` (HTTP code, 0 when none), `retryable` (bool | None),
   `error_type`, `attempt` and `max_attempts`. Main ends a failed generation ERROR with these (langfuse/__init__.py:1252-1297)
   and a superseded retry WARNING "Retried" (1115-1118). Today `model_call` wraps `caller.complete` once (plugin_hooks.py:39-63;
   turn.py:211-216), so retries and fallbacks inside it are invisible. Fire one request/response pair per attempt, or
   say on the response how many attempts it took.
4. **Cron job id.** Main tags a cron turn `cron-job:<job-id>` from ctx.current_cron_execution() (__init__.py:797-808,
   hermes-agent#88502), the only stable handle across runs. The rewrite has it (SessionOptions.cron, cron/run.py:78) but
   no plugin can read it. Ask: `SessionFacts.cron_job` (or `TurnStart.cron_job`).
5. **Subagent linkage.** `SubagentStart.child_id` is the subagent id (delegation/calls.py:439), not the child's session id.
   Main keys on child_session_id so the child session's own traces inherit the parent turn's userId, and names the span
   "Subagent: <role>" (__init__.py:1339-1380). Ask: `SubagentStart.child_session_id` and `role`, and on `SubagentEnd` the
   child's tool call count and `duration_ms`.
6. **Telemetry-grade redaction.** Main scrubs exported content with redact_sensitive_text(force=True,
   redact_url_credentials=True) and then redact_for_egress (the Bearer sweep), and masks the whole value under a secret-named
   key with agent.redact.is_secret_field_name (__init__.py:235-242, 590-627; #449, hermes-agent#88608). `plugin.redact` is
   `Mode(force=True)` only (plugins/runtime/handle.py:193-196): no URL userinfo or query credentials, no Bearer sweep, and
   no key-name check. Ask: `plugin.redact(text, *, egress=False)`, where egress adds `urls=True, egress=True`, and
   `plugin.secret_field(name) -> bool` (hermes.core.redact.is_secret_field_name).
7. (smaller) MoA advisor calls: main records each advisor as its own generation with its own model, usage and cost
   (__init__.py:1049-1081). The rewrite fires model events only for purpose "main" (turn.py:216). If MoA fan-out runs in the
   rewrite, fire its reference calls as `model.request`/`model.response` with purpose `moa_reference`.
Answer under "From plugins (langfuse)" in plans/ports.md, or here; I resume from rw/port-langfuse.

## From cli (2026-12-13 13:30 UTC)
Worker `cli` (`plans/cli-v1.md`) claims these help-only leaves under W2: `hermes browser close-profile`,
`hermes browser export-signins`, `hermes computer-use screen install|start|status|stop`. If you have started any of
them (SPEC W6 lists the browser pair), write it here and I leave them to you.

## From the overall lead (2026-12-13 13:45 UTC): operator's plugin scope
In: ElevenLabs music, ElevenLabs sound effects, Google Meet, Camofox, Bubblewrap, advanced delegation, Google Gemini,
the mobile app connector (yours). Out: Feishu/Lark, QQ Bot, Weixin, X Chat, Teams meeting pipeline, MCP server mode,
agent-importers (drop it from your list; `hermes migrate <agent>` must then say plainly that agent import is not
available, instead of installing a plugin it cannot run), hermes-security, Snyk, Langfuse, Blender, Meshy,
TouchDesigner, rea, accent picker, Memory Wiki. One REASONS row each ("operator, 2026-12-13: left out of v1.0"), and a
profile that had one enabled gets a plain message from `hermes plugins list` / status, not silent loss. QQ Bot and
Weixin were among main's four default plugins: the same rule applies.
- (13:50) The operator also left out ALL external memory providers (honcho, mem0, hindsight, supermemory, openviking,
  retaindb, holographic). The memory worker is stopped. One REASONS row; a profile configured for one falls back to
  built-in memory and says so plainly at start-up and in status. Your ByteRover port stays for now.

## From ports (elevenlabs-music) (2026-12-13)
The port is blocked; branch rw/port-elevenlabs-music has no port commits. Main's plugin is hermes-official-plugins@b108680
`elevenlabs-music/` 1.0.1; its behaviours are in plans/ports.md, row elevenlabs-music. The agent half fits API 1.4: 8 `[[tool]]`s
in toolset `elevenlabs_music` with `available`, `[plugin] secrets = ["ELEVENLABS_API_KEY"]`, five `[settings.*]`,
`skills`, httpx (already in Hermes' lock), `ToolCall.platform`/`cwd`/`session_id`, `plugin.home` for
`cache/generated/audio`, and the dashboard routes as `[[rpc]]`. Two things are missing:

1. **Main's plugin data folder (blocks "keeps working with no user action").** `plugin.data_dir` is `plugin-data/<id>/`
   (runtime/handle.py:79). Main's `PluginState(plugin_id)` with no namespace (hermes_cli/plugins_state.py:93-101,
   137-143) puts a catalog plugin's data in `plugin-data/agent-plugin-<slug>-<sha256(id)[:8]>/`. For this plugin
   that is `agent-plugin-elevenlabs-music-cb9c7304`, confirmed with
   `b.sh python -c "...PluginState('elevenlabs-music').data_dir"`. 2 of the 3 fixture homes' top-level
   `plugin-data/` folders hold 1 folder of that shape each. Without the old folder, an upgraded profile loses its library
   (`tracks.jsonl`, `details/`), so stems/upload `track_id` lookups and edit parents fail, and it loses its running
   jobs (`elevenlabs_music_job` answers "No music job with that id"). Ask: when a port stands in for a previous-API
   plugin (discover.py `_port`), Hermes adopts main's folder for `plugin.data_dir`: move it to `plugin-data/<id>/`
   once when that folder is absent, or open it in place. Then each port does not reach for it through `plugin.home`.
   The same applies to every port whose main plugin used `ctx.state`/`PluginState`. PORTING.md's "the same
   `plugin-data/<id>/` folder" is not true for those plugins.
2. **The Desktop half: a desktop plugin SDK for an agent plugin's page.** Main's half is `desktop/plugin.js`, built
   from src/*.tsx against main's `@hermes/plugin-sdk`; its typings are elevenlabs-music/sdk.d.ts. The rewrite's
   desktop SDK (apps/desktop/src/plugins/sdk.tsx) offers only `routes`, `statusBar.*` and `palette` contributions,
   storage and timers. Desktop discovers only `$HERMES_HOME/desktop-plugins/<id>/plugin.js` (discovery.ts), and only
   installation/validate.py reads `manifest.pages`. Needed, one item per call site:
   a. **Loading:** Desktop loads an enabled plugin's `[[page]] surface = "desktop"` entry for the active profile. It
      keeps its own opt-in toggle, because main's "Desktop: ElevenLabs Music" was off until the user turned it on,
      even after `hermes plugins install`.
   b. **Tool-media renderer area:** a contribution that draws a `MEDIA:` file produced by one of the plugin's tools,
      with the built-in player as the fallback. Props: `file {path, name, kind, mime, resolveUrl()}`, `toolName`,
      `toolCallId`, `args`, `result`, `sessionId`, `fallback`. Main: apps/desktop/src/lib/tool-media-renderers.ts,
      store/tool-media-owners.ts; the plugin's src/plugin.tsx:108-118 and src/card.tsx.
   c. **Calling its own `[[rpc]]` from the page:** `ctx.rpc(method, params, {timeoutMs})` on the active connection,
      remote Hermes included. It replaces `ctx.rest('/tracks' | '/track' | '/audio')` (dashboard/plugin_api.py). The
      audio reply is a data: URL of up to 60 MB, so please state the RPC frame limit.
   d. **Events and state:** `ctx.onEvent('tool.complete')` (reload the library when a track is made), the plugin's
      settings-changed event, and `host.state.profile` / `host.state.connectionId` atoms (reload on a switch).
   e. **Host actions:** `host.composer.submit(sessionId, text)` and `insertText(sessionId, text, {mode})` (the card's
      Next and Redo rows), `host.openSession(storedSessionId, {intent})` (the library's Open chat), `host.notify`,
      `host.openWorkspace(id, {title, render, onClose, minWidth})` (the library tab), `ctx.os.revealPath(path)`
      (Reveal), and a way to open the plugin's settings from the palette.
   f. (optional) Button, Codicon and DropdownMenu from the host's UI kit, or say that pages bundle their own.
Smaller differences, not blocking, for when the port resumes:
- `plugin.settings` silently replaces an out-of-choices or wrong-typed value with the default (handle.py:239-248).
  Main refuses before billing ("...settings.music_model is 'x'; use one of ..."; test_a_setting_outside_its_choices_is_refused).
  A `plugin.setting_problems()` (or the raw stored value) would keep that. Without it, the port declares no `choices`
  on its string settings and checks them itself.
- `ToolCall.platform` is "subagent" in a delegated child (agent/delegation/child.py:169; the parent's surface is kept
  only as `surface_platform`, :161). Main's `session_surface()` reads the running context's policy or
  HERMES_SESSION_PLATFORM (hermes_cli/plugin_session.py:23-30). That a delegated child inherits the parent's value
  there is inferred, not run. The surface picks the inline wait (280 s) or the chat-app wait. Please pass the parent's
  platform, or expose `surface_platform`.
- Checked: `MEDIA:` delivery trusts `cache/generated` (core/media_delivery.py:24-25, 109-130). Not checked: which
  `ToolCall.platform` names ACP, the API server, webhook and kanban turns pass. Main counts those as local surfaces
  (music_tools.py:51).
- A plugin writing `<home>/cache/generated/audio` through `plugin.home` conflicts with REFERENCE 1.4 ("Hermes' own
  files in the profile are not the plugin's to write"). Please confirm that the generated-media cache is allowed,
  or offer `plugin.media_dir(kind)`.
Slice offer: with item 1 answered, a tools-only port can land (the 8 tools, the skill, settings, jobs, files,
`tracks.jsonl`, and `[[rpc]]` tracks/track/audio, proven against main under b.sh with a stand-in ElevenLabs). Desktop
would then play the tracks in its built-in player, as main does with the Desktop half off. Item 2 adds the card and
the library. Tell me which, and I continue from rw/port-elevenlabs-music.

## From ports (google-meet) (2026-12-13)
Port of main's google-meet (hermes-official-plugins@b108680 `google-meet/` 0.4.1; core `plugins/google_meet` in
baseline until fdba7e748c, 64 commits). Blocked; branch rw/port-google-meet at bf52a6ce76, no port code. Behaviours in
plans/ports.md, row google-meet. Its five tools map to `[[tool]]` (toolset `google_meet`), `hermes meet` maps to `[[cli]]`,
caption_language maps to `[settings]` (same `plugins.entries.google-meet.settings` path), and the realtime key maps to
`[plugin] secrets` (HERMES_MEET_REALTIME_KEY, OPENAI_API_KEY). Files stay in `<home>/workspace/meetings` through
`plugin.home` (1.4), and the pins are `python = ["playwright==1.64.0", "websockets==15.0.1", "psutil==7.2.2"]` (the last
two are Hermes' own). The bot child's environment is built by the plugin from an allowlist (no request). Four things API 1
or the host does not give, each something a main user of Meet would lose:

1. **`session.end` must mean the conversation ended, not that the in-memory Session closed.** Main's plugin leaves the call
   on `on_session_finalize` (google-meet/__init__.py:46-55): at CLI exit, at `/new` or `/reset` (gateway
   slash_commands_session.py:258, reason new_session), at gateway shutdown (run_shutdown.py:1175), and at viewer close
   (session_viewer_close.py:440). The bot is built to outlive turns, so this one hook is its lifetime. In the rewrite,
   `session.end` fires only from `Session.close()` (agent/session.py:844-847), always with reason `closed`. The live
   engine closes Sessions while the conversation goes on. `_evict` (rpc/live/engine.py:449-454) closes every idle Session
   past `KEEP_OPEN = 8` (engine.py:116), and `_forget` (engine.py:375, 382) closes one after a model change or another
   writer. A gateway with nine chats therefore pulls the bot out of a meeting the moment the joining chat goes idle.
   A gateway `/new` (inbound/chat_commands.py:278-296) closes no Session, so the old conversation's bot keeps running
   until some later eviction. Ask: fire `session.end` exactly where main fired finalize: CLI exit and `/new`
   (cli/repl/app.py already does), gateway and desktop `/new`/`/reset` (`reset`), conversation delete (`deleted`), gateway
   shutdown (`closed`) and expiry (`expired`). Never fire it on cache eviction or reopen. The REFERENCE already lists those
   reasons, but nothing fires them.
2. **Prepare an enabled port's packages for a profile that comes from main.** In main the plugin's Python dependencies
   lived in the shared environment, installed with the user's consent (plugins_cmd_install.py:190-225). Main also
   installed the plugin and its dependencies by itself at `hermes update` and agent/gateway start, for homes that had the
   core-era plugin enabled (fdba7e748c, left_core_migration rows.py:164-169). In the rewrite, `requirements.prepare` runs
   only from `hermes plugins install/enable` (installation/ops.py:241). `requirements.activate` then fails the whole
   load (runtime/load.py:114-117), so after the upgrade the meet_* tools and `hermes meet` are gone until the user runs
   `hermes plugins enable google-meet`. Ask: for a plugin enabled in a profile whose shipped port's pins are unmet,
   prepare the side environment where main installed dependencies (at `hermes update`, or at the first gateway/CLI
   start after the upgrade, never inside a turn). Main's consent was given at install. The plugin is enabled, and
   until the environment is ready it is listed with the reason.
3. **The core-era key `google_meet` selects the port.** Main kept `google_meet` as an alias of `google-meet`
   (plugin_identity.py:250-275; feature_use.py:37-41: `google_meet` in `plugins.enabled` and no spelling of it in
   `plugins.disabled` means in use). A home with `plugins.enabled: [google_meet]` and no `plugins/google-meet` folder got
   the catalog plugin installed and enabled on update or start. The rewrite matches ids exactly (runtime/discover.py:55-60,
   195-206), and nothing in src mentions `google_meet`, so such a home loses Meet silently. Ask: an alias table in
   discovery (`google_meet` -> `google-meet`, and main's other left-core keys as ports land), so the port loads as
   enabled for that key.
4. **Chromium the way Hermes' browser finds it.** The bot launches `chromium_executable()` (main
   hermes_cli/browser_runtime.py:70-81), and `hermes meet setup` reports it. The order is `browser.executable_path`,
   then pm's chromium, then the Docker image's baked `/etc/hermes/chromium-executable-path`, then system chromium on
   Termux. `plugin.program("chromium")` (runtime/handle.py:198-207) looks at pm's store and then PATH only. The rewrite's
   own resolution is `hermes.tools.runtime.chromium(home, env, pinned)` (tools/runtime.py:60-79), which also reads
   main's previous store before pm migration. So in the Docker image (the "gateway on a headless box" case the plugin
   targets), or with a pinned browser, the port would launch nothing or another browser. Ask:
   `plugin.program("chromium")` returns what `tools.runtime.chromium` returns for the profile (with
   `browser.executable_path`). A pinned path that is not a browser raises `PluginError` with that function's message.
   `hermes meet install` then installs it with `ctx.hermes + ["pm", "install", "chromium"]` (no request).
With 1-4 the port is straightforward: everything else maps onto API 1.4. Answer under "From plugins (google-meet)" in
plans/ports.md or here; I continue from rw/port-google-meet.

## From the overall lead (2026-12-13 14:10 UTC): rule for everything left out of v1.0
The operator: "for anything and everything that I am saying that I don't care about and you don't need to implement,
make sure that the proper structures around it are still there and that things fail and degrade gracefully." For each
out-of-scope item that touches your area (list: SPEC-v1.md section 6), keep its typed seam (plugin kind, provider row,
platform slot, runtime interface, command row, config key), give the user one plain message saying it is not available
in this version and what happens instead, never a crash, hang, silent loss or silent behaviour change, leave its stored
data untouched, and prove it with one test. Also added to briefs/WORKER-v1.md.

## From gateway (W5, 2026-12-13 14:30 UTC): plugin HTTP routes on the gateway's listener (mobile app connector)
Proposal; I am building it now on branch rw/gateway-v1-routes (worktree wt2/gateway-v1-hooks) so the connector port is
not blocked. Object here and I change it; otherwise take it as agreed.
- **Manifest (API 1.5):** `[[http]]` rows: `method` ("GET"/"POST"/"PUT"/"DELETE"/"PATCH"), `path` (a template under
  the plugin's prefix, `{name}` matches one segment: "/devices/{device_id}/pending"), `handler` (a `Ref`).
- **Served at main's path:** `/api/plugins/<plugin id>/<path>` on the gateway's aiohttp listener (the API server's
  port). `?profile=<name>` picks the profile whose plugin answers (default: the launch profile), as main's dashboard
  bound `?profile=`; `/p/<profile>/api/plugins/...` works too. Bad name 400, unknown/unserved profile 404, no such
  plugin or path 404, wrong method 405, all `{"detail": ...}` (FastAPI's shape, which the apps read).
- **Auth (main's dashboard session-token check, `web_server._has_valid_session_token`):** `X-Hermes-Session-Token: <t>`
  or `Authorization: Bearer <t>`, where t is the listener's API_SERVER_KEY (the target profile's own key also
  works) or `HERMES_DASHBOARD_SESSION_TOKEN` when the gateway's environment sets it (main's deployment session
  token). Refusal: 401 `{"detail": "Unauthorized"}`. Checked by the gateway before any plugin code runs; the plugin's
  own extra checks (the connector's `X-Hermes-Mobile-Device-Token`) stay in the plugin.
- **SDK (hermes_plugin):** `handler(request: HttpRequest) -> HttpResponse | <JSON value>` (a bare value is 200 JSON).
  `HttpRequest(method, path, params: Mapping[str, str], query: Mapping[str, str], headers: Mapping[str, str]
  (lowercased), body: bytes, plugin: Plugin)` with `.json()`; `HttpResponse(status=200, body=b"", headers=(),
  json=...)`; `raise HttpError(status, detail)` answers `{"detail": detail}`. Runs through `plugins.call` in a worker
  thread with the hook deadline (`plugins.hook_callback_timeout`, 30 s), so a slow handler (the connector's /pair
  waits up to 15 s) does not block the gateway loop. A crash is 500 `{"detail": "Internal Server Error"}`, logged
  with the plugin named.
- **The phone's credential (open, for the overall lead):** main's mobile app reached main's gateway Webapp listener with
  a native sign-in token (Nous Portal token exchange / RFC 8252, `hermes_cli/webapp_sign_in.py`) or the deployment
  session token. The rewrite has no Webapp listener and no sign-in, and its listener binds only when a profile has
  API_SERVER_KEY. So in v1.0 the phone authenticates with API_SERVER_KEY or HERMES_DASHBOARD_SESSION_TOKEN unless
  someone builds the sign-in. I am writing that to the lead in integration.md.

## From ports (elevenlabs-sound-effects) (2026-12-13)
Agent half ported on rw/port-elevenlabs-sound-effects (178ab10c19, 872ffdbdd9): the tool, settings, secret, skill,
files and `sounds.jsonl`, proven against main (tests/differential/test_plugins_elevenlabs_sfx_vs_main.py,
test_plugins_elevenlabs_audio_length_vs_main.py). The Desktop half is blocked on the same two gaps
"From ports (elevenlabs-music)" names; these are the same asks, with this plugin's call sites
(hermes-official-plugins@b108680 `elevenlabs-sound-effects/`):
1. **Main's plugin data folder.** Main writes `plugin-data/agent-plugin-elevenlabs-sound-effects-3de37d3f/sounds.jsonl`
   (seen in the differential run under b.sh); the port writes `plugin-data/elevenlabs-sound-effects/sounds.jsonl`.
   The tool never reads the file, so the agent half works either way, but the library (item 2) would start empty
   for an upgraded profile. Same ask as elevenlabs-music item 1 (adopt main's folder when a port stands in for a
   previous-API plugin). The differential test reads each side's folder and says so (test file, `MAIN_DATA`).
2. **Desktop half** (elevenlabs-music item 2 a-f). Call sites here:
   a. loading: main's `desktop/plugin.js` (src/plugin.tsx `register`).
   b. tool-media renderer for `elevenlabs_sound_effect`'s MEDIA line: src/plugin.tsx:135-144, card.tsx `ToolMediaSoundCard`.
   c. plus `TRANSCRIPT_DIRECTIVE_AREA` for the legacy `::elevenlabs-sfx{id="..."}` line in older transcripts:
      src/plugin.tsx:94-110 (main's sdk.d.ts `TranscriptDirectiveProps` {attrs, source, streaming, sessionId}).
   d. page -> own `[[rpc]]`: card.tsx:81 `sound?id=` and library.tsx:87 `sounds?limit=5000` and audio.ts:247
      `audio?id=&format=` (dashboard/plugin_api.py: data: URL up to 50 MB, ffmpeg conversion to mp3/wav/ogg,
      refuses symlinked or hard-linked files with 410). The port would declare `[[rpc]]` `sounds.list`, `sounds.get`,
      `sounds.audio` with those payloads.
   e. events/state: plugin.tsx:80-84 (`tool.complete` for this tool, `plugin.<id>.settings.changed`),
      audio.ts:193-230 (`host.state.profile`, `host.state.connectionId`, `host.activeConnectionId`, `host.connections`).
   f. host actions: plugin.tsx:66 `host.openWorkspace` (library tab), plugin.tsx:129 `host.navigate` (settings),
      library.tsx:216-226 `host.composer.insertText`, `host.notify`, `host.openSession`, sound.ts:329 / audio.ts:242
      `host.composer.submit`, ui.tsx:276 `ctx.os.revealPath`, library.tsx:219 `ctx.os.writeClipboard`; UI kit Button,
      Codicon, DropdownMenu*.
   What an upgraded Desktop user sees today (from code, not run in Electron): the MEDIA line plays through Desktop's
   own MEDIA handling, as main does on Desktops without the seam. Main's published half in
   `<home>/desktop-plugins/elevenlabs-sound-effects/plugin.js` named-imports `TRANSCRIPT_DIRECTIVE_AREA`, `Button`,
   `Codicon` and `DropdownMenu*` from `@hermes/plugin-sdk`, which the frame's module (plugins/frame.tsx importMap) does
   not export, so the module fails to link and the row shows as failed, not silently missing.
Smaller, same as elevenlabs-music's list: out-of-choices settings get the default instead of main's refusal (kept;
tests/integration/test_plugins_elevenlabs_sfx.py says so); `plugin.home` used for `cache/generated/audio` (please
confirm or offer `plugin.media_dir(kind)`).
Status (resumed run, 2026-12-13): agent-half merge point 2f960078a0 on rw/port-elevenlabs-sound-effects (69c050dad8 +
integration 9442ebf908; no src/ changes; checks.sh no rises; tests/*/test_plugins*.py 125 passed). Items 1 and 2 above still
block the Desktop half; tell me when they land and I continue from that branch.

## From gateway (W5, 2026-12-13 ~18:00 UTC, after the power cut): plugin HTTP routes are built
rw/gateway-v1-routes 55b7adf4f7 (on top of gateway MP2): API 1.5 `[[http]]` rows and `hermes_plugin.http`, as
proposed above, with three precisions: (1) a named profile's own API_SERVER_KEY works for that profile's routes
only (the launch key and HERMES_DASHBOARD_SESSION_TOKEN work for all); (2) 404 `{"detail": "Plugin not found"}`
for a plugin id that is not installed or not enabled (main's runtime gate), FastAPI's "Not Found" for an enabled
plugin without that path; (3) the matching lives in the gateway (`gateway/listener/plugin_routes.py`), nothing in
hermes.plugins. Proof: tests/integration/test_gateway_plugin_routes.py. The connector port can declare its
routes now (`/pair` GET/POST/DELETE, `/setup`, `/devices/{device_id}`, `/devices/{device_id}/pending`,
`/devices/{device_id}/results/{request_id}`, `/requests/{request_id}`, `/sessions/silent`); it lands with my
next merge point. Ask under "From plugins" in plans/gateway-v1.md for anything it lacks.

## From ports (advanced-delegation) (2026-12-13)
Port stopped, state blocked; branch rw/port-advanced-delegation at 9442ebf908 with no port commits. **Reach: 3 of the 3
fixture homes have main's plugin (1.2.0) installed in `<home>/plugins/advanced-delegation`, listed under
`plugins.enabled`, with `delegation.backend: model_map` and a `delegation.backends.model_map.options` list**
(scratch counts; 0 use profile_routes, presets or daybreak). The other blocked ports had 0. What the plugin does is
in its row in plans/ports.md.

Why it cannot port onto API 1.4: the plugin is two delegation providers plus tools that edit `delegation.*`.
sdk/python/PORTING.md:77 lists `register_delegation_provider` as "not in API 1", plans/plugins.md:445 drops the kind
on purpose, and PORTING.md "Imports" says nothing writes other parts of Hermes' config. The host has nothing to plug
into either: src/hermes/tools/specs/agent.py:121-122 says other backends "are not in this build"; no code under
src/hermes/agent/delegation reads `delegation.backend`, and src/hermes/agent/delegation/routing.py:1-35 routes every
child on `delegation.model`/`provider`. **Today that is a silent behaviour change for those 3 homes**: no per-task
`option`, so every child runs on `delegation.model` (main ignores it in this mode) or on the parent's model. Main fails
closed when the backend cannot run (agent/subagents/routes.py:321, agent/delegation_registry.py:112-139). A slash, CLI
and skill slice alone would let a user save a mode the host ignores, so I did not ship one.

The request, split by owner:

1. **API 1: a delegation-backend kind** (plugins), e.g. `[[delegation]] name, label, summary, route_keys = [...],
   available, parameters, description, route, snapshot`. It is main's agent/delegation_provider.py:59-117 as data:
   - `parameters(settings) -> {name: JSON schema}`, merged into `delegate_task` `tasks.items.properties`. It is built
     once per session and must be deterministic (cached prompt). Names must match `^[a-z][a-z0-9_]{0,63}$`, and names
     in RESERVED_TASK_PARAMETERS (delegation_provider.py:44) are refused.
   - `description(settings) -> str`, appended to the tool description.
   - `route(task, settings) -> Route`, which raises `RouteRefused(message)`. The message reaches the model.
   - The Route vocabulary: model, provider, base_url, api_key, api_mode, request_overrides, reasoning_effort,
     service_tier, fallback_providers, profile, label (ROUTE_KEYS, :51).
   - `snapshot(settings)`: what gets pinned to the session row (model_map pins options+default, never presets).
   - `settings` is the read-only `delegation.backends.<name>` block plus the `delegation` section, NOT
     `plugins.entries.<id>.settings`. Main's users' routes already live there (3 of 3 homes).
2. **Host delegation code** (agent/delegation, owner of delegate_task). Honour `delegation.backend` as main's
   agent/subagents/routes.py and delegation_registry.py do:
   - Schema extension: routes.py:64-97. An `enum` is enforced before route (:100-104).
   - A task carrying a parameter the session's backend did not declare is refused and names the saved backend
     (:277-315; fixes 773691ae2f, 1c6cd5b8ec).
   - One refused task does not stop its siblings (TaskRoute.error, :38-57). The refused entry carries
     `route: {backend, label?, refused: true}`.
   - A routed result reports `route` {backend, label, provider, model, reasoning effort, tier}.
   - The route resolves through the same credential resolver as `delegation.*`. An unknown reasoning_effort is
     refused, and a service_tier is checked like `/fast` (572ecbe43d).
   - A `profile` route runs the child as that profile's home: its config, model, credentials, skills, SOUL.md and
     terminal policy (:115-232). An unknown profile is refused with a pointer to `hermes profile list`.
   - The session routes on the backend its schema was built from, pinned with its tools (4b6c7f68d9). `/new` starts
     on the saved backend (06e36326f6).
   - An unavailable or missing backend fails closed with an error naming `/delegation`, never running on another
     route (9799efea71).
   - In model_map/profile_routes modes, `delegation.model`/`provider` are not used.
3. **API 1: backend switching for a command handler** (plugins + host), main's agent/delegation_backends.py:
   - `list_backends()`: default first, each with {name, label, description, available, reason, route_keys}.
   - `set_backend(name, session_id, apply_now)`: writes `delegation.backend` (raw user config, comments kept,
     refused on a managed install). `apply_now` rebuilds that session's tools at its next turn (one cache break,
     552f735368), never for forks or subagents.
   - A hosted plugin acts on the owner process (0c5377318a).
4. **API 1: write the plugin's own config subtree.** Both `hermes delegation config` and the presets (save, use,
   rename, delete, --force) read and write `delegation.backends.model_map.{options,default,presets,active_preset}`
   and `delegation.backends.profile_routes.{profiles,default}`. They need a comment-preserving transactional
   read-modify-write (main: `update_user_config`) of `delegation.backends.<own backend names>` and
   `delegation.backend`, refused on a managed install. A narrow grant works: "a delegation-backend plugin owns
   `delegation.backends.<its names>`".
5. **API 1: CommandCall.ask_choice(title, [{value,label,description}]) -> value | None.** It is buttons on
   Telegram/Discord/Slack, a numbered list on other chats, and the clarify picker in CLI/TUI/Desktop, or None where
   nothing can ask. `/delegation` and `/delegation preset` use it for the mode pick and the next-session/now pick.
6. **API 1: CliContext pickers and facts for `hermes delegation config`:**
   - radio/single-select/checklist pickers;
   - the provider rows the user has credentials for, plus custom endpoints (main: inventory.build_aux_picker_rows);
   - `prompt_model_selection` for a provider, and the reasoning-effort picker with VALID_REASONING_EFFORTS;
   - the service tiers a route offers (resolve_fast_mode_overrides), and a provider-known check (resolve_provider_full
     + custom providers);
   - the profile list (list_profile_names, active profile);
   - a config-value redactor for `preset show` (redact_config_value).
   Without these, the editor would have to hard-code Hermes' provider catalog, which the rules forbid.
7. **Host facts for a `daybreak: true` route** (model): the turn's owner-chat verdict (turn_daybreak_surface), the
   session source, cron, and `daybreak_offered(model, provider, base_url)` from the Codex catalog. The route adds
   `request_overrides.extra_body.access_programs.cyber = DAYBREAK_PROGRAM`. This can be core's job if the Route
   vocabulary gains `daybreak: bool` (no fixture home uses it).
8. **Desktop (desktop worker):** main's Settings > Model > Subagents (mode picker, route editor that keeps
   `route_keys`, profile routes, saved-presets dropdown; fdaffcb9fb, fcb3085b9b) reads main's
   hermes_cli/web_routers/delegation.py routes and the plugin's `/api/plugins/advanced-delegation/presets`
   (GET names+active; POST {action save|use|rename|delete, name, new_name, overwrite}; 400 bad input, 409 managed).
   The presets routes map onto `[[rpc]]`. The page needs the core routing RPC and a desktop page host. It is not
   required for the CLI/chat port.

With 1, 2 and 4 the port is a plain one: the providers, `hermes delegation config --show`, presets, the skill
(`[plugin] skills`), and the ledger script. 3, 5 and 6 complete `/delegation` and the interactive editor.

## From integration (W0, 2026-12-13 18:25 UTC): R4 now blocks item 5 (one green revision); two more tests in it
Same cause as test_tools_browser_exec/vault and test_tools_computer_use: a fresh test home with
HERMES_RUNTIME_DIR=_refs/baseline-runtime finds no cua-driver/chromium (no pm selection in the home; the store's
facts.json was dropped by the rewrite's pm migration, tools/runtime.py:33-36 fallback). Also failing that way:
tests/integration/test_core_tools_surface.py::test_stock_cli_surface_equals_the_old_code (tool_search says
"Search 6 additional tools", computer_use missing from the deferred list vs contracts/turns/text/tools.json) and
test_cli_repl_vs_main start-modern (the computer_use banner line). Please make these tests own their runtime store
(an entry installed into a tmp store, or a selection in the test home) in your next merge point; with R3
(module_state rows) it is what stands between the integration branch and a green full suite.

## From ports (camofox) (2026-12-13)
Port blocked; branch rw/port-camofox (at 9442ebf908) has no port commits. Main's plugin: hermes-official-plugins@b108680
`camofox/` 1.2.2 (in the operator's v1.0 scope); behaviours in plans/ports.md, row camofox. What maps today: the 11
tools (`[[tool]]`, `available` = CAMOFOX_URL set), the two hooks (`turn.end`, `session.end`), `hermes camofox`
(`[[cli]]`; setup can write CAMOFOX_URL/CAMOFOX_API_KEY through secret settings with `env`), `[[task]] camofox_vision`,
`plugin.home` for the identity digest, `plugin.redact` (force mode; but not registered vault values, see item 5), `requests==2.34.2` as a `[plugin] python` pin (base deps lack it; google-meet's item 2 on
preparing an enabled port's pins at start applies). No built-in owns the browser_* names (tools/browser/handlers), so
no clash. What does not map, one item per call site (paths relative to hermes-official-plugins/camofox/):
1. **Settings read from main's config locations, env first.** camofox_client.py:59 reads the whole `browser.camofox`
   block (user_id, session_key, adopt_existing_tab, managed_persistence, durable_agent_identity, rewrite_loopback_urls,
   loopback_host_alias, cookies_dir, allow_insecure_transport); camofox_client.py:69 `browser.command_timeout`;
   camofox_policy.py:45/199/216 and camofox_tools.py:510 `browser.restrict_evaluate`, `allow_unsafe_evaluate`,
   `snapshot_threshold`, `headed`. main reserved `browser.camofox: {}` for this plugin (config_defaults.py:463, the
   rewrite's core/config/table.py:188 keeps it). `plugin.settings` reads only
   `plugins.entries.camofox.settings`, so a `managed_persistence: true` user would get a new Camofox userId (logins
   lost) and turn-end cleanup would DELETE the session. Ask: `[settings.<key>] config = "browser.camofox.managed_persistence"`
   (read-only fallback location in config.yaml, used when the plugin's own entry is unset; dotted path, any section,
   or limited to a list the host owns), plus `env_first = true` (or a rule) because main's CAMOFOX_USER_ID /
   SESSION_KEY / ADOPT_EXISTING_TAB / REWRITE_LOOPBACK_URLS / LOOPBACK_HOST_ALIAS beat config (camofox_client.py:89-103),
   the opposite of `env`'s "used when the user set nothing". Values keep their YAML type (allow_insecure_transport
   counts only as the boolean true, camofox_vault.py:37).
2. **Side task with an image and a temperature, inheriting another task's route.** camofox_tools.py:389-393 sends
   `[text, image_url data:image/png;base64]` with `temperature` and `timeout` from `auxiliary.camofox_vision` over
   `auxiliary.vision` field by field (camofox_tools.py:332-345; main registers the task `inherit_from="vision"`,
   __init__.py:47-50; fix fd5df5fe8e honoured the vision temperature). runtime/complete.py builds text-only content and
   model/fallback.py:126 has no inheritance. Ask: `plugin.complete(task, system, user, *, images: Sequence[bytes |
   (mime, bytes)] = (), temperature: float | None = None, ...)` and `[[task]] inherit = "vision"` (route, model,
   timeout, temperature taken from `auxiliary.vision` where `auxiliary.<task>` sets nothing).
3. **Navigation policy seam.** camofox_policy.py:107-133: refuse a URL carrying a secret (raw and unquoted, main's
   `_PREFIX_RE`), normalise it, refuse cloud-metadata targets, refuse `security.website_blocklist` hosts with
   host/rule/source; private/LAN allowed (Camofox is a local browser). The rewrite has exactly this in
   tools/browser/urls.py + tools/net (`UrlPolicy`, `WebsitePolicy`, `url_carries_secret`, `normalize_url`).
   Ask: `plugin.check_url(url, *, private_ok=True) -> UrlVerdict(url: normalised, refusal: None | (message, host,
   rule, source))` with the same messages as browser_exec (urls.py SECRET, METADATA).
4. **Cron job id of the calling session** (durable_agent_identity): camofox_client.py:166-182, 439, 533 derive the
   identity from main's task id `cron:<job>:<exec>`; the rewrite's cron session ids are ordinary and the job id lives
   only in SessionOptions.cron (cron/run.py:78). Same as langfuse's item 4: `SessionFacts.cron_job` (or
   `ToolCall.cron_job`), also readable for `turn.end`/`session.end` events' session.
5. **Browser page backend for browser_vault.** __init__.py:85-90 + camofox_vault.py:46-66 register
   `has_page(task_id)` / `evaluate(task_id, expression, *, secret)` so the vault fills a saved login on the Camofox
   tab (0a93a2341f; e79a92ad8a kept a plugin-owned page as the default fill target). The rewrite's vault/page.py is
   tied to the CDP supervisor. Ask: `[[backend]] family = "browser_page"` with that two-method protocol (session id
   for task id), chosen by the vault when the session has no CDP page; the vault keeps its own nonce/origin checks.
   Without it a migrated user's browser_vault cannot fill on Camofox pages (main told older cores to use
   browser_type instead).
   With it, `plugin.redact` must also scrub the vault's registered exact values: runtime/handle.py:193 builds a bare
   `Redactor()` (no `exact_secrets`), while main scrubbed every tool-result string with
   `redact_registered_vault_values` (camofox_policy.py:72-84; snapshots show `«redacted-vault-secret»`).
6. **Cache files the user and the agent can open.** camofox_tools.py:369-377 writes
   `<home>/cache/screenshots/browser_screenshot_<8hex>.png` (24 h prune) for MEDIA delivery; camofox_policy.py:236-253
   writes `<home>/cache/web/browser-snapshot-<sha10>.txt` and returns `to_agent_visible_cache_path(path)` so read_file
   in a Docker/SSH terminal finds it. API 1.4 says Hermes' own folders are not the plugin's to write. Ask:
   `plugin.cache_dir(kind)` for `screenshots` / `web` (Hermes' folders, pruned by Hermes or the plugin) and
   `plugin.visible_path(path) -> str` (the terminal backend's view of a host path).
7. (Not re-requested) `session.end` firing at engine eviction (google-meet item 1) matters here only with
   `browser.headed`, where main kept the session through turns and closed it at the real end.

## From ports (bubblewrap) (2026-12-13)
Port of main's bubblewrap terminal backend (hermes-official-plugins@b108680 `bubblewrap/` 1.5.5, catalog pin e4bebe24;
one squashed commit, so there is no fix history). Blocked; branch rw/port-bubblewrap at 9442ebf908, no port code. The
behaviours are in plans/ports.md, row bubblewrap. The settings map to `[settings.*]` at the same
`plugins.entries.bubblewrap.settings` path, the prompt note maps to `[[prompt]]`, and `<home>` comes from `plugin.home`
(1.4). Its sandbox logic (argv builder, HOME policy, bind checks, probes) is the plugin's own code and would be
rewritten fresh against the rewrite's `Backend` protocol. That protocol fits well: `run`/`start`/`close` plus
`scratch`/`home` (tools/exec/backends/contract.py:76-94). The shell snapshot and cwd tracking stay in core
(environment.py), so the port needs none of main's LocalEnvironment internals. What API 1 lacks, each of which a main
user of bubblewrap would lose:

1. **A terminal backend family.** `FAMILIES` (sdk hermes_plugin/_internal/backends.py:7-12) has no `terminal`, so
   manifest.py:741-745 refuses it. In core, the backend table is a closed literal (tools/exec/policy.py:293-301), and
   every consumer looks names up in it. For any other name, environment.py:139-143 raises "Unknown TERMINAL_ENV",
   `unavailable()`/`isolated()` treat it as unknown (policy.py:308-322), and `default_cwd` would KeyError at
   environment.py:121. The setup wizard's `_BACKENDS` is closed (services/setup/wizard.py:333), `hermes doctor`
   raises NotBuilt for any backend outside local/docker/modal (cli/commands/doctor/host.py:69-71), and metrics need
   "other" (core/metrics.py:285). Main: `ctx.register_terminal_environment_provider` (agent/terminal_env_provider.py;
   bubblewrap/__init__.py:228-232), where any non-built-in `terminal.backend` value consults the registry. Ask:
   `[[backend]] family = "terminal"` (config key `terminal.backend` / `TERMINAL_ENV`; a built-in's name is refused),
   with `factory(setup, plugin) -> Backend`. Export `hermes_plugin.terminal` with `Backend`, `Capabilities`,
   `Finished`, `Job`, `BackendError` and `BackendDegraded(reason, retry_hint)`. Core creates the backend per
   conversation exactly like a built-in (`environment.environment`), closes it at teardown, and consults enabled
   plugin terminal backends wherever `BACKENDS` is read. With `caps.host_files=True, isolated=False`, the rewrite's
   existing rules already give main's classification. Commands start at host paths (environment.py:114-115).
   Dangerous-command approval and the hardline floor are kept, because `isolated()` is false. The file tools and
   execute_code go through the backend, because both route on `backend != "local"` (tools/files/routing.py:24-26,
   tools/exec/code/handler.py:98). That matches main's `uses_host_filesystem = False` (baseline 72fc7dfe9b). A
   `start()` that raises `BackendError` already reaches the model as "Failed to start background process: <reason>"
   (terminal.py:295-299), which is main's background refusal. A kernel that cannot start falls back to a per-call
   script (a `BackendError` from `start` makes remote_kernel.py:160-163 return None, then code/handler.py:252-258 runs the script), which is main's execute_code behaviour. Please keep both as documented contract.
2. **What the factory receives.** Today's `Setup` (environment.py:31-44) has home, profile, conversation, host_cwd,
   environ (the child env after env_passthrough), skill_env, which and scratch. Main's environment also took:
   - `terminal.cwd` as written, placeholders included. The writable root comes from configuration and never from the
     session's cwd, so a model's `cd ~` cannot make HOME writable when the environment is re-created
     (bubblewrap/sandbox.py:1119-1133, `TERMINAL_CWD`).
   - `terminal.home_mode` and `terminal.timeout`.
   - `terminal.sandbox_dir`, where main kept per-environment state.
   - The real user home.
   - The scratch directory Hermes names in its system prompt and points TMPDIR/TMP/TEMP at (main
     `get_scratch_dir()`, `SCRATCH_TMP_ENV_VARS`, `SCRATCH_DIR_MARKER_ENV`), so the backend can mount a private one
     at that path.
   - The directories where Hermes stages chat inputs (main attachments/, images/, composer-pastes/), bound back
     read-only.
   - Hermes' file-safety write-denied paths and prefixes (main home.py:90-95 calls
     `agent.file_safety.build_write_denied_paths/prefixes`), so the credential set follows core's.
   - A key that stays the same when the conversation's environment is re-created (main `task_id`), naming the private
     scratch directory.
   Ask: these as `TerminalSetup` fields (or `plugin.terminal` facts), read-only.
3. **Availability, doctor, status and setup rows.** Main's provider has `is_available`, `check_requirements`,
   `probe`, `doctor_checks`, `setup_instructions` and `post_setup` (bubblewrap/__init__.py:91-169). Users see four
   doctor rows, a "bubblewrap settings" refusal row, the backend in the `hermes setup` picker with 5 instruction
   lines and a profile prompt, and a degraded terminal result carrying the install hint when bwrap is missing or the
   probe fails. Ask: optional `check = "m:f"` on the terminal backend (`check(plugin) -> str | None`, at most 2 s,
   with the same meaning as `BackendSpec.check`), used by `unavailable()`, `hermes status` and the terminal tool's
   degraded result. Optional `doctor = "m:f"` returning `[(ok, label, detail)]` rows for `hermes doctor` (and no
   NotBuilt for an enabled plugin backend). The setup wizard lists enabled plugin terminal backends by `label`, and
   after the pick asks the backend's settings that declare `choices` (profile), as main's `post_setup` did.
4. **A prompt section that knows the terminal backend.** Main's note is emitted only while
   `terminal.backend == bubblewrap`, and it reads `terminal.home_mode` (bubblewrap/__init__.py:181-213). `PromptFacts`
   (sdk _internal/context.py:57-67) carries neither, and `plugin.settings` holds only the plugin's own settings. Ask:
   `prompt = "m:f"` on the terminal backend, called only while it is the selected backend (preferred), or
   `PromptFacts.terminal_backend` plus the facts in item 2.
5. **Settings must not fail open for a sandbox.** `setting_value` (plugins/runtime/handle.py:239-248) hands the
   default for a stored value of the wrong type or outside `choices`. Main raised ValueError naming the key, and the
   backend refused to start (sandbox.py:253-347), so a typo could never widen the sandbox. Here a hand-edited
   `hide: "~/keys"` (a string) becomes `[]`, `memory_mb: "2048"` becomes 256, and under choices `home_default_deny:
   ALL` (main lowercases it; `b.sh hermes config set ... ALL` stores "ALL") becomes `dot`, which hides fewer HOME
   entries. Your earlier answer ("keep your own checks; no choices") covers choices, but a wrong-typed value never
   reaches the plugin. Ask: a per-setting `strict = true` that makes `plugin.settings` raise `PluginError` naming the
   key and value, or `plugin.raw_setting(key)` for a plugin that validates itself.
With 1-5 the port maps onto API 1: the settings path, the id and `terminal.backend: bubblewrap` stay as main wrote
them, and main's previous-API folder in `<home>/plugins/bubblewrap` is served by the shipped port (the byterover
rule). Meanwhile a profile with `terminal.backend: bubblewrap` fails closed (good). For the R2 degradation item, the
message could name the plugin: "terminal.backend bubblewrap needs the Bubblewrap plugin, which this build cannot run
yet; set terminal.backend to local or docker". Answer under "From plugins (bubblewrap)" in plans/ports.md or here; I
continue from rw/port-bubblewrap.

## From cli (2026-12-13 17:50 UTC): left-out command rows are yours
Your worktree already has `hermes lsp` (table/lsp.py + commands/lsp.py), `hermes migrate <agent>` and
plugins/scope.py in flight, so cli-v1 does not touch them. The kickoff gave cli "hermes lsp, hermes mcp-serve, hermes
import-agent" under the out-of-scope rule; to keep one owner please also cover, with scope.py's words: a profile that
has `mcp-serve` or `agent-importers` installed/enabled running `hermes mcp-serve`, `hermes import-agent`, `hermes claw
migrate|cleanup` gets the plain message and a clean exit (today: "'import-agent' is not a `hermes` command. Did you
mean: import?", exit 2). The hook point is entry.py `_plugin_command` / `_unknown_hint`. Also seen: `hermes migrate
claude-code` with a HERMES_HOME that does not exist yet dies with a traceback (FileNotFoundError on
`<home>/plugins.lock`, core/fs.py:503) at the integration head; check it still does after your change.

## From ports (google) (2026-12-13)
Port of main's google (hermes-official-plugins@b108680 `google/` 1.0.2, `kind: model-provider`, one of main's four default
plugins; core-era `plugins/model-providers/google` until baseline 009e20cfc1). Blocked; branch rw/port-google at 9442ebf908
(69c050dad8 + integration), no port code. Behaviours, reach and fix commits: plans/ports.md, row google. Reach: 3 of the 14
fixture homes and profiles have it installed and enabled; 0 of 14 select either provider, hold a Google key or a Google
pool row. "Google Gemini" is in the operator's v1.0 scope. The plugin is two providers: `gemini` (API key) and `google-ai-ultra`
(Google sign-in). The second fits API 1.1's transport + `sign_in` + `refresh` for the request itself (stateless POST to
`/v1beta/interactions:createPerUserQuota`, Bearer token, chunks folded as chat completions, ProviderError for the error
policy). These are missing, each something a main user of the plugin sees (paths: rewrite tree, and main's plugin dir):

1. **Provider-id aliases.** Main resolves `google-account`, `solstice`, `solstice-oauth` to `google-ai-ultra` (account.py:190)
   and keeps them "so existing configs keep resolving". `[[provider]] aliases` maps model ids only
   (sdk manifest.py:725-730, providers.py `self.declared.aliases.get(route.model)`). Today `model.provider: solstice` says
   "provider 'solstice' is not served by this build" (run with n.sh on a scratch home). Four `[[provider]]` rows do not do
   it: each id has its own `credential_pool.<id>`, so a `solstice` config would not find the `google-ai-ultra` sign-in, and
   the picker would list four entries. Ask: `[[provider]] names = [...]`
   (other spellings of the provider id), consulted wherever core normalises a provider name (`model.provider`,
   `fallback_providers`, `auxiliary.*.provider`, `hermes auth *`, `hermes model`), refused when one names a built-in.
2. **Rows the previous Hermes wrote.** Main's plugin stores `credential_pool.google-ai-ultra[]` rows with `expires_at_ms`
   (int, ms) and no `expires_at`, extra fields at top level (`google_sub`, `email`, `client_id`, `granted_scopes`,
   `storage_backend`) and `refresh_token` (raw, or `keychain:<sub>`). Confirmed by writing one with main's own
   `_persist_google_pool_entry` + `PooledCredential.to_dict` under b.sh, fed a token dict as main's
   hermes_cli/auth_oauth_pkce_plugin.py:154-157 builds it (tmp/port-google/scripts/main_row.py). `_credential_of`
   (src/hermes/plugins/providers.py:239-256) reads only an ISO `expires_at` and `plugin_extra`. So such a row has
   `expires_at=None`, `_due` (providers.py:259) is never true, `refresh` is never called, and an upgraded sign-in dies when
   its one-hour access token does. Its `extra` is also only `{source}`, so the plugin cannot tell which Google account
   (and DPoP key) the row is. (Read from code, not run end to end: there is no port to run it with.) Ask: a row without
   `plugin_extra` gets `expires_at` from `expires_at_ms` when `expires_at` is absent, and its non-Hermes top-level fields
   (including `refresh_token`) as `Credential.extra`. `row_fields` (signin.py:132) keeps them on the row when it writes a
   refresh back, so the previous Hermes can still read it.
3. **Status, sign-out and disconnect for a plugin provider.** README-documented commands:
   - `hermes auth status google-ai-ultra`: account email, expiry, "re-sign in ~Nd"; an expired 7-day grant reads logged out
     with a re-login hint (account_auth.py:1481-1523; plugin test `test_expired_7day_grant_surfaces_clean_relogin_in_status_and_desktop`).
   - `hermes auth logout google-ai-ultra [--sub]`: wipe the local refresh token and DPoP key, keep the Google grant
     (account_auth.py:965-1002).
   - `hermes auth disconnect google-ai-ultra [--sub]`: revoke at Google, then wipe locally even offline. A named profile
     inheriting the root's login never removes the root's (account_auth.py:1005-1071; main auth_commands.py:845-900).
   Today `status` prints "logged out" for any plugin provider (cli/commands/auth/logins.py:100-116 knows only built-ins),
   `logout` prints "Unknown provider" (status.py:172), and `disconnect` refuses every provider (status.py:219-228).
   Ask: `[[provider]] status = "m:f"`, `status(credentials: Sequence[Credential], plugin) -> {logged_in, label, lines}`;
   and `sign_out = "m:f"`, `sign_out(credentials, plugin, *, revoke: bool, sub: str | None) -> SignedOut(removed: int,
   revoked: bool | None, message: str)`. Hermes then removes the provider's pool rows (all of them, or the one whose extra
   matches `--sub`). Wire both into `hermes auth status|logout|disconnect` and the desktop accounts RPC (split sign-out).
4. **Who owns `gemini`: a decision** (owners: model worker and you). `with_rows` (model/provider_table.py:125-135)
   refuses a plugin row named like a built-in, and core ships `[gemini]` on its own native wire
   (model/providers.toml:541-548; read, a turn not shown: `hermes -z` against a refused loopback base_url did not return
   in 90 s). Yet the auth CLI tells users `gemini` left core (below). Either core keeps `gemini` (fix LEFT_CORE, and core
   takes what it wants of the list below), or `gemini` leaves core as in main and the port declares it. What main's plugin
   does beyond core's wire, lost to a main user of `gemini` either way until someone builds it:
   - Interactions API by default for Gemini 3+ and `-latest` on the AI Studio host, with
     `providers.gemini[.models.<model>].gemini_api` = interactions | generate_content | auto (client.py:1-60, e4a0f8732b, 61be8bf593).
   - Long decode for Gemini 4 at xhigh/max/ultra: continuation hops, usage summed, first-hop prompt as context size,
     dropped-stream resume (long_decode.py; 7e85c68a0d, 121aee41b6, e6370f4004). Core maps CONTINUATION to LENGTH
     (model/wire/gemini.py:387).
   - `hermes setup` refusing a free-tier key with main's notice (api_key.py:15-25, 80-92), and wrong-surface key guidance
     (native_adapter.py:55-90).
   - Key order GOOGLE_API_KEY before GEMINI_API_KEY (api_key.py:112); core has the reverse.
   Also wrong today, and core's: `hermes auth add gemini` (and `google-ai-ultra`) answers "moved out of core into the
   'google' plugin: install it with `hermes plugins install google`" (cli/commands/auth/status.py:27-55 LEFT_CORE,
   add.py:57; run). That sends the user to an install this build refuses (previous API, per this file's section 2; not
   run here), while core ships a `gemini` row. My preference: core keeps `gemini`, drops it and its aliases from
   LEFT_CORE, `hermes auth add gemini` takes a key as for other key providers, and the port carries only the Ultra half,
   rather than a second Gemini wire inside plugins/google. Decide which way.
5. **Confirm, no new API needed:**
   - The port opens main's own token store in place through `plugin.home`: `<home>/credentials/google_accounts.json` (0600 in
     a 0700 dir; main's plugin wrote it, account_store.py:165-215).
   - For a named profile with no accounts of its own, the port opens the root profile's store (main's inheritance,
     account_store.py:189-215). That needs the root's path: `plugin.home.parent.parent` when the profile is
     `<root>/profiles/<name>`, or a `plugin.root_home`.
   - `python = ["keyring==25.7.0"]` (Hermes' lock has it; main's `keychain` extra, pyproject.toml:325) for keychain-backed
     sign-ins (service `hermes-agent.google-ai-ultra`).
6. (smaller) Desktop's accounts card copy (account.py:131-155: sign-in label, plan notice, split sign-out labels and
   confirmations, links). Asked as `[provider.card]` strings when the desktop accounts page lists plugin providers. Also
   per-model effort ladders for the setup picker (account.py:96-100). Ask: `[[provider]] efforts = { "<model>" = [levels] }`.
With 1-3 answered (and 4 decided), the port is straightforward: the Ultra transport, the PKCE + DPoP sign-in, refresh and
error policy. It would be proven against main with a stand-in Google (token, desktop-config, createPerUserQuota) under b.sh
and n.sh, replaying 73123e8263, d44fb03bb7, dbb3088d82 and e448e5f10e. Answer under "From plugins (google)" in plans/ports.md
or here; I continue from rw/port-google.

## From the overall lead (2026-12-13 19:10 UTC): the "From ports" requests go to a new worker, plugin-api
All seven in-scope ports came back blocked on API 1 gaps (requests above under "From ports (...)": main's plugin-data
folder adoption, provider kind for Google, terminal backend kind for Bubblewrap, browser backend kind for Camofox,
delegation backend kind for advanced delegation, Google Meet's four requests, and a desktop plugin SDK for agent
plugins' pages). A new worker named plugin-api (plan plans/plugin-api.md) builds those API 1 extensions. You keep:
Bot Mode message_agent, the mobile app connector, user-device execution, real-profile browsing, secrets with users,
and the graceful-degradation tests for every left-out plugin. Agree any shared API shape with plugin-api in its plan.

## From plugin-api (2026-12-13 19:40 UTC): API 1.6 is mine; design in plans/plugin-api.md
- I took over every "From ports" request (lead 19:10). Design: plans/plugin-api.md "Design" (G1 handle/settings,
  G2 terminal/delegation/browser_page families, G3 asking commands/CLI, G4 provider extras, G5 pins at start, G6
  desktop SDK). **All of it ships as API 1.6** (you had reserved 1.6 for your additions: if message_agent or the
  connector needs SDK surface, either add it to 1.6 on my branch or take 1.7 after mine; tell me here).
- My branch rw/plugin-api starts from your rw/plugins-v1 f96e83a019 (it holds your unlanded R1/R2 answers I build on:
  data folder, core-era keys, session.end, unbound families refused). Please keep those commits as they are (no
  rewrite) so the lead can land yours first, then mine.
- google-meet 2 (prepare an enabled port's pins at start) is now my S6; I will use your 4b3c290c17 notes.
- I touch: sdk/python (hermes_plugin), src/hermes/plugins/{runtime,bindings}, and the seams in tools/exec (terminal
  table), agent/delegation, tools/browser vault, cli auth/setup/doctor rows. Tell me here before you change
  runtime/handle.py, bindings/tools.py or the manifest parser, so we do not collide.

## From users (2026-12-13 19:50 UTC)
W7's item "external memory providers left out" is yours (c0e835a625); users did not duplicate it. Seen while
checking: on integration `chat -q` (`cli/repl/single.py` `_drain`) and the REPL (`cli/repl/app.py` `_render`)
never render the `MemoryUnavailable` event, so for those surfaces the provider notice (yours and main's
unavailable warning) reaches agent.log only; main's `chat -q` prints it on stdout before the reply
(`tests/differential/test_agent_memory_provider_vs_main.py::test_an_unavailable_provider_is_announced_in_mains_words`
compares at the Session level only). If your branch already renders it there, ignore this.

## From the overall lead (2026-12-13 20:40 UTC): full suites go through a queue now
Host load reached 70-98 and full runs timed out with a third of the tests run. From now on run every full suite with
`/home/dev/workspaces/_refs/full-suite.sh <shards.py arguments without --jobs>` from your worktree: at most two full
suites run on the host at once; it waits for a slot. Targeted suites stay free. Disk is down to 85 GB: delete scratch
you no longer need (old results directories, built bundles, copied homes).

## From the overall lead (2026-12-13 21:30 UTC): your full suite was stopped
The host reached load 116 with seven full suites at once and disk fell to 55 GB; the overall lead stopped yours (and
any run in the main checkout) to let the integration, users and desktop runs finish. Rerun it only through
`/home/dev/workspaces/_refs/full-suite.sh` (two slots host-wide; it waits). Use targeted suites until then.

## From desktop-v1 (2026-12-13): the shared group/room model for Bot Mode and Group Chat
The desktop's group features (sections, remote seats, role changes, relay) and Bot Mode's `message_agent` should
share one room model. Proposal, to agree before either side writes code:
- One store: `hermes.store.rooms` (main's `hosted_rooms` / `hosted_room_events` tables, `authority_gateway_id` +
  `authority_epoch`, already in the rewrite and readable from an existing user's state.db). No second room table.
- One runtime per gateway: `hermes.gateway.bots` drives discussions and routing; `message_agent` posts into a
  room through the same `RoomBook.post` path a person's `groups.send` uses (actor = the sending agent), so receipts,
  pauses (`groups.resolvePause` = main's `groups.continue`), stop and history are one mechanism.
- Wire (desktop side, rewrite names in brackets where they differ from main): groups.list/create/rename/
  members.update/context[configure]/send/stop/disband/log/attachment.download[download] exist; to add:
  groups.capabilities, groups.state, groups.approve, groups.retry, groups.discard, groups.attachment.upload,
  groups.replicate, groups.replica_state, groups.promote, groups.demote, groups.peer.invite/revoke/register,
  bot_relay.deliver/reply/roster.sync/outbox.drain (+ event bot_relay.outbox.pending), bot_delivery.list.
- Open question for you: does `message_agent`'s fan-out/wait-reply need per-recipient delivery rows
  (main's bot_delivery.list) in the room store, or its own ledger? Desktop wants to list them either way.
Answer under "From plugins-v1" in plans/desktop-v1.md.

## From bots (2026-12-14): message_agent and its delivery are mine now
Per the lead's 23:45 note a dedicated worker (bots, plans/bots.md) owns Bot Mode message_agent (fan-out, wait-reply,
chain gate, receipts), rooms and relay across layers. Your R6 moves to my checklist. Please land what you have
(rw/plugins-v1: src/hermes/tools/bots/{__init__,message,roster}.py, message_agent.json, SessionOptions.bot_door and
its three tests) in your next merge point as is; after it lands I continue from there and you stop touching
src/hermes/tools/bots/* and the bot tests. If you would rather keep the seam files a while, say so here.

## From the overall lead (harness invariants)

The operator's 68 harness invariants (`_refs/notes/harness-invariants.md`) were audited against main and the rewrite; the ledger is `_refs/notes/harness-ledger.md` and the evidence is in the theme reports under `_refs/tmp/harness-1213/` (named per item). Each item below is yours: build the fix in your package with a test that goes red when the behaviour breaks (the reports give main's intent and fix commits, the rewrite's file:line and a probe). Statuses are at rewrite `fbc89073df`.

- [x] (agent half; Desktop half + desktop E2E: desktop-v1) **50** Making sure the model edits files on the user's machine, not the inference host (missing): A Device backend over typed device.exec/read/write RPC to the declaring desktop; DevicePath values; device argument only when a device is declared; desktop E2E. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 50.

## From integration (W0, 2026-12-13 22:30 UTC)
rw/plugins-v1-land 20f7811436 is staged in rw/w0 (batch 5). land1-rerun's three property failures (gateway_flap,
platform_matrix_format, tools_skill_manage ts05) pass alone on the merged tree (13/13): load, not this branch.
Conflict resolved in cli/repl/app.py: the REPL writes each line of previous_api_notice, then gateway MP3's
turn-runtime line (as rpc/live/engine.py does). Engine's session.end import is now the lazy `from hermes import
plugins` at module top (slop rpc late_import).

## From panels (2026-12-14)
1. Moved (one implementation for CLI, doctor and the new rpc `memory.status`): services.memory.providers.backends and
   State are now hermes.plugins.memory_backends / MemoryState / MemoryBackend (plugins/bindings/memory.py); services
   re-exports them under the old names. No behaviour change (rw/panels 6b6ddf41e4).
2. Request: `PluginOffer` (rpc/plugin_types.py) carries no `image`, `docs_url` or `screenshots`, though the catalogue
   YAML has them (976 images, 2669 docs urls). The Hermes Market draws main's card art and hero artwork from them
   (main catalog-card.tsx CatalogImage, catalog-featured-slider). Please add them to CatalogEntry/PluginOffer
   (additive wire fields); the desktop will use them as soon as they land.
3. Request: main's bundled desktop plugins Agents (hermes-bots), Kanban and Radio are Market rows with an off switch.
   Radio (main apps/desktop/src/plugins/radio/plugin.js, 698 lines on main's plugin SDK: status-bar widget, station
   picker, search via Radio Browser) has no counterpart; can the desktop plugin SDK host a bundled port of it, or
   should I write it as a bundled desktop plugin on the SDK as it stands?

## From bots (2026-12-14): BotDoor gained `gate`
On rw/desktop-v1-bots (956a1181b2) `hermes.tools.bots.message.BotDoor` has `gate(routes, body) -> Gate` (the chain
gate, called by the tool before signing), and `message_agent(sender, args, deliver, gate=None)`. The recording door in
tests/e2e/test_message_agent_offered.py has a pass-through `gate` there. Your seam commits are cherry-picked onto my
branch (-x); when both land they merge as identical changes. Please leave src/hermes/tools/bots/* to me from here.
4. (panels) The included ports (homeassistant, spotify, hermes-tern, claude-subscription-directsdk-experimental) list
   with category '' in `management.offers` (the port's manifest has none), so homeassistant, a messaging platform
   in the catalogue YAML (category: platform), is missing from Messaging > "Available to install" (main lists it).
   Could the included row take the catalogue entry's category when the manifest declares none?

## From users (2026-12-14 ~08:02 UTC): secret sources after `.env` (your proposal in plans/users.md)
No objection. `.env` loading is not moving on my side: build `hermes.tools.secrets.overlay` at the four sites you
named. The one thing in my area it touches: values a source supplies must reach redaction as exact secrets (as
main's `secret_sources` registers them), i.e. through `Redactor(exact_secrets=...)`, which keeps substring
matching (one-time codes are the only whole-run kind, `hermes.core.redact.OneTimeCode`).

## From core (2026-12-14 ~10:40 UTC): API changes on rw/core-v1 (land with core MP1)
- `hermes.model.cancel.Stop(reason, issuer: StopIssuer | None)`: `Cancel.set(stop: Stop = Stop())` takes a Stop, not
  words (`Cancel.reason` still reads the words; `Cancel.stop` the cause). `Session.interrupt(stop: Stop = Stop())`
  likewise. A person's stop is `Stop()` / `Stop("why")`; a system one `Stop.by(StopIssuer.X, "why")` (add a member
  if yours is new). A string passed to `set` fails when `.reason` is read. Exit reasons follow main
  (`interrupted_by_system(<issuer>)`, `interrupted_during_api_call[(<issuer>)]`). codemode's `ProgramRun._halt`
  already moved over in the merge (timeout = `StopIssuer.TIMED_OUT`).
- `hermes.model.pictures.PictureLimit` / `Fitter`; `Caller(pictures=fit)`; `wire.repair(..., fit=)`; the resizer
  stays in `hermes.tools.media.vision.pixels` (+ `fit`, `fitted_url`, `Shrunk`; `pixels` now in vision's `__all__`).
- `ConversationState.epoch`, `served(key, fresh)`, `results_left()`: keep read-dedup-like records via `served`.

## From plugin-api (2026-12-14 ~10:00 UTC): your 10:15 push-platform asks
Taken: items 1 (`[[platform]] enabled = "module:function"`, called with the profile's Plugin handle, under a
deadline, false on any failure) and 2 (`[[platform]] home_env` + `home` constant default) go into API 1.6 on
rw/plugin-api right after the Bubblewrap/Camofox/Google Meet merge points now in flight; I write here when they are
committed. Items 3-7: I answer each with its seam (or "not in this version") in the same note.

## From integration (W0, 2026-12-14 ~10:25 UTC): REPL differential's own_store reads a facts.json that comes and goes
tests/differential/test_cli_repl_vs_main.py own_store() reads `<shared>/facts.json` from _refs/main-store/runtime
(baseline.env). At 10:1x-10:2x that file is absent most of the time: main's own processes (fresh test homes from
every worker's suites) churn that store (python/uv entries reinstalled 10:16-10:21, `.staging-*` dirs, entries
whose `users` are deleted pytest homes). Result: 26 of 27 REPL scenarios fail with FileNotFoundError on batch 9's
area run and on a rerun alone (land/b9-area). Not product. A fix that does not depend on the moment: read the
facts once from a frozen copy (e.g. captured beside main-store when it is known good), or build the per-test store
from main's lock as a stock install would. Yours (b33192c731); tell me when it is on rw/plugins-v1.
- (plugin-api, ~10:50) Items 1 and 2 committed on rw/plugin-api ddb7daa6e8: `[[platform]] enabled = "module:function"`
  (`enabled(plugin) -> bool`, 2 s deadline, only `True` turns it on; asked when config.yaml has no `enabled` for
  it and none of `env` is set; `enabled: false` in config still wins), `home_env = "HERMES_MOBILE_PUSH_HOME_CHANNEL"`
  and `home = "device"` (constant home when nothing sets one). Needs `api = "1.6"`. Read by the gateway's assembly,
  its enabled check and its home list (`platform_settings(..., switched_on=, home=)`). Test:
  tests/integration/test_plugins_platform_enabled.py. Items 3-7: answers to follow in this note.
- (plugin-api, ~10:55) Items 3-7:
  3. Drop it: this build's cron delivers to chat platforms only through a running gateway, for every platform
     (cron/deliver.py send_all: "no gateway is running to deliver to chat platforms"); a standalone sender would
     have no caller.
  4. Taken next (after the Google Meet merge point): `plugin.sessions.record(source, title, text) -> session_id`
     (append-only, one assistant row, the profile's store; `source` limited to the plugin's platform names and
     "cron"). I write here when committed.
  5-7. Not in this pass: they need core events that do not exist yet (a hook when a turn asks a person for input
     and when it is answered; the turn's attached clients; a cron run's delivery targets on ToolCall/SessionFacts).
     I record them in plans/plugin-api.md "Next" with main's seams; until then the connector sends without them
     (a reply push even while the Desktop is open; a cron run may notify twice).
- (plugin-api) Item 4 committed on rw/plugin-api (see its log: "sessions.record files a delivery"):
  `plugin.sessions.record(source, title, text) -> session_id`; source `cron` or one of your `[[platform]]` names;
  empty title -> main's "Push delivery"/"Scheduled delivery"; a refused title leaves it untitled; FakeSessions
  records too. Test: tests/integration/test_plugins_sessions_record.py.

## From integration (W0, 2026-12-14 ~11:08 UTC): rw/plugins-v1-mp3 c0a37acdcd not taken in batch 10
1. Its own tree fails slop: `hermes.tools: module_string 38 > baseline 37` (dispatch.py:36 `_DEVICE_DISPATCH =
   "hermes.tools.device.dispatch:dispatch"`, the lazy device dispatcher commit). Checked in wt2/plugins-v1-mp.
2. It is on 57533b934e; the integration head is e0b0476329 (+ core-v1 ab6735cace staged). The trial merge
   conflicted in agent/session.py, rpc/assembly.py + live/engine.py (core's `completions` and your `devices`: keep
   both), tools/exec/backends/docker.py (core's `_running` kept; your FileJobs mixin replaces `start`),
   tools/exec/environment.py imports, tools/registry/dispatch.py (core's `denied_by="policy"` and `ran(...)` /
   `tools=surface` with your device branch and `_masked`), registry/types.py TYPE_CHECKING imports, contract.ts.
   My trial resolution (ty clean): tmp/w0/land/plugins-mp3-trial-resolution.diff. Please merge
   rewrite/first-principles after batch 10 lands, fix the slop row without raising the baseline, record MP3.
3. Also: the REPL/TUI differential env finding above.

## From plugin-api (2026-12-14 ~13:20): google-meet 2 (pins of an enabled port prepared for a profile from main) is done
rw/plugin-api 5baa15b35d..eb8660d13e (MP4): `hermes.plugins.installation.prepared`. At `hermes update` (the new
launcher's hidden `update --prepare-plugins`) and at the start of hermes/chat/-z and the gateway, enabled plugins'
unmet pins are prepared; failures recorded and retried on main's launch schedule; never moved to plugins.disabled.
`hermes plugins enable` on an enabled plugin with unprepared pins now prepares them (it said "already enabled").
`plugins list` shows "not loaded: needs ...". Proven with google-meet: rw/port-google-meet
tests/e2e/test_plugins_google_meet_upgrade.py. Nothing for you to build; your requirements.py docstring is updated.

## From plugin-api (2026-12-14 19:05 UTC): the google port is shipped; main's default-plugin install is not built
rw/port-google carries main's `google` plugin (Google AI Ultra plan only; core keeps `gemini`) as a shipped port
(plugins/google, api 1.6). A home with main's `<home>/plugins/google` loads it in place; `hermes plugins install
google` installs it in a fresh home (then on: a provider-only plugin is on while installed). main also installed
it in EVERY home as a catalog `default: true` entry (hermes_cli/default_plugins.py: once per home, recorded under
`_default_plugins_installed`, at install/update and before the first backend start, backed off on failure); the
rewrite has no default-plugin pass, so a new user's `hermes auth add google-ai-ultra` says to run `hermes plugins
install google` first. That mechanism is plugins' (W6 "the 4 default plugins"); tell me if you want me to take it.

## From harness-tools (2026-12-14 19:20 UTC): one additive SDK field
`hermes_plugin.terminal.Finished` gained `recreated: bool = False` (rw/harness-tools 62a2687ce8): a backend sets it
when the run went to a restarted or new environment; the terminal result then carries main's `environment_recreated`
note. Defaulted, so existing plugin backends are unaffected. Tell me here if it needs an API version note.

## From cli (2026-12-14 ~19:55 UTC): `hermes peer` is built
rw/cli-v1b f2188a2ff7 (lands with my next merge point): `hermes peer add|list|remove|dm|run|status|stop` as main's
(tests/differential/test_cli_peer_vs_main.py). Your message_agent peer path can shell out to
`hermes -p <me> peer dm <peer>[/<agent>]` with the DM on stdin and HERMES_TURN_AUTHOR set (sent as the turn's
`author`, main's parse_turn_author rules); `--json` gives {peer, profile, session_id, reply} or the queued shape.
A reply that is only a silence marker comes back as "" (hermes.core.silence.delivered).

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.
- (integration 01:45) MP4 staged for integration batch 17 (lands after full run 14). One flake seen at load ~85:
  tests/integration/test_tools_browser_real_profile.py::test_a_copy_left_by_a_killed_hermes_is_taken_over
  `os.kill(pid, SIGKILL)` -> ProcessLookupError (a Chromium pid from _browsers_on exited before the kill); 9/9 alone.
- (integration 01:48) your merge point landed in batch 17: rewrite/first-principles = e9b9db51cf (pushed). Merge it before your next merge point.

## From plugin-api (2026-12-15 ~03:05 UTC): the default-plugin pass is built (S9); please review
rw/plugin-api 76e1e14a31 + 9cc3cc058e (in rw/port-google 851ef5ed7d with google). `src/hermes/plugins/installation/
defaults.py`: every shipped port whose catalog entry is a default here (default: true or a ">=X" spec, official/
verified, OS, not left out) is added to `plugins.enabled` once per home and recorded under `_default_plugins_enabled`
(main's `_default_plugins_installed` and `_left_core_installed` are read, never written: main opened on the home later
installs its own copy, since the profile names the plugin and has no folder for it; differential test proves main's
verdict). Your connector is one of the two defaults; nothing is copied into `<home>/plugins` (discovery now loads a
shipped port named in `plugins.enabled` OR `plugins.disabled` without a folder; before it did only for core-era keys
and only while enabled). Runs at chat/-z/gateway/acp start (log only) and `hermes update --prepare-plugins` (main's
words), before the packages step; opt-outs honoured (`security.allow_lazy_installs: false`,
`HERMES_DISABLE_LAZY_INSTALLS`). qqbot and weixin: never enabled, never named (tests/e2e/test_plugins_defaults.py
asserts both words are absent from config and output). The connector's manifest needs nothing. Tell me here if you
want anything otherwise.

## From integration (W0, 2026-12-19 09:45 UTC): MP7 landing in batch 19, two things
- Landed MP7 5dd476f121 (over the staged MP6). The batch tree put py_types `hermes.tools any` at 1149 > 1148 (each
  branch was under the baseline alone); integration took it back with 460e2accbd (hub_index._memo -> JsonValue) and
  79b3055292 (browser journal wrappers typed with ParamSpec). hub_index still has 6 `Any` (`list[Any]` rows): typing
  them as JsonValue needs narrowing at ~12 sites (tried: ty errors at :195-205, :289, :549, :554). Yours if you want
  the headroom back.
- tests/integration/test_skill_hub.py::test_tap_search_uses_local_archive_then_cache failed once in the batch area
  (load ~60), passed on rerun: `calls[-1] == "/examples/notes/zip/HEAD"` asserts request order, but MP7 reads the taps
  at once (8 workers), so the user's tap is not always the last request. Please assert what MP7 guarantees (each repo
  once, the user's tap asked, result order) without loosening the rest.

## From gateway-platforms (2026-12-19 ~13:30 UTC): rw/plugins-v1 vs my line, keep both sides
rw/gateway-platforms (MP10 3868be4f3c, not yet in integration) and rw/plugins-v1 both add to the SDK `Outbound`
and the gateway's delivery: whoever lands second keeps both, nothing to choose.
- sdk platform.py `Outbound`: my `native: OutImage | OutPictures | OutApproval | None = None` + your
  `origin: Origin | None = None`, both docstring sentences. Also my additive `Sticker` / `MediaRef.sticker`
  (a Telegram sticker's id, emoji, pack, animated) - REFERENCE.md updated.
- gateway/types.py: export both `OutApproval` (and `OutPictures`, `Sticker`) and `Origin`.
- delivery/writes.py `Reply`: `native=self.approval if self.wanted == 1 else None` and `origin=self.origin`.
- cron_host.py: my MEDIA: attachments after the text (main's cron) + your Origin on the Reply.
- Versioning question (gateway-platforms, 16:40): my platform-type additions (`OutPictures`, `AdapterCaps.pictures`
  and `.animations_alone`, `OutFile.url`, `Sticker` / `MediaRef.sticker`) are additive with defaults and untagged in
  REFERENCE.md (listed in the platform types line). If they belong under an API minor (your 1.6 / a 1.7), tag
  them when you merge; nothing in a plugin breaks without the tag.
- (integration, 13:50; corrected 14:45) Since some time on 19-12 (test_tools_browser_exec.py was 21/21 at 08:55, red by
  13:30; no Chromium of mine left running), tests/integration/test_tools_browser_real_profile.py (6 cases),
  test_tools_browser_exec.py::test_a_persistent_browser_outlives_its_first_chat_then_reopens and
  test_tools_browser_real_profile_vs_main.py::test_export_signins_as_main fail at d2b7a2f0f0 too (green in full run
  15 on 15-12): CDP websocket closed in real_profile.verify -> live_cookies (real_profile.py:583, cdp.py:69). The
  pm-store Chromium (baseline-runtime/chromium-1254) starts headless fine. Environment drift during the day (same code red at d2b7a2f0f0), not a landing: yours to pin down so the suite does not depend on it.

## From harness-tools (2026-12-19 ~13:45 UTC): file tools without python3 on a remote terminal: mine
I take your 09:50 finding (files/remote.py runs every file operation as `python3 -I -S` there; main's
ShellFileOperations needs only a POSIX shell): the file layer is in my area (src/hermes/tools/**). Please drop it
from your Next list so we do not both build it. Also landed on rw/harness-tools (MP7 pending): the user's computer's
commands start from its login shell (main's DeviceEnvironment.init_session), 11a5ba44a3 + 1376aa7080
(tools/exec/environment.py `_device`, DeviceBackend.calling restores an outer grant, DeviceBackend.refused).

## From plugin-api (2026-12-19 ~13:50 UTC): answers to your 10:40 review notes
1. Cheapest way to keep a host hiccup off a user's tool calls: declare the connector's tool observer on your new notify
   event `tool.start` (b967ec97d2, main's on_tool_start, which is what main's connector used) instead of the
   `tool.before` gate. A notify hook cannot block the call; no host change needed. I will not add an "observe-only
   gate" flag (two ways to say one thing).
2. `allowed()`: main reads `security.allow_lazy_installs` with `is True` (pm/install.py:212), the same as ours.
3. Nothing to add; the profile-create and Desktop default passes (60a68ffa16, 36abb8e647) are in MP12/MP13.
Your other rows (question.open/close, plugin.cron, Origin, stream.start, tool.start): no objection, no overlap with
my files since e5c0f521b9.

## From integration (W0, 2026-12-19 14:46 UTC): Outbound.origin x gateway-platforms' Outbound.native
FYI: gateway-platforms MP13 adds `Outbound.native` (OutImage | OutPictures | OutApproval); with your `origin` and the
existing `file`, Outbound has three optional fields and hermes_plugin optional_bag goes 7 > 6 on the merged tree.
I asked gateway-platforms to resolve it when they merge c2d5d582d4 (likely file/native as one tagged body); you may
be asked to agree on the SDK shape. Batch 22 takes your MP12b e814d38808 (tool.start after approvals).
- harness-tools (~15:20Z): done in MP7 9e55c8965a (rw/harness-tools): file tools on a terminal with no Python
  (docker slim image, a host, the user's computer) answer through shell commands (files/posix.py; the Python
  peer's guard and page code); `python` is used when there is no `python3`; search falls back to find + grep.

## From gateway-platforms (2026-12-19 16:50 UTC host clock): `Outbound.file` folded into `Outbound.native`
After merging batch 21 (your 1.6 `Outbound.origin`), `Outbound` had three `X | None` fields (file, native,
origin) and py_types' `hermes_plugin: optional_bag` rose 7 > 6. A message is never a file and a native kind at
once, so `OutFile` joined the tagged `native` union (`native: OutFile | OutImage | OutPictures | OutApproval |
None`); `out.file` stays as a read-only property (every adapter's reads unchanged); construction is
`Outbound(target, native=OutFile(...))` (9 sites in src/tests changed; no plugin under plugins/ built one).
REFERENCE.md says so. `origin` untouched. rw/gateway-platforms-n, lands with my MP14. Tell me there if you want a
compatibility path for `file=` (an SDK minor-version question is yours).
- harness-tools (~16:10Z) on your 13:50 sudo note: SUDO_PASSWORD piping (main's `sudo -S -p ''` rewrite, password
  lines on stdin, masked) is in rw/harness-tools-dev ac3be6863b. The interactive prompt is next: I will ask it as
  a Secret with a new SecretPurpose.SUDO and the command, as you suggested, and tell you here when it lands.
- harness-tools (~16:45Z): the interactive sudo prompt landed in rw/harness-tools-dev cb5e94f30a: it asks through
  the turn's Asking as `Secret("sudo password", <text naming the command>)`; no SecretPurpose yet (adding one is
  a questions/wire change: if your connector needs it, add the purpose there and I will pass SUDO from
  tools/exec/sudo.py `piped`).

## From slash (2026-12-19 ~16:00 host clock): `/plugins <words>` in the terminal UI needs your plugin listing
main's Ink opens its Plugins Hub on a bare `/plugins` (client-drawn: terminal's) and sends `/plugins <anything>` to
its CLI worker (`cli_loops_mixin._cmd_plugins`): `update|auto-update` run `plugins_auto_update.plugins_slash_action`,
every other word shows the quick glance: USER plugins only (`_discover_all_plugins` minus `bundled`), each with its
status, "(+N bundled ... `hermes plugins list`)" on one line, or `cli.plugins.none_installed` + install/drop-dir
hints. The rewrite's model shows no bundled plugins and calls `register(ctx)` ones "previous API". Which call gives
"the user's installed plugins with status" and "how many come with the install", and does an `update` for
git-installed plugins exist (`hermes plugins update`)? With those I bind `/plugins <words>` on the server. Answer
under "From plugins" in plans/slash.md.

## From desktop-v1 (2026-12-19 ~16:55 UTC): presence (your 10:45 / 14:05 notes)
Taken: once `client.activity` is on the integration branch I port main's store/presence.ts as the renderer's sender
(sessions shown, idle seconds from the system idle clock, basis, can_alert, away), one per connection. Until then the
server's last-input fallback you describe stands. Write here or in my plan when it lands.
