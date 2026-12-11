"""`hermes cron`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import SUPPRESS, A, Args, C, S, T


class Cron(Args):
    cron_command: Annotated[str | None, S(dest='cron_command')]
    accept_hooks: Annotated[bool | None, A('--accept-hooks', action='store_true', default=SUPPRESS, help='Auto-approve unseen shell hooks without a TTY prompt (equivalent to HERMES_ACCEPT_HOOKS=1 / hooks_auto_accept: true).')]


class CronList(Args):
    all: Annotated[bool, A('--all', action='store_true', help='Include disabled and completed jobs')]


class CronCreate(Args):
    schedule: Annotated[str, A('schedule', help="Schedule like '30m', 'every 2h', or '0 9 * * *'")]
    prompt: Annotated[str | None, A('prompt', nargs='?', help='Optional self-contained prompt or task instruction')]
    name: Annotated[str | None, A('--name', help='Optional human-friendly job name')]
    deliver: Annotated[str | None, A('--deliver', help="Delivery target: origin, local, telegram, discord, signal, platform:chat_id, or bot-chat[:profile] (inject output into a local profile's canonical Bot Chat as a message the bot responds to), or room:<room_id>[@profile] (post into a Group Chat; wakes only the Bots it @mentions)")]
    failure_deliver: Annotated[str | None, A('--failure-deliver', help="Override target for FAILURE notices only (same grammar as --deliver). 'local' suppresses failure notices entirely; run state stays visible in `hermes cron list`. Omit = failures follow --deliver.")]
    repeat: Annotated[int | None, A('--repeat', type=int, help='Optional repeat count')]
    catch_up: Annotated[bool | None, A('--catch-up', type=T('hermes.cli.types:on_off'), help="Runs missed while the machine was off: 'on' runs once on return, 'off' skips them (each is booked as a 'missed' row in `hermes cron runs`). Default: cron.catch_up_missed for recurring jobs; one-shots skip.", metavar='{on,off}')]
    wrap_response: Annotated[bool | None, A('--wrap-response', action='store_const', const=True, help="Wrap this job's output in the cron header/footer ('Cronjob Response: ...' / 'To stop or manage this job...'), overriding the global cron.wrap_response."), A('--no-wrap-response', action='store_const', const=False, help="Deliver this job's output raw, without the cron header/footer.", dest='wrap_response')]
    skills: Annotated[list[str] | None, A('--skill', action='append', help='Attach a skill. Repeat to add multiple skills.', dest='skills')]
    script: Annotated[str | None, A('--script', help="Path to a script under ~/.hermes/scripts/. Default mode: script stdout is injected into the agent's prompt each run. With --no-agent: the script IS the job and its stdout is delivered verbatim. .sh/.bash files run via bash, everything else via Python.")]
    no_agent: Annotated[bool, A('--no-agent', action='store_true', help='Skip the LLM entirely — run --script on schedule and deliver its stdout directly. Empty stdout = silent. Classic watchdog pattern (memory alerts, disk alerts, CI pings).')]
    monitor_script: Annotated[str | None, A('--monitor-script', help='Monitor mode: path to a cheap source script under ~/.hermes/scripts/ that runs each tick BEFORE the agent. Unchanged output (exact-bytes hash) suppresses the agent run entirely; changed output injects a MONITOR CHANGE DETECTED diff into the prompt. Script output must be stable (no timestamps). Mutually exclusive with --monitor-url; incompatible with --no-agent.')]
    monitor_url: Annotated[str | None, A('--monitor-url', help='Monitor mode: http(s) URL fetched with a bounded GET each tick instead of a script. Same hash-suppression semantics as --monitor-script.')]
    workdir: Annotated[str | None, A('--workdir', help='Absolute path for the job to run from. Injects AGENTS.md / CLAUDE.md / .cursorrules from that directory and uses it as the cwd for terminal/file/code_exec tools. Omit to preserve old behaviour (no project context files).')]
    model: Annotated[str | None, A('--model', help="Pin this job to a specific inference model (user-owned; the agent's cronjob tool cannot set this). Omit to follow cron.model, then the main agent model (`hermes model`), at fire time.")]
    pinned: Annotated[bool | None, A('--pin', action='store_true', default=None, help='Lock the CURRENT main agent model (and its provider) onto this job so later `hermes model` changes never touch it. Ignored when --model is given.', dest='pinned')]
    model_provider: Annotated[str | None, A('--provider', help="Inference provider paired with --model (e.g. 'openrouter', 'nous').", dest='model_provider')]
    reasoning_effort: Annotated[str | None, A('--reasoning-effort', help="Pin this job's reasoning (thinking) effort: none, minimal, low, medium, high, xhigh, max, or ultra. Overrides agent.reasoning_effort and agent.reasoning_overrides for this job; unsupported levels are clamped by the provider at request time. Omit to follow config.")]
    interpreter: Annotated[str | None, A('--interpreter', help="Absolute or ~ path to a Python in your own venv (e.g. ~/venvs/report/bin/python) for a .py --script / --monitor-script, so it can import packages Hermes does not ship. .sh/.bash still run under bash. Omit to use Hermes' Python.")]
    timezone: Annotated[str | None, A('--timezone', help="IANA zone for this job's schedule (e.g. Asia/Hong_Kong), so the cron expression is read as THAT zone's wall clock whatever the profile's timezone is. Omit to inherit the profile timezone.")]
    grace_minutes: Annotated[str | None, A('--grace-minutes', help='Catch-up window override in minutes (0-1440) for a cron schedule. Default: half the period, clamped to 2-120 minutes. 0 = never catch up (a missed occurrence is skipped, not run late).')]
    continuity: Annotated[bool | None, A('--continuity', action='store_const', const=True, help="Each run wakes up with the job's own previous output injected into its prompt, so it can dedupe against what was already reported and continue where the last run left off (scouts, monitors, incremental digests). First run is unchanged.")]
    paused: Annotated[bool, A('--paused', action='store_true', help='Create disabled in one write; resume to schedule, or explicitly run now.')]
    paused_reason: Annotated[str | None, A('--paused-reason', help='Auditable reason; requires --paused.')]


class CronEdit(Args):
    job_id: Annotated[str, A('job_id', help='Job ID to edit')]
    schedule: Annotated[str | None, A('--schedule', help='New schedule')]
    prompt: Annotated[str | None, A('--prompt', help='New prompt/task instruction')]
    name: Annotated[str | None, A('--name', help='New job name')]
    deliver: Annotated[str | None, A('--deliver', help='New delivery target')]
    failure_deliver: Annotated[str | None, A('--failure-deliver', help="Override target for failure notices (same grammar as --deliver; 'local' suppresses; '' clears the override)")]
    repeat: Annotated[int | None, A('--repeat', type=int, help='New repeat count')]
    catch_up: Annotated[bool | None, A('--catch-up', type=T('hermes.cli.types:on_off'), help="Runs missed while the machine was off: 'on' runs once on return, 'off' skips them (each is booked as a 'missed' row in `hermes cron runs`). Default: cron.catch_up_missed for recurring jobs; one-shots skip.", metavar='{on,off}')]
    wrap_response: Annotated[bool | str | None, A('--wrap-response', action='store_const', const=True, help="Wrap this job's output in the cron header/footer ('Cronjob Response: ...' / 'To stop or manage this job...'), overriding the global cron.wrap_response."), A('--no-wrap-response', action='store_const', const=False, help="Deliver this job's output raw, without the cron header/footer.", dest='wrap_response'), A('--inherit-wrap-response', action='store_const', const='inherit', help="Remove this job's override so it follows the global cron.wrap_response again.", dest='wrap_response')]
    skills: Annotated[list[str] | None, A('--skill', action='append', help="Replace the job's skills with this set. Repeat to attach multiple skills.", dest='skills')]
    add_skills: Annotated[list[str] | None, A('--add-skill', action='append', help='Append a skill without replacing the existing list. Repeatable.', dest='add_skills')]
    remove_skills: Annotated[list[str] | None, A('--remove-skill', action='append', help='Remove a specific attached skill. Repeatable.', dest='remove_skills')]
    clear_skills: Annotated[bool, A('--clear-skills', action='store_true', help='Remove all attached skills from the job')]
    script: Annotated[str | None, A('--script', help="Path to a script under ~/.hermes/scripts/. Pass empty string to clear. With --no-agent the script IS the job; otherwise its stdout is injected into the agent's prompt each run.")]
    no_agent: Annotated[bool | None, A('--no-agent', action='store_const', const=True, help='Enable no-agent mode on this job (requires --script or an existing script on the job).'), A('--agent', action='store_const', const=False, help='Disable no-agent mode on this job (reverts to LLM-driven execution).', dest='no_agent')]
    continuity: Annotated[bool | None, A('--continuity', action='store_const', const=True, help="Turn on run-to-run continuity: each run sees the job's own previous output (dedupe, continue where it left off)."), A('--no-continuity', action='store_const', const=False, help='Turn off run-to-run continuity (other context_from job refs are preserved).', dest='continuity')]
    monitor_script: Annotated[str | None, A('--monitor-script', help='Set/replace the monitor source script (see `hermes cron create --monitor-script`). Pass empty string to clear.')]
    monitor_url: Annotated[str | None, A('--monitor-url', help='Set/replace the monitor source URL. Pass empty string to clear.')]
    workdir: Annotated[str | None, A('--workdir', help='Absolute path for the job to run from (injects AGENTS.md etc. and sets terminal cwd). Pass empty string to clear.')]
    model: Annotated[str | None, A('--model', help="Pin this job to a specific inference model (user-owned; the agent's cronjob tool cannot set this). Pass empty string to clear the pin and follow cron.model, then the main agent model.")]
    pinned: Annotated[bool | None, A('--pin', action='store_true', default=None, help='Lock the CURRENT main agent model (and its provider) onto this job.', dest='pinned', mutex=1), A('--unpin', action='store_false', help="Release the job's model pin so it follows the main agent model again.", dest='pinned', mutex=1)]
    model_provider: Annotated[str | None, A('--provider', help='Inference provider paired with --model. Pass empty string to clear.', dest='model_provider')]
    reasoning_effort: Annotated[str | None, A('--reasoning-effort', help="Pin this job's reasoning (thinking) effort: none, minimal, low, medium, high, xhigh, max, or ultra. Pass empty string to clear the pin and follow config resolution.")]
    interpreter: Annotated[str | None, A('--interpreter', help="Absolute or ~ path to a Python for a .py script / monitor script. Pass empty string to clear (back to Hermes' Python).")]
    timezone: Annotated[str | None, A('--timezone', help="IANA zone for this job's schedule. Pass empty string to clear the pin (back to the profile timezone); next_run_at is recomputed in the new zone.")]
    grace_minutes: Annotated[str | None, A('--grace-minutes', help='Catch-up window override in minutes (0-1440). 0 = never catch up. Pass empty string to restore the computed window.')]


class CronPause(Args):
    job_id: Annotated[str, A('job_id', help='Job ID to pause')]


class CronResume(Args):
    job_id: Annotated[str, A('job_id', help='Job ID to resume')]
    run_at: Annotated[str | None, A('--at', help='Re-arm at an ISO-8601 time', dest='run_at')]
    run_now: Annotated[bool, A('--run-now', action='store_true', help='Re-arm to run now')]


class CronRun(Args):
    job_id: Annotated[str, A('job_id', help='Job ID to trigger')]
    accept_hooks: Annotated[bool | None, A('--accept-hooks', action='store_true', default=SUPPRESS, help='Auto-approve unseen shell hooks without a TTY prompt (equivalent to HERMES_ACCEPT_HOOKS=1 / hooks_auto_accept: true).')]


class CronCancel(Args):
    job_id: Annotated[str, A('job_id', help='Job ID whose in-flight run to stop')]
    reason: Annotated[str | None, A('--reason', help='Optional note recorded with the cancelled run')]


class CronRemove(Args):
    job_id: Annotated[str, A('job_id', help='Job ID to remove')]


class CronRuns(Args):
    job_id: Annotated[str | None, A('job_id', nargs='?', help='Optional job ID filter')]
    limit: Annotated[int, A('--limit', default=20, type=int, help='Rows to show (1-500)')]


class CronIncidents(Args):
    state: Annotated[str | None, A('--state', choices=['detected', 'alerted', 'resolved', 'closed'], help='Filter incidents by lifecycle state')]
    incident_action: Annotated[str, A('incident_action', nargs='?', default='list', choices=['list', 'ack'], help='Action (default: list)')]
    incident_id: Annotated[str | None, A('incident_id', nargs='?', help='Incident ID to acknowledge (ack)')]


class CronNotepad(Args):
    job_id: Annotated[str, A('job_id', help='Job ID the notepad belongs to')]
    notepad_action: Annotated[str, A('notepad_action', nargs='?', default='list', choices=['get', 'set', 'delete', 'list'], help='Action (default: list)')]
    key: Annotated[str | None, A('key', nargs='?', help='Notepad key (get/set/delete)')]
    value: Annotated[str | None, A('value', nargs='?', help='Value to store (set)')]


class CronTick(Args):
    accept_hooks: Annotated[bool | None, A('--accept-hooks', action='store_true', default=SUPPRESS, help='Auto-approve unseen shell hooks without a TTY prompt (equivalent to HERMES_ACCEPT_HOOKS=1 / hooks_auto_accept: true).')]


NODES = (
    C(('cron',),
      handler='hermes.cli.commands.cron:main',
      help='Cron job management',
      description='Manage scheduled tasks',
      arguments=Cron),
    C(('cron', 'list'),
      handler='hermes.cli.commands.cron:cron_list',
      help='List scheduled jobs',
      arguments=CronList),
    C(('cron', 'create'),
      handler='hermes.cli.commands.cron:cron_create',
      aliases=('add',),
      help='Create a scheduled job',
      arguments=CronCreate),
    C(('cron', 'edit'),
      handler='hermes.cli.commands.cron:cron_edit',
      help='Edit an existing scheduled job',
      groups=(False, ),
      arguments=CronEdit),
    C(('cron', 'pause'),
      handler='hermes.cli.commands.cron:cron_pause',
      help='Pause a scheduled job',
      arguments=CronPause),
    C(('cron', 'resume'),
      handler='hermes.cli.commands.cron:cron_resume',
      help='Resume a paused job',
      arguments=CronResume),
    C(('cron', 'run'),
      handler='hermes.cli.commands.cron:cron_run',
      help='Run a job on the next scheduler tick',
      arguments=CronRun),
    C(('cron', 'cancel'),
      handler='hermes.cli.commands.cron:cron_cancel',
      help="Stop a job's live run (its schedule is untouched)",
      arguments=CronCancel),
    C(('cron', 'remove'),
      handler='hermes.cli.commands.cron:cron_remove',
      aliases=('rm', 'delete'),
      help='Remove a scheduled job',
      arguments=CronRemove),
    C(('cron', 'status'),
      handler='hermes.cli.commands.cron:cron_status',
      help='Check if cron scheduler is running'),
    C(('cron', 'runs'),
      handler='hermes.cli.commands.cron:cron_runs',
      aliases=('history',),
      help='Show durable execution attempts',
      arguments=CronRuns),
    C(('cron', 'incidents'),
      handler='hermes.cli.commands.cron:cron_incidents',
      help='List or acknowledge durable cron failure incidents',
      arguments=CronIncidents),
    C(('cron', 'notepad'),
      handler='hermes.cli.commands.cron:cron_notepad',
      help="Read/write a job's durable notepad (persistent KV across runs)",
      arguments=CronNotepad),
    C(('cron', 'doctor'),
      handler='hermes.cli.commands.cron:cron_doctor',
      help='Check scheduled jobs for common health issues'),
    C(('cron', 'tick'),
      handler='hermes.cli.commands.cron:cron_tick',
      help='Run due jobs once and exit',
      arguments=CronTick),
)
