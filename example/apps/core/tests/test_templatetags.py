"""Tests for the template filters shared by every app."""

from django.template import Context, Template

from apps.core.templatetags.core_extras import WORDS_PER_MINUTE, reading_time


def test_reading_time_rounds_to_whole_minutes() -> None:
    """Two minutes of words read as two minutes."""
    assert reading_time("word " * (WORDS_PER_MINUTE * 2)) == 2


def test_reading_time_never_returns_zero() -> None:
    """A three-word post still announces one minute, not zero."""
    assert reading_time("a very short post") == 1


def test_filter_is_reachable_from_a_template() -> None:
    """The library loads by name, which is what ``INSTALLED_APPS`` enables."""
    template = Template("{% load core_extras %}{{ body|reading_time }}")

    assert template.render(Context({"body": "word " * WORDS_PER_MINUTE})) == "1"
