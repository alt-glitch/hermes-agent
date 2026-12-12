"""The store boundary: every form a user row was ever stored in reads back as parts that give the
row's own text back, byte for byte, and say what the row is.

- R1 a row stored without parts (`main`'s bracket notices, this tree's envelope, pictures in `main`'s
  `[screenshot]` form, a recall fenced on, plain words) decodes to parts whose model copy is the
  stored model text and whose stored form is the stored columns: a resumed request repeats exactly
  what was sent.
- R2 what the row is comes from the decoder once: the kind its form names, whether a person typed it.
- R3 a row this build stored with its parts reads back as those parts; a row whose text changed
  since (`main` edited it) or whose parts no longer give its text back is read from its text.
"""

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.agent.conversation import codec, legacy, rows, wire
from hermes.agent.conversation.parts import Earlier, Image, Kept, Recalled, Typed, UserMessage
from hermes.agent.notices import POLICY, Kind, Notice, Placement, render
from hermes.store import MessageRecord

WORDS = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=30)
LEGACY_FORMS = st.sampled_from(legacy.LEGACY)
RECALL = st.sampled_from(["<memory-context>\nlikes tea\n</memory-context>",
                          render(Notice(Kind.MEMORY, "recalled: likes tea"))])


def record(content: str, api_content: str | None = None, metadata: dict | None = None) -> MessageRecord:
    return MessageRecord("user", content, 0.0, api_content=api_content, display_metadata=metadata)


def gives_back(message: UserMessage, content: str, api_content: str | None) -> None:
    assert wire.sent(message) == (api_content if api_content is not None else content)
    stored = wire.stored(message)
    assert (stored.content, stored.api_content) == (content, api_content)


@settings(max_examples=200, deadline=None)
@given(LEGACY_FORMS, WORDS)
def test_r1_r2_main_bracket_forms(form: tuple[str, Kind], body: str) -> None:
    prefix, kind = form
    content = f"{prefix} {body}"
    message = rows.decode(record(content))
    gives_back(message, content, None)
    assert message.kind is kind
    assert message.user_typed is (kind is Kind.REDIRECT)


@settings(max_examples=200, deadline=None)
@given(st.sampled_from(list(Kind)), WORDS)
def test_r1_r2_envelope_rows_of_this_tree(kind: Kind, body: str) -> None:
    notice = Notice(kind, body)
    content = render(notice)
    message = rows.decode(record(content))
    gives_back(message, content, None)
    if POLICY[kind].placement is not Placement.MODEL_COPY:  # a model-copy notice is never a row of its own
        assert message.parts == (notice,)
    assert message.kind is kind and message.user_typed is (kind is Kind.REDIRECT)


@settings(max_examples=200, deadline=None)
@given(WORDS, st.lists(st.sampled_from(["/k/a.png", "/k/b c.png"]), min_size=1, max_size=3),
       st.sampled_from(["", " detail=low", " detail=high"]))
def test_r1_pictures_in_main_s_stored_form(words: str, paths: list[str], detail: str) -> None:
    hints = "\n".join(f"[Image attached at: {p}]" for p in paths)
    content = f"{words or 'What do you see in this image?'}\n\n{hints}\n" + "\n".join(
        f"[screenshot{detail}]" for _ in paths)
    message = rows.decode(record(content))
    gives_back(message, content, None)
    assert [i.named for i in message.images] == paths
    assert message.user_typed


@settings(max_examples=200, deadline=None)
@given(WORDS.filter(lambda w: bool(w.strip()) and legacy.recognise(w) is None), RECALL)
def test_r1_a_recall_fenced_on(words: str, recall: str) -> None:
    api = f"{words}\n\n{recall}"
    message = rows.decode(record(words, api))
    gives_back(message, words, api)
    assert message.user_typed
    assert wire.sent(message.without_recall()) == words.rstrip()


@settings(max_examples=200, deadline=None)
@given(WORDS, st.one_of(st.none(), RECALL))
@example("[CONTEXT SUMMARY]:", None)
@example('<hermes-notice kind="steer" intent="act">', None)
def test_r3_parts_kept_read_back_and_edits_fall_back(words: str, recall: str | None) -> None:
    message = UserMessage((Typed(words), *([Recalled(recall)] if recall else [])))
    stored = wire.stored(message)
    kept = codec.encode(message, stored)
    assert kept is not None
    back = rows.decode(record(stored.content, stored.api_content, kept))
    expected = message if stored.api_content is not None else UserMessage((Typed(words),))
    assert back == expected
    edited = rows.decode(record(stored.content + " (edited)", stored.api_content, kept))
    assert all(isinstance(p, Earlier) for p in edited.parts)
    assert edited.user_typed and edited.kind is None
    rewritten = wire.stored(edited)
    assert rows.user(record(rewritten.content, rewritten.api_content, codec.encode(edited, rewritten))) == edited
    gives_back(edited, stored.content + " (edited)", stored.api_content)


def test_r3_parts_of_another_version_are_read_from_text() -> None:
    message = rows.decode(record("hello", None, {codec.KEY: {"v": 99, "parts": [], "digest": ""}}))
    assert message.parts == (Earlier("hello", "hello", None, True, "hello"),)


def test_r3_a_picture_row_of_this_build_replays_from_its_parts() -> None:
    from pathlib import Path

    message = UserMessage((Typed("look"), Image(Kept(Path("/k/a.png"), "image/png"), "data:image/png;base64,AA")))
    stored = wire.stored(message)
    back = rows.decode(record(stored.content, stored.api_content, codec.encode(message, stored)))
    assert wire.sent(back) == stored.content == "look\n\n[Image attached at: /k/a.png]\n[screenshot]"
    assert wire.sent(back, lambda image: "data:image/png;base64,BB") == [
        {"type": "text", "text": "look\n\n[Image attached at: /k/a.png]"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,BB"}}]


@settings(max_examples=100, deadline=None)
@given(WORDS, st.lists(st.sampled_from(["/k/a.png", "/k/b.png"]), min_size=1, max_size=3))
def test_r1_a_desktop_row_is_never_replayed(words: str, paths: list[str]) -> None:
    """`main`'s desktop form names pictures by `@image:` reference, not hint lines: nothing pairs its
    markers, so it is resent as stored, never cut into pictures."""
    lines = [*([words] if words else []), *(f"@image:{p}" for p in paths), *("[screenshot]" for _ in paths)]
    content = "\n".join(lines)
    message = rows.decode(record(content))
    gives_back(message, content, None)
    assert wire.sent(message, lambda image: "data:image/png;base64,AA") == content
