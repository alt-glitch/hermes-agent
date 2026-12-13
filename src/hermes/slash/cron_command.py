"""`/cron` in the terminal UI and the desktop: `main`'s classic CLI `/cron` (hermes_cli/cli_cron_lines.py
`cron_command_lines`, which its terminal UI ran through its private CLI): the overview card and the jobs, the list,
and each store write, over the same scheduling tool the agent and `hermes cron` call (`cronjob_manage`)."""

import json
import shlex
from collections.abc import Callable
from typing import Any

from hermes.core.config.store import Config
from hermes.cron import display
from hermes.slash.reply import Call, Host, Reply

type Api = Callable[..., dict[str, Any]]


def _api(host: Host) -> Api:
    """One `cronjob_manage` action as the CLI runs it (`main`'s `_cron_api`): its JSON answer as a dict."""
    from hermes.tools.registry.types import ConversationState, ToolContext
    from hermes.tools.scheduling.tool.manage import cronjob_manage

    tool = ToolContext(home=host.home, cwd=host.home.path, environ=host.environ, config=Config(dict(host.config)),
                       session_id="cli", platform="cli", state=ConversationState(), async_delivery=False)

    def call(**args: Any) -> dict[str, Any]:
        return json.loads(cronjob_manage({key: value for key, value in args.items() if value is not None}, tool))

    return call


def _lines(text: str, pad: str) -> list[str]:
    return [f"{pad}{line}" if line else "" for line in text.splitlines()]


def _overview(t: Callable[..., str], api: Api) -> list[str]:
    """Bare `/cron`: the command card, then the current jobs."""
    out = ["", "+" + "-" * 68 + "+", "|" + t("cli.commands.cron.overview_title").center(68) + "|",
           "+" + "-" * 68 + "+", "", f"  {t('cli.commands.cron.overview_commands')}",
           *_lines(t("cli.commands.cron.overview_usage"), "    "), ""]
    result = api(action="list")
    jobs = result.get("jobs", []) if result.get("success") else []
    if not jobs:
        return [*out, f"  {t('cli.commands.cron.no_jobs_hint')}", ""]
    out += [f"  {t('cli.commands.cron.current_jobs')}", "  " + "-" * 63]
    for job in jobs:
        out.append(f"    {job['job_id'][:12]:<12} | {job['schedule']:<15} | {job.get('repeat', '?'):<8}")
        if job.get("skills"):
            out.append(f"      {t('cli.commands.cron.skills', skills=', '.join(job['skills']))}")
        out.append(f"      {job.get('prompt_preview', '')}")
        if job.get("next_run_at"):
            label, value = display.next_run(job)
            out.append(f"      {t('cli.commands.cron.next_short') if label == 'Next run' else label}: {value}")
        out.append("")
    return [*out, ""]


def _list(t: Callable[..., str], api: Api, include_disabled: bool) -> list[str]:
    """`/cron list [--all]`."""
    result = api(action="list", include_disabled=include_disabled)
    jobs = result.get("jobs", []) if result.get("success") else []
    if not jobs:
        return [t("cli.commands.cron.no_jobs")]
    out = ["", t("cli.commands.cron.list_header"), "-" * 80]
    for job in jobs:
        schedule = f"{job['schedule']} [{job['timezone']}]" if job.get("timezone") else job["schedule"]
        out += [f"  {t('cli.commands.cron.id', job_id=job['job_id'])}",
                f"  {t('cli.commands.cron.name', name=job['name'])}",
                f"  {t('cli.commands.cron.state', state=job.get('state', '?'))}",
                f"  {t('cli.commands.cron.schedule_repeat', schedule=schedule, repeat=job.get('repeat', '?'))}",
                "  {}: {}".format(*display.next_run(job)) if job.get("next_run_at")
                else f"  {t('cli.commands.cron.next_run_na')}"]
        if job.get("skills"):
            out.append(f"  {t('cli.commands.cron.skills', skills=', '.join(job['skills']))}")
        out.append(f"  {t('cli.commands.cron.prompt', prompt=job.get('prompt_preview', ''))}")
        if job.get("last_run_at"):
            status = job.get("last_status") or "?"
            if status == "delivery_failed" and job.get("last_delivery_error"):
                status = t("cli.commands.cron.status_delivery_failed", error=job["last_delivery_error"])
            elif status == "error" and job.get("last_error"):
                status = t("cli.commands.cron.status_error", error=job["last_error"])
            out.append(f"  {t('cli.commands.cron.last_run', when=job['last_run_at'], status=status)}")
        out.append("")
    return out


_BOOL_FLAGS = {"--clear-skills": "clear_skills", "--all": "all"}
_LIST_FLAGS = {"--skill": "skills", "--add-skill": "add_skills", "--remove-skill": "remove_skills"}
_VALUE_FLAGS = {"--name": "name", "--deliver": "deliver", "--prompt": "prompt", "--schedule": "schedule"}


def _skills(values: list[str]) -> list[str]:
    """Stripped, without empties, each once in order."""
    out: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _flags(tokens: list[str]) -> dict[str, Any] | None:
    """`main`'s `/cron` flags (None for a `--repeat` that is not an integer). A flag missing its value is a word."""
    opts: dict[str, Any] = {"name": None, "deliver": None, "repeat": None, "prompt": None, "schedule": None,
                            "skills": [], "add_skills": [], "remove_skills": [], "clear_skills": False, "all": False,
                            "positionals": []}
    i = 0
    while i < len(tokens):
        token, has_value = tokens[i], i + 1 < len(tokens)
        if token in _BOOL_FLAGS:
            opts[_BOOL_FLAGS[token]] = True
            i += 1
        elif token in _LIST_FLAGS and has_value:
            opts[_LIST_FLAGS[token]].append(tokens[i + 1])
            i += 2
        elif token == "--repeat" and has_value:
            try:
                opts["repeat"] = int(tokens[i + 1])
            except ValueError:
                return None
            i += 2
        elif token in _VALUE_FLAGS and has_value:
            opts[_VALUE_FLAGS[token]] = tokens[i + 1]
            i += 2
        else:
            opts["positionals"].append(token)
            i += 1
    return opts


def _add(t: Callable[..., str], api: Api, opts: dict[str, Any]) -> list[str]:
    positionals = opts["positionals"]
    if not positionals:
        return [t("cli.commands.cron.usage_add")]
    schedule = opts["schedule"] or positionals[0]
    prompt = opts["prompt"] or " ".join(positionals[1:])
    skills = _skills(opts["skills"])
    if not prompt and not skills:
        return [t("cli.commands.cron.need_prompt_or_skill")]
    result = api(action="create", schedule=schedule, prompt=prompt or None, name=opts["name"], deliver=opts["deliver"],
                 repeat=opts["repeat"], skills=skills or None)
    if not result.get("success"):
        return [t("cli.commands.cron.create_failed", error=result.get("error"))]
    out = [t("cli.commands.cron.created", job_id=result["job_id"]),
           f"  {t('cli.commands.cron.schedule', schedule=result['schedule'])}"]
    if result.get("skills"):
        out.append(f"  {t('cli.commands.cron.skills', skills=', '.join(result['skills']))}")
    return [*out, f"  {t('cli.commands.cron.next_run', value=result['next_run_at'])}"]


def _edit(t: Callable[..., str], api: Api, opts: dict[str, Any]) -> list[str]:
    positionals = opts["positionals"]
    if not positionals:
        return [t("cli.commands.cron.usage_edit")]
    job_id = positionals[0]
    listed = api(action="list", include_disabled=True)
    existing = next((job for job in listed.get("jobs", []) if job.get("job_id") == job_id), None)
    if existing is None:
        return [t("cli.commands.cron.job_not_found", job_id=job_id)]
    # Skill edits, strongest first: --clear-skills, --skill (replaces), --add/--remove-skill (merge), untouched.
    final: list[str] | None = None
    replacement, add, remove = _skills(opts["skills"]), _skills(opts["add_skills"]), set(_skills(opts["remove_skills"]))
    if opts["clear_skills"]:
        final = []
    elif replacement:
        final = replacement
    elif add or remove:
        final = [skill for skill in existing.get("skills") or [] if skill not in remove]
        final += [skill for skill in add if skill not in final]
    result = api(action="update", job_id=job_id, schedule=opts["schedule"], prompt=opts["prompt"], name=opts["name"],
                 deliver=opts["deliver"], repeat=opts["repeat"], skills=final)
    if not result.get("success"):
        return [t("cli.commands.cron.update_failed", error=result.get("error"))]
    job = result["job"]
    return [t("cli.commands.cron.updated", job_id=job["job_id"]),
            f"  {t('cli.commands.cron.schedule', schedule=job['schedule'])}",
            f"  {t('cli.commands.cron.skills', skills=', '.join(job['skills']))}" if job.get("skills")
            else f"  {t('cli.commands.cron.skills_none')}"]


def _act(t: Callable[..., str], api: Api, subcommand: str, opts: dict[str, Any]) -> list[str]:
    """pause / resume / run / remove (rm, delete) on one job."""
    positionals = opts["positionals"]
    if not positionals:
        return [t("cli.commands.cron.usage_action", subcommand=subcommand)]
    job_id = positionals[0]
    action = "remove" if subcommand in {"remove", "rm", "delete"} else subcommand
    result = api(action=action, job_id=job_id, reason="paused from /cron" if action == "pause" else None)
    if not result.get("success"):
        return [t(f"cli.commands.cron.{action}_failed", error=result.get("error"))]
    if action == "remove":
        removed = result.get("removed_job", {})
        return [t("cli.commands.cron.removed", name=removed.get("name", job_id), job_id=job_id)]
    job = result["job"]
    if action == "run" and job.get("execution_skipped"):   # a refused run-now must not read as accepted
        return [t("cli.commands.cron.did_not_run", name=job["name"], job_id=job_id, reason=job["execution_skipped"])]
    verb = {"pause": "paused", "resume": "resumed", "run": "triggered"}[action]
    out = [t(f"cli.commands.cron.{verb}", name=job["name"], job_id=job_id)]
    if action == "resume":
        out.append(f"  {t('cli.commands.cron.next_run', value=job.get('next_run_at'))}")
    elif action == "run":
        out.append(f"  {display.run_outcome(job)}")
    return out


def cron(call: Call[Host]) -> Reply:
    """`/cron [subcommand ...]`."""
    t = call.host.strings
    try:
        tokens = shlex.split(call.args)
    except ValueError as error:
        return Reply.say(str(error))
    api = _api(call.host)
    if not tokens:
        return Reply.say(*_overview(t, api))
    subcommand, opts = tokens[0].lower(), _flags(tokens[1:])
    if opts is None:
        return Reply.say(t("cli.commands.cron.repeat_must_be_integer"))
    if subcommand == "list":   # `-a`: the list-all alias main's terminal UI accepted
        return Reply.say(*_list(t, api, opts["all"] or "-a" in opts["positionals"]))
    if subcommand in ("add", "create"):
        return Reply.say(*_add(t, api, opts))
    if subcommand == "edit":
        return Reply.say(*_edit(t, api, opts))
    if subcommand in ("pause", "resume", "run", "remove", "rm", "delete"):
        return Reply.say(*_act(t, api, subcommand, opts))
    return Reply.say(t("cli.commands.cron.unknown_command", subcommand=subcommand),
                     f"  {t('cli.commands.cron.available')}")
