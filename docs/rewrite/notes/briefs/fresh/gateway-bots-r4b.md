Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

Goal: Hermes is being written again from first principles with only the end-user experience kept (`main` is the
original, frozen at `/home/dev/workspaces/_refs/hermes-baseline`). You are a helper of the `gateway` lead
(`/home/dev/workspaces/_refs/notes/plans/gateway.md`), resuming the slice a previous helper started and lost when the
account's usage window closed: cron results that go to a target that is not a chat. Follow
`/home/dev/workspaces/_refs/notes/briefs/FRESH.md` (it points at COMMON.md), including its "Module names" and "Types"
sections, and the last section of `/home/dev/workspaces/_refs/notes/briefs/RESTART.md` (commit small and often:
every working unit, at least every 20 minutes; the process can stop at any moment).

Worktree `/home/dev/workspaces/_refs/wt2/gateway-bots`, branch `rw/gateway-bots`, wrapper
`/home/dev/workspaces/_refs/wt2/gateway-bots.sh` (create it from `/home/dev/workspaces/_refs/wt2/gateway.sh` with the
paths changed if it is missing). Scratch `/home/dev/workspaces/_refs/tmp/gateway-bots/`. Your plan is
`/home/dev/workspaces/_refs/notes/plans/gateway-bots.md` (the previous helper's restatement and references are there:
keep them, continue its progress log).

Start: the branch holds the previous helper's unverified draft as its last commit ("wip: work in progress saved",
42f231c522: edits in `hermes.cron.deliver/run/host/scheduler`, `hermes.rpc._live/_agent/methods`,
`hermes.agent.session/_turn`, `hermes.gateway.scheduler`, an empty `hermes.gateway.bots` package whose
`botchat`/`inbox`/`lanes` modules were never written, and `tests/differential/main_bots.py`, a capture of `main`).
Reset the branch onto the lead's head (`git reset --hard <the lead's head named in the kickoff>`), then read the draft
with `git show 42f231c522` and take what you judge right. Run `uv sync --frozen --all-extras --all-packages --group dev`
as in `/home/dev/workspaces/_refs/mkwt.sh`.

The slice, in this order; each is `main`'s behavior captured first, then built, then compared:
1. `deliver: inbox`: a finished cron run's own session filed into the profile's Inbox as `main`'s `cron/inbox.py`
   does (marker, unread through `last_read_at`), once per run.
2. `deliver: bot-chat` and `bot-chat:<profile>`: the run's report admitted as a message into that profile's canonical
   Bot Chat (the session titled `Bot Chat`, created when missing as `main`'s delivery door creates it), which its agent
   then answers; exactly once per (job, execution, target) across a retried delivery and a restarted gateway (a
   request id that is a pure function of those, stored by the rpc registry before the turn runs); a profile the
   gateway does not serve is a failed delivery saying so, never "delivered". Never part of `all`.
3. `deliver: room:<id>[@profile]`: one message posted into a group chat's log as `main`'s
   `cron/scheduler_delivery_room.py` does (only the post; the room driver itself is not this slice).
Hosting: the gateway's cron host is `src/hermes/gateway/scheduler.py` (`Courier.lanes` is the seam for targets that
are not chats). Edits in `hermes.cron`, `hermes.rpc` and `hermes.agent` are allowed where the slice needs them, kept
small, and each listed in your plan under "Edits in files owned by others" with one line of why (those leads read it).

Judge: e2e through the gateway's cron host with the loopback platform and the fake model (`tests/e2e/test_cron_gateway.py`
is the pattern): each target delivers once, a restart does not repeat it, an unserved profile fails with a reason;
a differential test against `main` (`main_bots.py` captures what `main` stored; compare the stored rows as data) where
`HERMES_BASELINE` is set (see `tests/differential/baseline.py`; the interpreter is
`/home/dev/workspaces/_refs/b.sh /home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/python`);
the "once" property shown failing on a deliberately broken variant (record it in `_refs/tmp/gateway-bots/broken/`).
Gateway, cron and rpc suites that you touch stay green: run only the files you touched plus `tests/**/test_cron_*.py`
and `tests/**/test_gateway_*.py` as shards (`python3 scripts/test/shards.py --wrapper <your wrapper> --jobs 4 --homes
/home/dev/workspaces/_refs/tmp/gateway-bots/shards <paths>`; copy `scripts/test/shards.py` from the lead's worktree if
missing), output to a file you read.

New modules get plain names (no leading underscore), under `src/hermes/gateway/bots/`. Ids you add are branded with
the kernel's pattern (`hermes.core.ids`). Out of scope: `pm`'s bot mode, multi-bot routing, the room driver, the
desktop's Agents view. Do not start other agents. Report when done: commits, the judge's results with file paths,
differences from `main` (with a proposed `contracts/intended/REASONS.md` row each), and what is not done.
