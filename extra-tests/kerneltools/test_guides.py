"""The agent guides both MCP servers serve (kerneltools.guides): each is whole, and its maintainer notes stay
out of the served text."""
from kerneltools import guides


def test_every_guide_is_served_whole_without_its_maintainer_notes():
    for name in guides.GUIDES:
        text = guides.text(name)
        assert text.startswith("# ") and len(text) > 10_000, name
        assert "<!--" not in text, name


def test_the_served_text_drops_a_maintainer_note():
    assert guides.served("a <!-- why -->\nb") == "a b\n"
