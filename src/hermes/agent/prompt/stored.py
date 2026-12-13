"""What a stored system prompt says about the runtime it was built for (`main`'s `agent/surface_switch.py` readers).

A continuing session replays its stored prompt byte for byte, unless the prompt describes another runtime: its
session block's trailer names another model, provider or session (`main`'s `_stored_prompt_matches_runtime`; its
working-directory comparison is not made here, see `stale`). The trailer is the last paragraph before the
runtime block; memory, context files and plugin prose come earlier and may hold `Label:` lines of their own, so
they are never read. A label that is absent reads "", and "" never counts as a mismatch: an old build's prompt has
no trailer and keeps being replayed.
"""

from dataclasses import dataclass

from hermes.agent.compaction import skills
from hermes.agent.prompt import environment, tail, texts
from hermes.core.ids import SessionId


@dataclass(frozen=True, slots=True)
class Described:
    """The runtime a stored prompt names; "" where it names none."""
    model: str
    provider: str
    session_id: str
    cwd: str


def _split(prompt: str) -> tuple[str, str]:
    """(identity, runtime) of a prompt: only a prompt that ENDS in the runtime block's end mark has one
    (older prose may quote the heading)."""
    if not prompt.endswith(texts.RUNTIME_END):
        return prompt, ""
    identity, marker, runtime = prompt.rpartition(f"\n\n{texts.RUNTIME_HEADING}\n\n")
    return (identity, runtime) if marker else (prompt, "")


def _trailer_value(identity: str, label: str) -> str:
    prefix = f"{label}:"
    found = [line[len(prefix):].strip() for line in identity.rsplit("\n\n", 1)[-1].splitlines()
             if line.startswith(prefix)]
    return found[-1] if found else ""


def _host_value(prompt: str, runtime: str, label: str) -> str:
    """`label: value` among the three lines after "User home directory:" (the runtime block's first paragraph;
    a prompt from before the block had its host lines inline)."""
    prefix = f"{label}:"
    lines = (runtime.split("\n\n", 1)[0] if runtime else prompt).splitlines()
    for index, line in enumerate(lines):
        if line.startswith(f"{environment.USER_HOME}:"):
            for candidate in lines[index + 1:index + 4]:
                if candidate.startswith(prefix):
                    return candidate[len(prefix):].strip()
    return ""


def described(prompt: str) -> Described:
    identity, runtime = _split(prompt)
    return Described(model=_trailer_value(identity, tail.MODEL), provider=_trailer_value(identity, tail.PROVIDER),
                     session_id=_trailer_value(identity, tail.SESSION_ID),
                     cwd=_host_value(prompt, runtime, environment.CWD))


def stale(prompt: str, *, model: str, provider: str, session_id: SessionId | None) -> str:
    """Why *prompt* no longer describes this run ("" when it still does). *session_id* is checked only when the
    session's id is passed to the model (None otherwise). The working directory is not compared: `main` compares
    the prompt's line with its process-level directory (`agent/conversation_loop.py` `_stored_prompt_matches_runtime`,
    `resolve_agent_cwd`), which keeps a moved chat's prompt and rebuilds only when that directory differs; this tree
    has no such directory (`described().cwd` is read for when it does)."""
    found = described(prompt)
    for label, stored, current in ((tail.MODEL, found.model, model), (tail.PROVIDER, found.provider, provider),
                                   (tail.SESSION_ID, found.session_id, session_id)):
        if stored and current is not None and stored != current.strip():
            return f"{label.lower()} {stored!r} is now {current.strip()!r}"
    return ""


def lacks_skill_guidance(prompt: str) -> bool:
    """A prompt built while `skill_manage` was missing from its build (`main`'s #122822 degraded rows): neither
    the skill_manage guidance nor, in a prompt stored before that rule moved to compaction, the Skill Safety Rule.
    The skills index is no marker: it is legitimately absent when no skills are installed."""
    text = prompt.strip()
    heading = skills.rule().split("\n", 1)[0]
    return bool(text) and texts.SKILLS_RECORD not in text and heading not in text
