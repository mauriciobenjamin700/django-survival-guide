"""Database models for the async blog.

The models are identical to the sync example — models describe the schema, and
that does not change between sync and async. What changes is *how you access*
them (``aget``, ``async for``, ``acreate``), which lives in the views.

The shared pieces come from :mod:`apps.core`, exactly as in the sync project:
abstract bases for timestamps and slugs, and a base queryset for date filters.
Shared code is orthogonal to the async question — it is the same code either way.
"""

from typing import Any

from django.conf import settings
from django.db import models
from django.db.models import QuerySet
from django.urls import reverse
from django.utils import timezone

from apps.core.models import SluggedModel, TimeStampedModel
from apps.core.querysets import TimeStampedQuerySet


class Author(models.Model):
    """A public author profile attached one-to-one to an auth user.

    Attributes:
        user (User): The auth user this profile belongs to, reachable back as
            ``user.author_profile``.
        display_name (str): The name shown to readers.
        bio (str): Free-form presentation text. Empty string when unset.
        posts (QuerySet[Post]): Reverse accessor for the author's posts.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="author_profile",
    )
    display_name = models.CharField(max_length=80)
    bio = models.TextField(blank=True)

    class Meta:
        db_table = "blog_author"
        ordering = ["display_name"]
        verbose_name = "Author"
        verbose_name_plural = "Authors"

    def __str__(self) -> str:
        """Return the author's public display name."""
        return self.display_name


class Tag(SluggedModel):
    """A free-form label used to group related posts.

    Attributes:
        name (str): The label as a human types it, unique across tags.
        slug (str): Inherited from :class:`SluggedModel`; derived from ``name``
            on the first save when left blank.
        posts (QuerySet[Post]): Reverse accessor for the tagged posts.
    """

    name = models.CharField(max_length=40, unique=True)

    class Meta:
        db_table = "blog_tag"
        ordering = ["name"]
        verbose_name = "Tag"
        verbose_name_plural = "Tags"

    def __str__(self) -> str:
        """Return the tag name."""
        return self.name


class PostQuerySet(TimeStampedQuerySet["Post"]):
    """Custom queryset exposing reusable, chainable filters.

    The date filters come from :class:`~apps.core.querysets.TimeStampedQuerySet`
    and chain with the blog's own: ``Post.objects.published().newest_first()``.
    """

    def published(self) -> "PostQuerySet":
        """Return only posts whose status is published."""
        return self.filter(status=Post.Status.PUBLISHED)


class Post(TimeStampedModel, SluggedModel):
    """A blog post authored by an Author and labelled with tags.

    Attributes:
        slug_source (str): Field the inherited slug is derived from.
        title (str): The headline shown in listings and as the page title.
        slug (str): Inherited from :class:`SluggedModel`; derived from ``title``
            on the first save.
        author (Author): The profile that wrote the post.
        body (str): The post content.
        tags (QuerySet[Tag]): Labels attached to the post; may be empty.
        status (Status): Publication state — ``DRAFT`` or ``PUBLISHED``.
        created_at (datetime): Inherited; stamped once, at creation.
        updated_at (datetime): Inherited; refreshed on every save.
        published_at (datetime | None): Stamped when the post is first published.
        comments (QuerySet[Comment]): Reverse accessor for reader comments.
        objects (PostQuerySet): Manager built from :class:`PostQuerySet`.
    """

    class Status(models.TextChoices):
        """Publication state of a post."""

        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"

    slug_source: str = "title"

    title = models.CharField(max_length=200)
    author = models.ForeignKey(
        Author,
        on_delete=models.CASCADE,
        related_name="posts",
    )
    body = models.TextField()
    tags = models.ManyToManyField(Tag, related_name="posts", blank=True)
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    published_at = models.DateTimeField(null=True, blank=True)

    objects = PostQuerySet.as_manager()

    class Meta:
        db_table = "blog_post"
        ordering = ["-published_at", "-created_at"]
        verbose_name = "Post"
        verbose_name_plural = "Posts"

    def __str__(self) -> str:
        """Return the post title."""
        return self.title

    def get_absolute_url(self) -> str:
        """Return the canonical URL of the post detail page."""
        return reverse("blog:post-detail", kwargs={"slug": self.slug})

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Stamp ``published_at`` the first time the post is published.

        The ``super()`` call continues into :meth:`SluggedModel.save`, which
        derives the slug before the row reaches the database.
        """
        if self.status == self.Status.PUBLISHED and self.published_at is None:
            self.published_at = timezone.now()
        super().save(*args, **kwargs)

    def approved_comments(self) -> QuerySet["Comment"]:
        """Return this post's approved comments, newest first."""
        return self.comments.filter(is_approved=True)


class Comment(TimeStampedModel):
    """A reader comment attached to a single Post.

    Attributes:
        post (Post): The commented post.
        author_name (str): Name the reader typed; comments need no login.
        email (str): Reader's email, validated but never shown publicly.
        body (str): The comment text.
        is_approved (bool): Moderation flag; only approved comments render.
        created_at (datetime): Inherited; stamped once, at creation.
        updated_at (datetime): Inherited; refreshed on every save.
    """

    post = models.ForeignKey(
        Post,
        on_delete=models.CASCADE,
        related_name="comments",
    )
    author_name = models.CharField(max_length=80)
    email = models.EmailField()
    body = models.TextField()
    is_approved = models.BooleanField(default=False)

    class Meta:
        db_table = "blog_comment"
        ordering = ["-created_at"]
        verbose_name = "Comment"
        verbose_name_plural = "Comments"

    def __str__(self) -> str:
        """Return a short label identifying the comment and its post."""
        return f"{self.author_name} on {self.post}"
