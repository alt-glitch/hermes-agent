"""The one-shot notes `main` puts on the next user message, as the rewrite words them: a /reload skills diff in the
shape the prompt lists skills (main hermes_cli/cli_info_mixin.py:1177 and gateway/slash_commands.py:1340, item
lines from locales/en.yaml `item_with_desc`/`item_no_desc`), and the /model note (cli_model_switch_mixin.py:177)."""

from hermes.agent.notices import Kind, model_switched, skills_reloaded


def test_a_skills_reload_note_is_mains_text() -> None:
    note = skills_reloaded([("pdf-tools", "Read and fill PDF forms"), ("bare", "")], [("old-skill", "Gone now")])
    assert note.kind is Kind.SKILLS_RELOAD
    assert note.body == ("[USER INITIATED SKILLS RELOAD:\n\nAdded Skills:\n    - pdf-tools: Read and fill PDF forms\n"
                         "    - bare\n\nRemoved Skills:\n    - old-skill: Gone now\n\n"
                         "Use skills_list to see the updated catalog.]")
    assert skills_reloaded([], [("x", "")]).body == ("[USER INITIATED SKILLS RELOAD:\n\nRemoved Skills:\n    - x\n\n"
                                                     "Use skills_list to see the updated catalog.]")


def test_a_model_switch_note_is_mains_text() -> None:
    assert model_switched("ri.language-model-service..language-model.gpt-x", "claude-y", "OpenRouter").body == (
        "[Note: model was just switched from gpt-x to claude-y via OpenRouter. "
        "Adjust your self-identification accordingly.]")
    assert model_switched("a", "b", "P", once=True).body == (
        "[Note: model was just switched from a to b via P. This override applies to the next turn only. "
        "Adjust your self-identification accordingly.]")
