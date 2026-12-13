"""What `/undo` and `/retry` read from an open conversation (`hermes.agent.Session`), shared by every
host that holds one: the REPL's and the server's (`rpc.handlers.slash.ServerHost`)."""

from hermes.agent import Session, Typed, UserMessage
from hermes.core.config.store import Unreadable
from hermes.core.profiles.ownership import RunsElsewhere
from hermes.slash.reply import RetryTarget, SkillLine
from hermes.slash.skills import skill_revision


def retry_target(session: Session) -> RetryTarget | None:
    """The user turn `Session.undo` would take, without removing it. A turn with attachments is
    marked so `/retry` refuses it; a skill turn resends its skill only while the skill is unchanged.
    Raises ValueError with the words the user reads when the skill is gone or changed."""
    for message in reversed(session.transcript.users):
        if not message.user_typed:
            continue
        uploads = any(isinstance(part, Typed) and part.uploads for part in message.parts)
        if message.images or uploads:
            return RetryTarget(message.words, attachments=True)
        if skill := message.skill:
            try:
                revision = skill_revision(message.words, session.skill_context())
            except (OSError, ValueError, Unreadable, RunsElsewhere) as error:
                raise ValueError("The original skill is unavailable.") from error
            if revision != skill.skill_revision:
                raise ValueError("The original skill changed. Run the command again to use its new version.")
            return RetryTarget(SkillLine(message.words, revision, skill.text))
        return RetryTarget(message.words)
    return None


def typed_uids(session: Session) -> list[str]:
    """The stored ids of the conversation's typed user turns, oldest first."""
    transcript = session.transcript
    return [transcript.uids[index] for index, message in enumerate(transcript.typed)
            if isinstance(message, UserMessage) and message.user_typed]
