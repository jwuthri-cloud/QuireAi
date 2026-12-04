"""The stored system prompt."""

import pytest

from quire.agent.prompt import MAX_PROMPT_CHARS, PROMPT_VERSION, SYSTEM_PROMPT, PromptStore, version_of


def test_the_built_in_prompt_is_used_until_the_user_saves_one(tmp_path):
    store = PromptStore(tmp_path / "quire" / "system_prompt.md")
    assert (store.text(), store.custom) == (SYSTEM_PROMPT, False)
    store.save("Answer in one line.")
    assert (store.text(), store.custom) == ("Answer in one line.", True)
    assert (
        PromptStore(tmp_path / "quire" / "system_prompt.md").text() == "Answer in one line."
    )  # it is on disk
    store.reset()
    assert (store.text(), store.custom) == (SYSTEM_PROMPT, False)
    store.reset()  # nothing to reset: no error


def test_a_prompt_that_cannot_be_used_is_refused_and_the_built_in_text_is_not_kept_as_a_copy(tmp_path):
    store = PromptStore(tmp_path / "system_prompt.md")
    with pytest.raises(ValueError, match="empty"):
        store.save("  \n")
    with pytest.raises(ValueError, match="limit"):
        store.save("x" * (MAX_PROMPT_CHARS + 1))
    assert not store.custom
    store.save("Mine.")
    # Back to the built-in text: no file is kept, so a later change of the built-in prompt reaches the user.
    store.save(SYSTEM_PROMPT)
    assert not store.custom


def test_a_prompt_has_a_name_that_changes_with_its_text():
    assert (
        version_of(SYSTEM_PROMPT) == PROMPT_VERSION
    )  # sessions saved before prompts could be edited still fit
    mine, other = version_of("Answer in one line."), version_of("Answer in two lines.")
    assert mine == version_of("Answer in one line.") and len({mine, other, PROMPT_VERSION}) == 3
