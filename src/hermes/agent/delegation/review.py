"""`/review`: an independent reviewer started in the background on what the conversation just presented, as `main`
does (agent/review_engine.py): its briefing is the newest user and assistant messages, the skills the conversation
ran under and the person's focus; it runs as a background delegation, and its result comes back into the
conversation as any background child's does."""

import json
from collections.abc import Mapping, Sequence

from hermes.core.config.views import AuxiliaryReviewSection

CONTEXT_MESSAGES = 10      # the messages the reviewer is briefed with
MESSAGE_CAP = 12_000       # characters of one message
SKILLS_CAP = 8             # skills the reviewer is told to load
DISPATCHED = "Review started. Results will return here."
NOTHING = "Nothing to review yet — the conversation is empty."

GOAL = (
    "Act as an independent senior reviewer. Thoroughly review the work presented in the conversation excerpt "
    "provided in your context: investigate any code, pull request, branch, commit, documentation, design, or other "
    "artifact it references (open the PR, read the diff, run the code or tests where feasible) rather than judging "
    "from the excerpt alone. Produce a full, structured review: what the work does, whether it is correct and "
    "complete, concrete defects or risks found (with file/line references where possible), what was verified vs. "
    "only read, and a clear final verdict with recommended next steps."
)

type Excerpt = tuple[tuple[str, str], ...]   # (role, text), oldest first


def _text(message: Mapping[str, object]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [str(part.get("text") or "") if part.get("type") == "text" else f"[{part.get('type', 'attachment')}]"
                 for part in content if isinstance(part, dict)]
        return "\n".join(p for p in parts if p)
    return ""


def snapshot(messages: Sequence[Mapping[str, object]], limit: int = CONTEXT_MESSAGES) -> Excerpt:
    """The newest *limit* user and assistant messages with text, oldest first (system, tool and bare tool-call rows
    left out), each cut at `MESSAGE_CAP` characters."""
    out: list[tuple[str, str]] = []
    for message in reversed(messages):
        role = str(message.get("role") or "")
        text = _text(message).strip() if role in ("user", "assistant") else ""
        if not text:
            continue
        if len(text) > MESSAGE_CAP:
            text = text[:MESSAGE_CAP] + "\n[... truncated ...]"
        out.append((role, text))
        if len(out) >= limit:
            break
    return tuple(reversed(out))


def loaded_skills(preloaded: str, messages: Sequence[Mapping[str, object]], limit: int = SKILLS_CAP) -> list[str]:
    """The skills the conversation ran under: those preloaded at launch (*preloaded*, the launch note), then every
    whole skill `skill_view` loaded (a reference file is a detail of one), in order, once each, *limit* at most."""
    candidates = _preloaded(preloaded or "")
    for message in messages:
        if message.get("role") != "assistant":
            continue
        calls = message.get("tool_calls")
        for call in calls if isinstance(calls, list) else ():
            function = call.get("function") if isinstance(call, Mapping) else None
            if not isinstance(function, Mapping) or function.get("name") != "skill_view":
                continue
            raw = function.get("arguments")
            try:
                args = json.loads(raw if isinstance(raw, str) and raw else "{}")
            except ValueError:
                continue
            if isinstance(args, dict) and not args.get("file_path"):
                candidates.append(str(args.get("name") or ""))
    names: list[str] = []
    for name in (c.strip() for c in candidates):
        if name and name not in names:
            names.append(name)
    return names[:limit]


def pin(section: AuxiliaryReviewSection) -> dict[str, str] | None:
    """`auxiliary.review` as the reviewer's route pin (main's `_load_review_credentials_cfg`): None when it names
    no provider (`auto` is none), model or endpoint, so the reviewer runs on the delegation route."""
    fields = {"provider": section.provider.strip(), "model": section.model.strip(),
              "base_url": section.base_url.strip(), "api_key": section.api_key.reveal().strip(),
              "api_mode": section.api_mode.strip()}
    if fields["provider"].lower() == "auto":
        fields["provider"] = ""
    return fields if fields["provider"] or fields["model"] or fields["base_url"] else None


def _preloaded(note: str) -> list[str]:
    """The skill names in the launch note (preload.py writes `... with the "<name>" skill preloaded.`), as main reads
    them back (`with the "([^"]+)" skill\\s+preloaded`)."""
    names, start, marker = [], 0, 'with the "'
    while (at := note.find(marker, start)) >= 0:
        first = at + len(marker)
        close = note.find('"', first)
        if close < 0:
            break
        after = note[close + 1:]
        if close > first and after.startswith(" skill") and after[6:7].isspace() and after[6:].lstrip().startswith(
                "preloaded"):
            names.append(note[first:close])
            start = close + 1
        else:
            start = at + 1
    return names


def briefing(excerpt: Excerpt, prompt: str = "", skills: Sequence[str] = ()) -> tuple[str, str]:
    """(goal, context): the goal is also the reviewer's label, the context its whole briefing."""
    focus = " ".join(prompt.split())
    goal = f"Review: {focus}" if focus else "Review recent work"
    if len(goal) > 80:
        goal = goal[:79].rstrip() + "…"
    lines = [GOAL, "",
             "You were spawned by the /review command. The following is an excerpt of the most recent conversation "
             "between the user and their primary agent. It is your starting evidence — the work to "
             "review is referenced in it.",
             "", "--- Recent conversation (oldest first) ---"]
    for role, text in excerpt:
        lines += [f"[{'USER' if role == 'user' else 'PRIMARY AGENT'}]", text, ""]
    lines.append("--- End of conversation excerpt ---")
    if skills:
        lines += ["", "The primary agent was operating under these loaded skills: "
                      f"{', '.join(skills)}. Before reviewing, load each with "
                      "skill_view(name=...) and treat their conventions, invariants, "
                      "and review standards as binding for your assessment — the work "
                      "was produced under them and must be judged against them."]
    if prompt.strip():
        lines += ["", "Additional review instructions from the user:", prompt.strip()]
    lines += ["", "Your review is delivered back into that conversation, addressed to "
                  "the primary agent and its user. Be direct and specific; do not "
                  "soften findings."]
    return goal, "\n".join(lines)
