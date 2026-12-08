# Recipes: data and audit

The [Data libraries](../libs/data-libs.md) page is the catalog: what each
library does and its "hello, world". This page goes one step further. It
gathers the **recipes that survive production**, with the traps that only show
up when the system has years of data, several teams touching it and
background tasks saving models without ever going through the admin.

The group is the same as in the [Production stack](../libs/production-stack.md):
versions with `django-reversion`, "what changed?" with `django-dirtyfields`,
spreadsheets with `django-import-export`, free-form tags with `django-taggit`
and, as an option, the model mixins from `django-extensions`.

!!! quote "Think like a child 🧒"
    Picture a **homework notebook** the teacher grades. The **photocopy of
    every page** kept in the drawer is reversion: you can go back to
    yesterday's drawing. The **highlighter** that marks only what you erased
    and rewrote is dirtyfields. The **copy machine** that copies the class list
    into the notebook (and back) is import-export. And the **colored stickers**
    on the cover are the tags. Each one solves one thing, but they all touch
    the same notebook.

## Use case

The blog from the `example/` project (`Post`, `Author`, `Tag`, `Comment`)
became the company's main product. Now the editor-in-chief asks:

- "I want to see **who changed** a post, **what changed**, and **undo** it in
  the admin — even when the change came from a task, not from a screen."
- "When a post is **published**, tell the team. Only when the status really
  changes, not on every save."
- "I got **500 posts in a spreadsheet**. I want to check before saving, and
  re-import the same spreadsheet without duplicating anything."
- "Authors want **free-form keywords** on top of the official tags."
- "Some authors leave the company: I want to **deactivate** them without
  deleting."

## Recipes

### 1. django-reversion — versions that work outside the admin

!!! quote "📖 Official documentation"
    - [django-reversion](https://django-reversion.readthedocs.io/en/stable/)
    - [Management commands (`deleterevisions`)](https://django-reversion.readthedocs.io/en/stable/commands.html)

```bash
uv add django-reversion
```

```python
# config/settings.py
INSTALLED_APPS: list[str] = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "reversion",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]
```

```bash
python manage.py migrate
```

Register the models **in `models.py` itself**, with the decorator. That way
the registration exists in every process that imports the model (web server,
Celery worker, management command), not only when the admin loads. Below,
only the fields that matter for the recipe; the full model lives in
`example/apps/blog/models.py`.

```python
# apps/blog/models.py
import reversion
from django.db import models

from apps.core.models import TimeStampedModel


@reversion.register(follow=["comments"])
class Post(TimeStampedModel):
    """A blog post; each revision also stores a snapshot of its comments."""

    class Status(models.TextChoices):
        """Publication state of a post."""

        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"

    title = models.CharField(max_length=200)
    author = models.ForeignKey("Author", on_delete=models.CASCADE, related_name="posts")
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )

    def __str__(self) -> str:
        """Return the post title."""
        return self.title


@reversion.register()
class Comment(TimeStampedModel):
    """A reader comment; registered so ``follow`` can snapshot it."""

    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="comments")
    body = models.TextField()

    def __str__(self) -> str:
        """Return the first characters of the comment."""
        return self.body[:40]
```

In the admin, swap `admin.ModelAdmin` for `VersionAdmin`. You get the
**History** and **Recover deleted** buttons:

```python
# apps/blog/admin.py
from django.contrib import admin
from reversion.admin import VersionAdmin

from apps.blog.models import Comment, Post


class CommentInline(admin.TabularInline):
    """Comments edited on the post page."""

    model = Comment
    extra = 0


@admin.register(Post)
class PostAdmin(VersionAdmin):
    """Post admin with history, revert and recover buttons."""

    list_display = ["title", "author", "status"]
    list_select_related = ["author"]
    search_fields = ["title"]
    inlines = [CommentInline]
```

So far this is what every tutorial shows. The trouble starts when the post is
saved **outside the admin**.

#### Outside the admin: `create_revision` in the service

Reversion only stores a version when `save()` happens **inside an open
revision**. In the admin, `VersionAdmin` opens the revision for you. In a
service, a task or a command, nobody opens it — and nothing is stored, with no
error at all.

```python
# apps/blog/services.py
import reversion

from apps.accounts.models import User
from apps.blog.models import Post


def publish_post(post: Post, editor: User) -> Post:
    """Publish a post and record who did it in the revision history.

    When the caller already runs inside a revision (a view using
    ``RevisionMixin``, for instance), the save simply joins it. Opening a
    nested block there would overwrite the outer revision's user and comment.

    Args:
        post: The post to publish.
        editor: The user responsible for the change.

    Returns:
        The saved post.
    """
    post.status = Post.Status.PUBLISHED
    if reversion.is_active():
        post.save()
        return post
    with reversion.create_revision():
        post.save()
        reversion.set_user(editor)
        reversion.set_comment("Published by the editorial flow")
    return post
```

In your own views (outside the admin), `RevisionMixin` opens one revision per
request that changes data (`POST`, `PUT`, `PATCH`, `DELETE`) and fills in the
logged-in user:

```python
# apps/blog/views.py
from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import UpdateView
from reversion.views import RevisionMixin

from apps.blog.forms import PostForm
from apps.blog.models import Post


class PostUpdateView(LoginRequiredMixin, RevisionMixin, UpdateView):
    """Edit a post; each submitted form becomes one revision signed by the user."""

    model = Post
    form_class = PostForm
    template_name = "blog/post_form.html"
```

The same mixin works on a DRF `ViewSet`: `class PostViewSet(RevisionMixin,
viewsets.ModelViewSet)`.

#### Reading the history and recovering a deleted post

```python
# apps/blog/history.py
from dataclasses import dataclass
from datetime import datetime

from reversion.models import Version

from apps.blog.models import Post


@dataclass(frozen=True)
class PostChange:
    """One entry of a post's history, ready for a template.

    Attributes:
        when: When the revision was saved.
        who: Username of the author of the change, or an empty string.
        comment: The comment attached to the revision.
        title: The post title as it was in that version.
    """

    when: datetime
    who: str
    comment: str
    title: str


def post_history(post: Post) -> list[PostChange]:
    """Return the versions of ``post``, newest first.

    Args:
        post: The post whose history is requested.

    Returns:
        One :class:`PostChange` per stored version; empty when none exist.
    """
    versions = Version.objects.get_for_object(post).select_related("revision__user")
    return [
        PostChange(
            when=version.revision.date_created,
            who=version.revision.user.get_username() if version.revision.user else "",
            comment=version.revision.comment,
            title=version.field_dict["title"],
        )
        for version in versions
    ]


def restore_deleted_post(post_id: int) -> None:
    """Bring back a deleted post from its last stored version.

    Args:
        post_id: Primary key the post had before it was deleted.

    Raises:
        Version.DoesNotExist: When no version of that post was ever stored.
    """
    version = Version.objects.get_deleted(Post).get(object_id=str(post_id))
    version.revision.revert(delete=False)
```

`revision.revert()` restores **the whole revision**: the post and the
comments that `follow` stored alongside it.

!!! danger "A save outside `create_revision` stores no version — silently"
    This is the most common hole. The edit screen records history, but the
    nightly task that updates the same model does not, and nobody notices
    until something needs undoing. Rule of thumb: **every service that changes
    a registered model opens `create_revision()`** (or relies on a revision
    already open, like `publish_post` above) and calls
    `set_user`/`set_comment`.

!!! danger "`update()`, `bulk_create()` and `bulk_update()` bypass reversion"
    Reversion listens to the `post_save` signal. Bulk operations do not send
    signals, so they never become versions. The blog admin's "Approve
    comments" action uses `queryset.update()`: fast, but **invisible in the
    history**. If the trail matters more than speed, save object by object
    inside a revision.

!!! warning "A nested revision overwrites the outer one"
    A `create_revision()` inside another does not create a separate revision:
    the inner block joins the outer one and, when it closes, **its user and
    comment replace the outer block's**. If your service runs inside a view
    with `RevisionMixin`, opening another block wipes out the request's "who
    did it". Use `reversion.is_active()` to open one only when nobody has.

!!! warning "`follow` multiplies storage"
    With `follow=["comments"]`, **every** save of a post also stores a copy of
    **all** its comments. Great for restoring the whole set, but a post with
    2,000 comments edited 50 times becomes 100,000 rows in the
    `reversion_version` table. Follow only what you need to restore together.

!!! warning "Do not `exclude` a required field"
    It is tempting to use `exclude=["updated_at"]` (together with
    `ignore_duplicates=True`) to skip versions where only the timestamp
    changed. It works for deduplication, but it **breaks revert**: the stored
    version has no `updated_at`, and the recovery `INSERT` fails with
    `NOT NULL constraint failed`. Only exclude fields that accept null or have
    a database default.

!!! tip "Schedule the cleanup with `deleterevisions`"
    The versions table only grows. Run the cleanup from a scheduler (cron,
    Celery beat) and keep only what someone will actually look at:

    ```bash
    python manage.py deleterevisions blog.Post --keep=20 --days=180
    ```

    `--keep=20` preserves the 20 most recent revisions of each post, and
    `--days=180` only deletes what is older than 180 days. Remember that the
    whole revision is deleted, including the versions of the followed
    comments.

**Goes well with:** `django-dirtyfields` (reacting to **one** field, below)
and `django-import-export` (admin imports also go through `save()`).

### 2. django-dirtyfields — react only when a field really changes

!!! quote "📖 Official documentation"
    - [django-dirtyfields](https://django-dirtyfields.readthedocs.io/en/stable/)

Reversion stores the **whole snapshot**. Many business rules only want to know
**whether one specific field changed** before saving: "did the status become
published?", "was the author swapped?".

```bash
uv add django-dirtyfields
```

No `INSTALLED_APPS` entry needed: it is just a model mixin.

```python
# apps/blog/models.py
from dirtyfields import DirtyFieldsMixin
from django.db import models

from apps.core.models import TimeStampedModel


class Post(DirtyFieldsMixin, TimeStampedModel):
    """A blog post that can tell which of its tracked fields changed.

    Attributes:
        FIELDS_TO_CHECK: The only fields dirtyfields compares, which keeps
            the check cheap and its meaning explicit.
    """

    class Status(models.TextChoices):
        """Publication state of a post."""

        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"

    FIELDS_TO_CHECK: list[str] = ["status", "author"]

    title = models.CharField(max_length=200)
    author = models.ForeignKey("Author", on_delete=models.CASCADE, related_name="posts")
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )

    def __str__(self) -> str:
        """Return the post title."""
        return self.title
```

The reaction lives in a `pre_save` receiver, and the side effect waits for the
`commit`:

```python
# apps/blog/signals.py
import logging
from typing import Any

from django.db import transaction
from django.db.models.signals import pre_save
from django.dispatch import receiver

from apps.blog.models import Post

logger = logging.getLogger(__name__)


@receiver(pre_save, sender=Post)
def announce_publication(
    sender: type[Post],
    instance: Post,
    update_fields: frozenset[str] | None = None,
    **kwargs: Any,
) -> None:
    """Log, after commit, every post that has just become published.

    The decision happens in ``pre_save``: the dirty state is still intact and
    does not depend on the order in which ``post_save`` receivers run. The side
    effect waits for ``on_commit`` so a rolled-back save announces nothing.

    Args:
        sender: The model class being saved.
        instance: The post about to be saved.
        update_fields: Fields passed to ``save(update_fields=...)``, if any.
        **kwargs: Remaining signal arguments, unused.
    """
    if update_fields is not None and "status" not in update_fields:
        return
    if "status" not in instance.get_dirty_fields():
        return
    if instance.status != Post.Status.PUBLISHED:
        return
    transaction.on_commit(lambda: logger.info("Post %s published", instance.pk))
```

```python
# apps/blog/apps.py
from importlib import import_module

from django.apps import AppConfig


class BlogConfig(AppConfig):
    """Blog app configuration that wires the signal receivers."""

    default_auto_field: str = "django.db.models.BigAutoField"
    name: str = "apps.blog"
    label: str = "blog"

    def ready(self) -> None:
        """Import the receivers module so ``@receiver`` connects them."""
        import_module("apps.blog.signals")
```

`get_dirty_fields()` returns a dictionary with the **old value** of each
changed field, for example `{"status": "draft"}`.

!!! warning "A `ForeignKey` only shows up with `check_relationship=True`"
    By default, `get_dirty_fields()` ignores relations. Swapping a post's
    author returns `{}`. To see the FK, ask explicitly:
    `post.get_dirty_fields(check_relationship=True)` — then you get
    `{"author": 7}`, with the old **id**.

!!! warning "Decide in `pre_save`, not in `post_save`"
    dirtyfields resets the "dirty" state in a `post_save` receiver it connects
    itself when the **first instance** of the model is created. Your app's
    receivers, connected earlier in `ready()`, usually run first — so
    `is_dirty()` inside a `post_save` works, but **by accident of ordering**.
    Read the state in `pre_save` (or in `save()`, before `super()`), and leave
    the effect to `transaction.on_commit`.

!!! warning "`update_fields` only resets the fields you saved"
    `post.save(update_fields=["title"])` writes only the title and marks only
    the title as clean. If the status also changed in memory, it **stays
    dirty** after the save. And watch out for `auto_now`: `updated_at` only
    reaches the database if it is in the list —
    `save(update_fields=["status", "updated_at"])`.

!!! danger "Bulk operations skip `save()`"
    `Post.objects.filter(...).update(status="published")`, `bulk_update()` and
    `bulk_create()` neither call `save()` nor send signals. dirtyfields sees
    nothing and the publication notice **never goes out**. If the rule
    matters, loop with `save()` or call the same domain function explicitly.

!!! tip "Ask by name instead of a bare `is_dirty()`"
    `FIELDS_TO_CHECK` makes the check cheap, but it has a side effect: fields
    outside the list become **invisible**. If another rule ever needs a new
    field, widening the list makes every "generic" `is_dirty()` in the system
    fire more often. So write `"status" in instance.get_dirty_fields()` rather
    than `instance.is_dirty()`: the intent stays in the code, and widening the
    list does not change anyone else's behavior.

!!! tip "New object: everything is dirty"
    Before the first `save()`, every tracked field shows up as changed. If the
    rule is "only on edit", test `instance._state.adding` first.

**Goes well with:** `django-reversion` (dirtyfields decides **whether** to
react; reversion stores **what it was**) and [Celery](../libs/celery.md)
(`on_commit` is the right place to enqueue the task).

### 3. django-import-export — spreadsheets with a rehearsal before saving { #django-import-export }

!!! quote "📖 Official documentation"
    - [django-import-export](https://django-import-export.readthedocs.io/en/stable/)

```bash
uv add django-import-export
```

```python
# config/settings.py
INSTALLED_APPS: list[str] = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "import_export",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]

IMPORT_EXPORT_ESCAPE_FORMULAE_ON_EXPORT: bool = True
```

The `Resource` is the contract between the spreadsheet and the model. Three
decisions make the difference in production: a **natural key** (the `slug`,
not the database `id`), **relations by name** (the author by name, not by a
number) and a **fixed number of queries** on export.

```python
# apps/blog/resources.py
from typing import Any

from django.db.models import Count, QuerySet
from import_export import fields, resources
from import_export.widgets import ForeignKeyWidget, ManyToManyWidget

from apps.blog.models import Author, Post, Tag


class PostResource(resources.ModelResource):
    """Spreadsheet mapping for posts, keyed by slug instead of id.

    Attributes:
        author: Resolved by the author's display name, not by a raw id.
        tags: Comma-separated tag names, matched against existing tags.
        comment_count: Export-only column filled by an annotation.
    """

    author = fields.Field(
        attribute="author",
        column_name="author",
        widget=ForeignKeyWidget(Author, field="display_name"),
    )
    tags = fields.Field(
        attribute="tags",
        column_name="tags",
        widget=ManyToManyWidget(Tag, separator=",", field="name"),
    )
    comment_count = fields.Field(
        attribute="comment_count",
        column_name="comments",
        readonly=True,
    )

    class Meta:
        model = Post
        fields = ("slug", "title", "body", "status", "author", "tags", "comment_count")
        import_id_fields = ("slug",)
        skip_unchanged = True
        report_skipped = True
        clean_model_instances = True

    def filter_export(self, queryset: QuerySet[Post], **kwargs: Any) -> QuerySet[Post]:
        """Load every relation the export touches in a fixed number of queries.

        Args:
            queryset: The posts chosen for export (all of them, or the admin's
                filtered changelist).
            **kwargs: Extra export options, forwarded unchanged.

        Returns:
            The same posts with author, tags and comment count preloaded.
        """
        queryset = super().filter_export(queryset, **kwargs)
        return (
            queryset.select_related("author")
            .prefetch_related("tags")
            .annotate(comment_count=Count("comments"))
        )
```

To import outside the admin (a large file, a scheduled job), a management
command that **rehearses by default** and only writes with `--commit`:

```python
# apps/blog/management/commands/import_posts.py
from pathlib import Path
from typing import Any

import tablib
from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.blog.resources import PostResource


class Command(BaseCommand):
    """Import posts from a CSV file, as a dry run unless ``--commit`` is given."""

    help = "Import posts from a CSV file (dry run by default)."

    def add_arguments(self, parser: CommandParser) -> None:
        """Declare the CSV path and the ``--commit`` switch.

        Args:
            parser: The argument parser of the command.
        """
        parser.add_argument("path", type=Path)
        parser.add_argument("--commit", action="store_true")

    def handle(self, *args: Any, **options: Any) -> None:
        """Validate every row and only write when ``--commit`` is passed.

        Args:
            *args: Positional arguments, unused.
            **options: Parsed command-line options.

        Raises:
            CommandError: When any row fails validation or raises an error.
        """
        path: Path = options["path"]
        dataset = tablib.Dataset().load(path.read_text(encoding="utf-8"), format="csv")
        result = PostResource().import_data(
            dataset,
            dry_run=not options["commit"],
            raise_errors=False,
            rollback_on_validation_errors=True,
        )
        for invalid in result.invalid_rows:
            self.stderr.write(f"Row {invalid.number}: {invalid.error_dict}")
        for number, errors in result.row_errors():
            for error in errors:
                self.stderr.write(f"Row {number}: {error.error}")
        if result.has_errors() or result.has_validation_errors():
            raise CommandError("Nothing was saved: fix the spreadsheet and run again.")
        mode = "saved" if options["commit"] else "rehearsed (use --commit)"
        self.stdout.write(f"{dict(result.totals)} — {mode}")
```

```bash
python manage.py import_posts posts.csv
python manage.py import_posts posts.csv --commit
python manage.py import_posts posts.csv --commit
```

The second run with `--commit` saves; the third shows `'skip': 1` for each
unchanged row — thanks to `skip_unchanged` and the `slug` as key,
re-importing the same spreadsheet **duplicates nothing**.

!!! warning "A validation error does not roll the import back on its own"
    With `raise_errors=False`, a row with an **error** (an exception) makes
    import-export roll the transaction back. But an **invalid** row (it failed
    model validation) does not: the good rows are saved and the bad ones are
    left out. If the spreadsheet is "all or nothing", pass
    `rollback_on_validation_errors=True`, as in the command above.

!!! warning "A `dehydrate_*` with a query inside is a disguised N+1"
    A computed column with `def dehydrate_<field>(self, post)` that runs
    `post.comments.count()` or `post.something_set.order_by(...).last()` fires
    **one query per row**. Exporting 50,000 rows becomes 50,000 queries and
    the admin request times out. Load everything at once in `filter_export`
    (which runs both in the admin and in code) with `select_related`,
    `prefetch_related` and `annotate`. The `PostResource` above exports any
    number of posts in 3 queries.

!!! danger "An exported spreadsheet can become an attack"
    A cell starting with `=` is executed as a formula when someone opens the
    file in Excel (*CSV injection*). If the content comes from users (post
    titles, comments), turn on `IMPORT_EXPORT_ESCAPE_FORMULAE_ON_EXPORT = True`.

!!! tip "`import_id_fields` with a natural key"
    The default is `id`. A spreadsheet coming from outside does not know your
    ids, and using `id` makes every re-import **create** new rows. Pick a
    unique, stable field (`slug`, a code, an email) as the key.

!!! tip "Rehearse before saving"
    In the admin, the import screen already rehearses: it previews row by row
    and only saves when you confirm. In code, do the same with `dry_run=True`.
    A spreadsheet never goes straight into the database.

The import/export buttons in the admin are in the
[Supercharged admin](admin.md#import-export-no-admin) recipe.

**Goes well with:** `django-reversion` (each imported row goes through
`save()`; if the import runs inside `create_revision()`, it becomes a
revision) and [`openpyxl`/`xlsxwriter`](../libs/production-stack.md) when the
report needs formatting `tablib` does not do.

### 4. django-taggit — free-form keywords, with their own table

!!! quote "📖 Official documentation"
    - [django-taggit](https://django-taggit.readthedocs.io/en/stable/)

The blog already has the `Tag` model: a **curated taxonomy**, with its own
page. Taggit comes in for something else: **free-form keywords** the author
types separated by commas, without anyone registering them first.

```bash
uv add django-taggit
```

```python
# config/settings.py
INSTALLED_APPS: list[str] = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "taggit",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]

TAGGIT_CASE_INSENSITIVE: bool = True
```

Use **your own link table** (`through`) with a real `ForeignKey` to the post,
instead of the default generic table:

```python
# apps/blog/models.py
from django.db import models
from taggit.managers import TaggableManager
from taggit.models import TaggedItemBase


class PostKeyword(TaggedItemBase):
    """Typed through table: a real FK to Post instead of a generic relation."""

    content_object = models.ForeignKey(
        "Post",
        on_delete=models.CASCADE,
        related_name="keyword_items",
    )

    class Meta:
        db_table = "blog_post_keyword"


class Post(models.Model):
    """A blog post with free-form keywords typed by its author."""

    title = models.CharField(max_length=200)
    keywords = TaggableManager(
        through=PostKeyword,
        blank=True,
        help_text="Comma-separated, e.g. django, orm, performance",
    )

    def __str__(self) -> str:
        """Return the post title."""
        return self.title
```

```python
# apps/blog/selectors.py
from django.db.models import QuerySet

from apps.blog.models import Post


def posts_with_keyword(keyword: str) -> QuerySet[Post]:
    """Return the posts carrying ``keyword``, with keywords preloaded.

    Args:
        keyword: The keyword to look for, in any letter case.

    Returns:
        Matching posts, each listed once; empty when none match.
    """
    return (
        Post.objects.filter(keywords__name__iexact=keyword)
        .prefetch_related("keywords")
        .distinct()
    )
```

```python
post.keywords.add("Django", "ORM")
post.keywords.names()
Post.keywords.most_common()[:10]
```

!!! warning "The default table is generic — and assumes an integer `id`"
    Without `through`, taggit stores everything in a single
    `taggit_taggeditem` table with `content_type` + `object_id` (a
    `GenericForeignKey`). Every tag lookup goes through this table shared by
    **all** models, with no FK for the database to enforce integrity. And
    `object_id` is an integer: a model with a `UUID` key needs
    `GenericUUIDTaggedItemBase`. With a typed `through` you get a real FK, its
    own index, and moving tags between two posts becomes a simple
    `PostKeyword.objects.filter(...).update(content_object=...)`.

!!! warning "Letter case creates duplicate tags"
    Without `TAGGIT_CASE_INSENSITIVE = True`, "Django" and "django" are two
    different tags, and the tag cloud shows both. Turn it on before you have
    data; afterwards, it is a cleanup migration.

!!! tip "Prefetch in lists, `distinct()` in filters"
    `post.keywords.all()` in a list of posts is one query per post. Use
    `prefetch_related("keywords")`. And filtering by several tags
    (`keywords__name__in=[...]`) repeats the post once per matching tag —
    close it with `.distinct()`.

!!! tip "A tag is not a list of strings"
    Taggit is for labels that **people** choose and reuse. We have seen
    `TaggableManager` used to store "which fields were edited by hand" —
    internal data, never reused, that ends up mixed into the system's shared
    tag table. For that, a `JSONField(default=list)` (or `ArrayField` on
    PostgreSQL) is simpler and does not pollute the tag cloud.

**Goes well with:** `django-autocomplete-light` (the `[tags]` extra gives a
searchable tag widget) and `django-import-export` (`ManyToManyWidget` reads
"a, b, c" from one cell).

### 5. django-extensions — model mixins (optional)

!!! quote "📖 Official documentation"
    - [django-extensions: Model Extensions](https://django-extensions.readthedocs.io/en/stable/model_extensions.html)

`django-extensions` is famous for its development commands (`shell_plus`,
`graph_models`, `runserver_plus`). It also ships abstract model classes:
`TimeStampedModel` (`created`/`modified` fields), `ActivatorModel`
(active/inactive status with dates) and `TitleSlugDescriptionModel`.

```bash
uv add django-extensions
```

```python
# apps/blog/models.py
from django.conf import settings
from django.db import models
from django_extensions.db.models import ActivatorModel, TimeStampedModel


class Author(ActivatorModel, TimeStampedModel):
    """An author profile that can be deactivated instead of deleted."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    display_name = models.CharField(max_length=80)

    def __str__(self) -> str:
        """Return the author's public name."""
        return self.display_name
```

```python
Author.objects.active()
Author.objects.inactive()
```

!!! warning "`ActivatorModel` does not stamp the deactivation"
    The mixin fills `activate_date` on the first save, but it does **not**
    fill `deactivate_date` when `status` becomes inactive: that field is a
    *scheduled* date you set yourself. And `.active()` looks **only at
    `status`**, ignoring both dates. If you need "inactive since", stamp it in
    a `pre_save` (or a service) when the status changes — dirtyfields helps.

!!! warning "A custom manager hides `.active()`"
    `ActivatorModel` declares `objects = ActivatorModelManager()`. If your
    model declares another `objects` (like the blog's
    `PostQuerySet.as_manager()`), `.active()` disappears. Make your queryset
    inherit from `ActivatorQuerySet` to keep both.

!!! warning "`modified` and `update_fields`"
    `modified` is updated in memory on every `save()`, but with
    `save(update_fields=["status"])` it **does not reach the database**.
    Include it in the list: `save(update_fields=["status", "modified"])`. For a
    bulk fix that must not touch the date, `save(update_modified=False)`.

!!! tip "Do you really need the dependency?"
    The `example/` project already has `TimeStampedModel` and `SluggedModel`
    in `apps.core.models`, ten lines each, with the project's own names
    (`created_at`/`updated_at`). Pulling `django-extensions` into the runtime
    **just for two mixins** pays for a whole dependency to get very little. It
    is worth it when you already use the development commands — and even then,
    do not mix the two `TimeStampedModel`s: pick **one** field naming
    convention for the whole project.

**Goes well with:** `django-dirtyfields` (stamping the deactivation when
`status` changes) and [django-model-utils](../libs/data-libs.md) as a more
model-focused alternative.

### 6. django-tenants — one database, many customers

When the same system serves several customers with isolated data (one
PostgreSQL schema per customer), the audit and import recipes above still
apply, but **each one runs inside the customer's schema**. The full recipe,
with the migration and background-task traps, is in
[django-tenants](../libs/django-tenants.md).

## Recap

- **reversion**: register in `models.py`; every service that saves opens
  `create_revision()` (or joins an open one via `is_active()`); `update()`
  and bulk operations store no version; `follow` costs storage and
  `deleterevisions` needs a schedule; do not exclude a required field.
- **dirtyfields**: explicit `FIELDS_TO_CHECK`, FKs only with
  `check_relationship=True`, decide in `pre_save` and act in `on_commit`;
  `update_fields` only resets what was saved.
- **import-export**: natural key in `import_id_fields`, `skip_unchanged`,
  rehearsal with `dry_run`, `rollback_on_validation_errors` for "all or
  nothing", `filter_export` against N+1, and formula escaping.
- **taggit**: typed `through`, `TAGGIT_CASE_INSENSITIVE`, prefetch +
  `distinct()`; do not use tags as an internal list.
- **django-extensions**: optional; know what `ActivatorModel` does not do,
  and do not mix it with your own mixins.

Back to [Recipes](index.md).
