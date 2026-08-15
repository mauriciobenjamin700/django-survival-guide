"""Tests for the queryset methods shared by every timestamped model."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.blog.models import Author, Post


@pytest.fixture
def author(db: None) -> Author:
    """Create an author profile to hang posts on.

    Args:
        db: The pytest-django fixture enabling database access.

    Returns:
        A saved author instance.
    """
    user = get_user_model().objects.create_user("carla", password="secret123")
    return Author.objects.create(user=user, display_name="Carla")


@pytest.mark.django_db
def test_created_since_filters_by_creation_time(author: Author) -> None:
    """Rows created before the cutoff are left out."""
    Post.objects.create(title="Recent", body="x", author=author)
    cutoff = timezone.now() + timedelta(seconds=1)

    assert Post.objects.created_since(cutoff).count() == 0
    assert Post.objects.created_since(cutoff - timedelta(hours=1)).count() == 1


@pytest.mark.django_db
def test_shared_and_local_filters_compose(author: Author) -> None:
    """The inherited method chains onto the blog's own ``published()``."""
    Post.objects.create(title="Draft", body="x", author=author)
    published = Post.objects.create(
        title="Live",
        body="x",
        author=author,
        status=Post.Status.PUBLISHED,
    )

    assert list(Post.objects.published().newest_first()) == [published]
