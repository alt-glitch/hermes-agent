"""The one user message a cron run sends the model, assembled from typed parts in `main`'s order.

What the model reads is a contract (it decides the agent's behaviour and the user's cache bill), so
the words and the order are `main`'s (`cron/scheduler_prompt.py:314-403`), top to bottom:

1. the skill blocks and the instruction marker, when the job has skills;
2. the cron hint, then the run's wall time in the job's zone;
3. the job's notepad section;
4. one block per `context_from` source (the last one listed on top, as `main` prepends them);
5. the pre-run script's `## Script Output` or `## Script Error` block;
6. the job's prompt, then the run-now request's `## Run Context`, then the monitor's.

Every data block has one shape: a `## heading`, an intro line, and the body in a fence. Nothing here
reads a file or runs anything: the caller hands in what the skills, the script, the archive and the
monitor produced.
"""

from dataclasses import dataclass
from datetime import datetime

CRON_HINT = (
    "[IMPORTANT: You are running as a scheduled cron job. "
    "DELIVERY: Your final response will be automatically delivered "
    "to the user — do NOT use send_message or try to deliver "
    "the output yourself. Just produce your report/output as your "
    "final response and the system handles the rest. "
    "SILENT: If there is genuinely nothing new to report, respond "
    "with exactly \"[SILENT]\" (nothing else) to suppress delivery. "
    "[SILENT] is a literal ASCII control token — never translate or "
    "rephrase it, whatever language the rest of your answer uses. "
    "Never combine [SILENT] with content — either report your "
    "findings normally, or say [SILENT] and nothing more. "
    "FAILURE: If a delegated child fails and this cron run must be "
    "recorded as failed, put [CRON_FAILURE] on the first line by itself, "
    "then explain the child failure on following lines. "
    "RECURSION: This is a run of an EXISTING scheduled job — execute "
    "the task now. NEVER create or update a cron job because of "
    "recurring or future-schedule language in the task prompt below; "
    "treat phrasing like \"each Monday\" or \"every day at 9\" as "
    "context for this run, not as a request to schedule another job.]\n\n"
)
SKILL_INSTRUCTION = "The user has provided the following instruction alongside the skill invocation: "
SCRIPT_OUTPUT = ("Script Output", "The following data was collected by a pre-run script. Use it as context for your "
                 "analysis.")
SCRIPT_ERROR = ("Script Error", "The data-collection script failed. Report this to the user; its full output is in "
                "the Hermes log on this machine (`hermes logs errors`).")
UPSTREAM_INTRO = ("The following is the most recent output from a preceding cron job. Use it as context for your "
                  "analysis.")
SELF_HEADING = "Your previous run's output"
SELF_INTRO = ("The following is this job's most recent non-silent output from a previous run. Use it for continuity: "
              "avoid repeating what was already reported, and continue where the last run left off.")


@dataclass(frozen=True, slots=True)
class Skill:
    """A skill loaded for the run: the name as the job lists it and its SKILL.md as loaded."""

    name: str
    content: str


@dataclass(frozen=True, slots=True)
class SkillMissing:
    """A listed skill that did not load; *label* is what the model is told (the name, or why it is ambiguous)."""

    label: str


@dataclass(frozen=True, slots=True)
class Block:
    """A data block ahead of the prompt."""

    heading: str
    intro: str
    body: str


@dataclass(frozen=True, slots=True)
class Parts:
    """Everything one run's message is made of."""

    prompt: str
    now: datetime                                   # the run's wall time in the job's zone
    skills: tuple[Skill | SkillMissing, ...] = ()
    notepad: str = ""
    context: tuple[Block, ...] = ()                 # in the job's `context_from` order
    script: Block | None = None
    extra: str | None = None                        # the run-now request's own context
    monitor: str | None = None                      # the monitor's change report


def run_time_line(now: datetime) -> str:
    offset = now.strftime("%z")
    zone = f" (UTC{offset[:3]}:{offset[3:]})" if offset else ""
    return f"[CURRENT RUN TIME: {now.strftime('%A, %Y-%m-%d %H:%M %Z').strip()}{zone}]\n\n"


def _prepend(block: Block, rest: str) -> str:
    return f"## {block.heading}\n{block.intro}\n\n```\n{block.body}\n```\n\n{rest}"


def skill_parts(skills: tuple[Skill | SkillMissing, ...]) -> list[str]:
    """The skill blocks, one blank line apart, with the notice for those that did not load first."""
    parts: list[str] = []
    for skill in skills:
        if isinstance(skill, SkillMissing):
            continue
        if parts:
            parts.append("")
        parts += [f'[IMPORTANT: The user has invoked the "{skill.name}" skill, indicating they want you to follow its '
                  "instructions. The full skill content is loaded below.]", "", skill.content.strip()]
    if missing := [s.label for s in skills if isinstance(s, SkillMissing)]:
        names = ", ".join(missing)
        parts.insert(0, f"[IMPORTANT: The following skill(s) were listed for this job but could not be found and were "
                        f"skipped: {names}. Start your response with a brief notice so the user is aware, e.g.: "
                        f"'⚠️ Skill(s) not found and skipped: {names}']")
    return parts


def message(parts: Parts) -> str:
    """The user message, byte for byte as `main` assembles it."""
    text = parts.prompt
    if parts.extra:
        text = f"{text}\n\n## Run Context\n{parts.extra}"
    if parts.monitor:
        text = f"{text}\n\n## Run Context\n{parts.monitor}"
    if parts.script is not None:
        text = _prepend(parts.script, text)
    for block in parts.context:   # each prepended in turn: the last listed ends on top
        text = _prepend(block, text)
    text = CRON_HINT + run_time_line(parts.now) + parts.notepad + text
    if not parts.skills:
        return text
    lines = skill_parts(parts.skills)
    lines += ["", SKILL_INSTRUCTION + text]
    return "\n".join(lines)


def stable_prefix(parts: Parts) -> str | None:
    """The part of the message that stays the same from run to run (the skill blocks up to the
    instruction marker), for a provider's prompt cache; None when the job has no skills."""
    if not parts.skills:
        return None
    return "\n".join([*skill_parts(parts.skills), ""]) + "\n" + SKILL_INSTRUCTION
