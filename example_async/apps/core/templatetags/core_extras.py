"""Template filters every app in the project can load.

Template code is shared through a ``templatetags`` package: any template in the
project reaches these filters with ``{% load core_extras %}``, no matter which
app the template belongs to. Discovery is what forces ``apps.core`` into
``INSTALLED_APPS`` — Django only scans installed apps for tag libraries.
"""

from django import template

register = template.Library()

WORDS_PER_MINUTE: int = 200
"""Average adult reading speed used to estimate reading time."""


@register.filter
def reading_time(text: str) -> int:
    """Return how many minutes ``text`` takes to read.

    Used as ``{{ post.body|reading_time }} min read``. The result never drops
    below one minute, so a two-line post does not render as "0 min read".

    Args:
        text: The text to measure. Word count is a whitespace split, which is
            accurate enough for a reading estimate.

    Returns:
        The estimated reading time in whole minutes, at least ``1``.
    """
    words = len(text.split())
    return max(1, round(words / WORDS_PER_MINUTE))
