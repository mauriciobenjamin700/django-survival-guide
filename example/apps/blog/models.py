"""Database models for the blog.

The schema is intentionally small but covers every relationship kind you meet
in real Django projects:

* ``Author`` — a one-to-one profile extending the project's user model.
* ``Tag`` — a simple lookup table reached through a many-to-many relation.
* ``Post`` — the central entity, with a foreign key to its author, a
  many-to-many to tags, an enumerated status and a custom manager.
* ``Comment`` — a foreign key back to its post (one-to-many).

Every field is explicit and every model exposes ``__str__`` and, where it maps
to a page, ``get_absolute_url`` so templates and the admin stay clean.

What is *not* here are the parts no blog owns: timestamps and slug generation
come from the abstract bases in :mod:`apps.core.models`, and the date filters
from :class:`~apps.core.querysets.TimeStampedQuerySet`. The blog only declares
what makes it a blog.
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

    Keeping the profile separate from the user model follows Django's
    recommended pattern: credentials and permissions stay on
    :class:`~apps.accounts.models.User` while blog-specific fields (bio,
    website) live here. The relation targets ``settings.AUTH_USER_MODEL``, never
    an imported user class, so the app keeps working if the project swaps it.

    Attributes:
        user (User): The auth user this profile belongs to. Reachable back as
            ``user.author_profile``; deleting the user deletes the profile.
        display_name (str): The name shown to readers, e.g. in a post byline.
        bio (str): Free-form presentation text. Empty string when unset.
        website (str): Optional personal URL, validated as a URL.
        posts (QuerySet[Post]): Reverse accessor for the author's posts, created
            by ``Post.author``'s ``related_name``.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="author_profile",
    )
    display_name = models.CharField(max_length=80)
    bio = models.TextField(blank=True)
    website = models.URLField(blank=True)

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

    The slug and the code that fills it come from :class:`SluggedModel`; the
    inherited ``slug_source`` default already points at ``name``, so the tag
    reaches its page as ``/tags/django/`` without a line of its own.

    Attributes:
        name (str): The label as a human types it, unique across tags.
        slug (str): Inherited from :class:`SluggedModel`; derived from ``name``
            on the first save when left blank.
        posts (QuerySet[Post]): Reverse accessor for the tagged posts, created
            by ``Post.tags``'s ``related_name``.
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

    Inheriting from :class:`~apps.core.querysets.TimeStampedQuerySet` adds the
    date-based filters every timestamped model shares, so this class only holds
    what is specific to posts. The two levels compose:
    ``Post.objects.published().newest_first()``.
    """

    def published(self) -> "PostQuerySet":
        """Return only posts whose status is published.

        Returns:
            A queryset narrowed to published posts, ordered by the default
            model ordering.
        """
        return self.filter(status=Post.Status.PUBLISHED)

    def by_tag(self, slug: str) -> "PostQuerySet":
        """Return published posts carrying the tag identified by ``slug``.

        Args:
            slug: The slug of the tag to filter by.

        Returns:
            A queryset of matching published posts.
        """
        return self.published().filter(tags__slug=slug)


class Post(TimeStampedModel, SluggedModel):
    """A blog post authored by an :class:`Author` and labelled with tags.

    Two abstract bases carry the parts a post shares with the rest of the
    project: :class:`TimeStampedModel` brings ``created_at``/``updated_at`` and
    :class:`SluggedModel` brings ``slug`` plus the code that fills it. Pointing
    ``slug_source`` at ``title`` is all the configuration the base needs.

    Attributes:
        slug_source (str): Field the inherited slug is derived from.
        title (str): The headline, shown in listings and as the page title.
        slug (str): Inherited from :class:`SluggedModel`; derived from ``title``
            on the first save. Unique, because it identifies the post in its URL.
        author (Author): The profile that wrote the post. Deleting the author
            deletes their posts.
        body (str): The post content, unbounded text.
        tags (QuerySet[Tag]): Labels attached to the post; may be empty.
        status (Status): Publication state — ``DRAFT`` or ``PUBLISHED``.
        created_at (datetime): Inherited; stamped once, at creation.
        updated_at (datetime): Inherited; refreshed on every save.
        published_at (datetime | None): Stamped the first time the post becomes
            published; ``None`` while it is a draft.
        comments (QuerySet[Comment]): Reverse accessor for reader comments,
            created by ``Comment.post``'s ``related_name``.
        objects (PostQuerySet): Manager built from :class:`PostQuerySet`, so
            ``Post.objects.published()`` works.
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
        indexes = [models.Index(fields=["-published_at"])]
        verbose_name = "Post"
        verbose_name_plural = "Posts"

    def __str__(self) -> str:
        """Return the post title."""
        return self.title

    def get_absolute_url(self) -> str:
        """Return the canonical URL of the post detail page.

        Returns:
            The path to this post's detail view, resolved from its slug.
        """
        return reverse("blog:post-detail", kwargs={"slug": self.slug})

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Stamp ``published_at`` the first time the post is published.

        Only the blog-specific half of the save lives here. The ``super()``
        call continues into :meth:`SluggedModel.save`, which derives the slug,
        and from there into ``Model.save`` — each class in the chain adding one
        concern.

        Args:
            *args: Positional arguments forwarded to ``Model.save``.
            **kwargs: Keyword arguments forwarded to ``Model.save``.
        """
        if self.status == self.Status.PUBLISHED and self.published_at is None:
            self.published_at = timezone.now()
        super().save(*args, **kwargs)

    @property
    def is_published(self) -> bool:
        """Return whether the post is currently published."""
        return self.status == self.Status.PUBLISHED

    def approved_comments(self) -> QuerySet["Comment"]:
        """Return this post's approved comments, newest first.

        Returns:
            A queryset of approved comments ordered by creation time.
        """
        return self.comments.filter(is_approved=True)


class Comment(TimeStampedModel):
    """A reader comment attached to a single :class:`Post`.

    Attributes:
        post (Post): The commented post. Deleting the post deletes its comments.
        author_name (str): Name the reader typed; comments need no login.
        email (str): Reader's email, validated but never shown publicly.
        body (str): The comment text.
        is_approved (bool): Moderation flag — ``False`` until a moderator
            approves, and only approved comments are rendered.
        created_at (datetime): Inherited; stamped once, at creation.
        updated_at (datetime): Inherited; refreshed whenever a moderator edits
            the comment.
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
