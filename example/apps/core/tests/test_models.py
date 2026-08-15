"""Tests for the abstract bases shared by every app."""

import pytest
from django.contrib.auth import get_user_model

from apps.blog.models import Author, Post, Tag
from apps.core.models import SluggedModel, TimeStampedModel


@pytest.fixture
def author(db: None) -> Author:
    """Create an author profile to hang posts on.

    Args:
        db: The pytest-django fixture enabling database access.

    Returns:
        A saved author instance.
    """
    user = get_user_model().objects.create_user("bruno", password="secret123")
    return Author.objects.create(user=user, display_name="Bruno")


def test_abstract_bases_map_to_no_table() -> None:
    """Neither base is a table: they only lend fields to their subclasses."""
    assert TimeStampedModel._meta.abstract is True
    assert SluggedModel._meta.abstract is True


@pytest.mark.django_db
def test_slug_is_derived_from_the_declared_source() -> None:
    """``Tag`` keeps the inherited default, so the slug comes from ``name``."""
    tag = Tag.objects.create(name="Django Rocks")

    assert tag.slug == "django-rocks"


@pytest.mark.django_db
def test_explicit_slug_is_never_overwritten() -> None:
    """A slug typed by hand survives the save, keeping published URLs stable."""
    tag = Tag.objects.create(name="Django Rocks", slug="legacy-url")
    tag.name = "Renamed"
    tag.save()

    assert tag.slug == "legacy-url"


@pytest.mark.django_db
def test_post_overrides_the_slug_source(author: Author) -> None:
    """``Post`` points ``slug_source`` at ``title`` and inherits the rest."""
    post = Post.objects.create(title="Shared Code Wins", body="x", author=author)

    assert post.slug == "shared-code-wins"


@pytest.mark.django_db
def test_timestamps_are_stamped_and_refreshed(author: Author) -> None:
    """``created_at`` is written once; ``updated_at`` moves on every save."""
    post = Post.objects.create(title="Timestamps", body="x", author=author)
    created_at, first_update = post.created_at, post.updated_at

    post.body = "changed"
    post.save()

    assert post.created_at == created_at
    assert post.updated_at > first_update
