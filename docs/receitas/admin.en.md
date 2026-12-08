# Recipes: supercharged admin

In a small project, the admin is a convenience CRUD. In a project with dozens
of models and years of data, it becomes the **internal team's working tool** —
and it starts to hurt: the author select takes ages to open, the list page
fires hundreds of queries, the sidebar filter lists 40,000 options.

This page gathers the recipes that fix those pains, **in the right order**:
first what Django already does, then the libraries for when the native tools
are not enough. The admin basics are in the [tutorial](../tutorial/admin.md)
and the [reference](../referencia/admin.md); here the focus is scale.

!!! quote "Think like a child 🧒"
    The admin is the classroom's **toy box**. With ten toys, you dump the box
    on the floor and find everything. With ten thousand, you need **labeled
    drawers** (filters), someone who **fetches for you** when you say the
    start of the name (autocomplete), and **shelves you arrange by hand** (drag
    and drop). And one rule: do not empty the whole box just to look at one
    toy.

## Use case

The blog from the `example/` project (`Post`, `Author`, `Tag`, `Comment`)
grew. The editorial team uses the admin all day and complains:

- "The post list is **slow** to load."
- "To pick a comment's **post**, the select loads every post."
- "When moderating, I want to pick the **author** first and see **only their
  posts**."
- "The author filter in the sidebar became **huge**."
- "I want to set the **order of the tags** in the menu by dragging."
- "I need to **export** what I filtered to a spreadsheet."

## Recipes

### 1. Native admin — `list_select_related`, `autocomplete_fields` and `search_fields`

!!! quote "📖 Official documentation"
    - [The Django admin site](https://docs.djangoproject.com/en/stable/ref/contrib/admin/)

Before installing anything, configure what Django already has. Half of the
complaints above disappear here.

```python
# apps/blog/admin.py
from django.contrib import admin
from django.db.models import Count, QuerySet
from django.http import HttpRequest

from apps.blog.models import Author, Comment, Post, Tag


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    """Post admin tuned for large tables."""

    list_display = ["title", "author", "status", "comment_count", "tag_names"]
    list_filter = ["status", ("author", admin.RelatedOnlyFieldListFilter)]
    list_select_related = ["author"]
    list_per_page = 50
    search_fields = ["title", "=slug", "author__display_name"]
    autocomplete_fields = ["author", "tags"]
    show_full_result_count = False

    def get_queryset(self, request: HttpRequest) -> QuerySet[Post]:
        """Annotate the comment count and prefetch tags for the list.

        Args:
            request: The current admin request.

        Returns:
            Posts with ``comment_count`` and their tags preloaded.
        """
        return (
            super()
            .get_queryset(request)
            .annotate(comment_count=Count("comments"))
            .prefetch_related("tags")
        )

    @admin.display(description="Comments", ordering="comment_count")
    def comment_count(self, obj: Post) -> int:
        """Return the annotated number of comments.

        Args:
            obj: The post of the current row.

        Returns:
            How many comments the post has.
        """
        return getattr(obj, "comment_count", 0)

    @admin.display(description="Tags")
    def tag_names(self, obj: Post) -> str:
        """Return the post's tags, read from the prefetch cache.

        Args:
            obj: The post of the current row.

        Returns:
            Tag names joined by commas.
        """
        return ", ".join(tag.name for tag in obj.tags.all())


@admin.register(Author)
class AuthorAdmin(admin.ModelAdmin):
    """Authors; ``search_fields`` feeds every autocomplete pointing here."""

    list_display = ["display_name", "user"]
    list_select_related = ["user"]
    search_fields = ["display_name", "user__username"]


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    """Tags; searchable so posts can pick them by autocomplete."""

    list_display = ["name", "slug"]
    search_fields = ["name"]


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    """Comment moderation; the post is picked by autocomplete."""

    list_display = ["author_name", "post", "is_approved", "created_at"]
    list_select_related = ["post"]
    list_filter = ["is_approved"]
    search_fields = ["author_name", "body"]
    autocomplete_fields = ["post"]
```

With 20 posts or with 20,000, this list page fires the **same number of
queries**. Without `get_queryset`, there would be two extra queries **per
row**: one to count comments, another for the tags.

!!! warning "Where the N+1 hides in the admin"
    For a `ForeignKey` shown directly in `list_display` (like `author`),
    Django already applies `select_related` on its own. The N+1 comes from
    three places it does **not** guess:

    - a `list_display` method that touches a **ManyToMany** or reverse
      relation (`obj.tags.all()`, `obj.comments.count()`) →
      `prefetch_related` or `annotate` in `get_queryset`;
    - a related model's `__str__` that touches **another** relation
      (`Comment.__str__` uses `self.post`) → full path in
      `list_select_related`;
    - columns with `__` (`author__user__email`) → add the path to
      `list_select_related`.

    Measure with the [Debug Toolbar](../referencia/performance.md) open on the
    list page, not by eye.

!!! danger "A select with the whole table inside"
    By default, every `ForeignKey` in a form becomes a `<select>` with **every
    row** of the related table. With 50,000 posts, a comment's page renders
    50,000 `<option>` tags — and does it again for each inline row. Use
    `autocomplete_fields` (AJAX search) or `raw_id_fields` (just the id, with
    a lookup icon). Sidebar filters have the same problem:
    `RelatedOnlyFieldListFilter` shows only the authors that have posts, but
    still lists all of them.

!!! warning "`autocomplete_fields` requires `search_fields` on the other side"
    `AuthorAdmin` **must** declare `search_fields`, or `manage.py check` fails
    with `admin.E040`. The search also honors the target admin's
    `get_queryset` and view permission: whoever cannot view authors cannot
    search for them.

!!! tip "Cheap search on a large table"
    `search_fields = ["title"]` generates `ILIKE '%term%'`, which uses no
    index. For code or slug fields, use the prefixes: `"=slug"` (exact match)
    and `"^title"` (starts with). And `show_full_result_count = False` skips
    the extra whole-table `COUNT(*)` on every search or filter.

!!! tip "The admin as a reading tool"
    In systems with serious business rules (money, stock, audit trails), a
    pattern that works well is: the admin **reads and investigates**, and
    every state change goes through the services. Trail models stay read-only
    (`has_add_permission`, `has_change_permission` and `has_delete_permission`
    returning `False`), and admin **actions** call the same service function
    the API calls — never a `queryset.update()` that skips validation,
    signals and history. See why in [Data and audit](data-audit.md).

**Goes well with:** everything below. The libraries on this page **assume**
the native setup is already in place.

### 2. django-autocomplete-light — autocomplete outside the admin and dependent fields

!!! quote "📖 Official documentation"
    - [django-autocomplete-light](https://django-autocomplete-light.readthedocs.io/en/master/)

The native `autocomplete_fields` covers the admin. `dal` comes in when you
need autocomplete **in the site's own forms** (not only in the admin), or a
field that **depends on another**: pick the author and the post select shows
only their posts.

```bash
uv add django-autocomplete-light
```

```python
# config/settings.py
INSTALLED_APPS: list[str] = [
    "dal",
    "dal_select2",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]
```

Each select is fed by a **JSON view**. The posts view reads the values
**forwarded** by the form:

```python
# apps/blog/autocomplete.py
from dal_select2.views import Select2QuerySetView
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import QuerySet

from apps.blog.models import Author, Post


class AuthorAutocomplete(LoginRequiredMixin, Select2QuerySetView):
    """JSON endpoint feeding the author select, searched by display name."""

    model = Author
    search_fields = ["display_name", "user__username"]

    def get_queryset(self) -> QuerySet[Author]:
        """Return the matching authors in a stable order.

        Returns:
            Authors whose name matches the typed text.
        """
        return super().get_queryset().order_by("display_name")


class PostAutocomplete(LoginRequiredMixin, Select2QuerySetView):
    """JSON endpoint feeding the post select, narrowed by forwarded values.

    Reads two forwarded keys: ``author`` (the id picked in another field of
    the same form) and ``published_only`` (a constant fixed by the form).
    """

    model = Post
    search_fields = ["title"]

    def get_queryset(self) -> QuerySet[Post]:
        """Return the posts the current user may pick.

        Returns:
            Posts matching the typed text, filtered by the forwarded author
            and, for non-staff users or when asked, by publication status.
        """
        queryset = super().get_queryset().select_related("author")
        author_id = self.forwarded.get("author")
        if author_id:
            queryset = queryset.filter(author_id=author_id)
        if self.forwarded.get("published_only") or not self.request.user.is_staff:
            queryset = queryset.published()
        return queryset.order_by("-created_at")
```

```python
# apps/blog/urls.py
from django.urls import URLPattern, path

from apps.blog import views
from apps.blog.autocomplete import AuthorAutocomplete, PostAutocomplete

app_name = "blog"

urlpatterns: list[URLPattern] = [
    path("", views.PostListView.as_view(), name="post-list"),
    path("posts/new/", views.PostCreateView.as_view(), name="post-create"),
    path("posts/<slug:slug>/", views.PostDetailView.as_view(), name="post-detail"),
    path("posts/<slug:slug>/edit/", views.PostUpdateView.as_view(), name="post-update"),
    path(
        "posts/<slug:slug>/delete/", views.PostDeleteView.as_view(), name="post-delete"
    ),
    path(
        "posts/<slug:slug>/comment/",
        views.CommentCreateView.as_view(),
        name="comment-create",
    ),
    path(
        "autocomplete/authors/",
        AuthorAutocomplete.as_view(),
        name="author-autocomplete",
    ),
    path(
        "autocomplete/posts/",
        PostAutocomplete.as_view(),
        name="post-autocomplete",
    ),
]
```

The form declares what to forward. `"author"` sends the value of the `author`
field of the same form; `forward.Const` sends a fixed value:

```python
# apps/blog/admin_forms.py
from dal import forward
from dal_select2.widgets import ModelSelect2
from django import forms

from apps.blog.models import Author, Comment


class CommentModerationForm(forms.ModelForm):
    """Admin form where picking an author narrows the post select.

    ``author`` is not a model field: it only exists so its value can be
    forwarded to the post autocomplete, which filters by it.
    """

    author = forms.ModelChoiceField(
        queryset=Author.objects.all(),
        required=False,
        label="Post author",
        widget=ModelSelect2(url="blog:author-autocomplete"),
    )

    class Meta:
        model = Comment
        fields = ["author", "post", "author_name", "email", "body", "is_approved"]
        widgets = {
            "post": ModelSelect2(
                url="blog:post-autocomplete",
                forward=["author", forward.Const(True, "published_only")],
            ),
        }
```

```python
# apps/blog/admin.py
from django.contrib import admin

from apps.blog.admin_forms import CommentModerationForm
from apps.blog.models import Comment


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    """Comment moderation with a dependent post select."""

    form = CommentModerationForm
    list_display = ["author_name", "post", "is_approved", "created_at"]
    list_select_related = ["post"]
    list_filter = ["is_approved"]
    search_fields = ["author_name", "body"]
```

The same `CommentModerationForm` works in a regular site view: just render
`{{ form.media }}` in the template.

!!! danger "The autocomplete view is a public URL"
    A `dal` view is a JSON endpoint like any other, and it **does not require
    login by default**: only item creation (`create_field`) checks
    permissions. Without `LoginRequiredMixin`, anyone can list your authors by
    typing letters. And logging in is not enough: **restrict `get_queryset` to
    what the user may see** (draft posts, another customer's data). In
    production, every autocomplete view filters by the user's scope before
    applying the search.

!!! warning "`dal` before the admin in `INSTALLED_APPS`"
    The official docs ask for `dal` and `dal_select2` **before**
    `django.contrib.admin`, so that `dal`'s widget templates override the
    admin's.

!!! warning "What arrives in `forwarded` is browser text"
    `self.forwarded` comes from JavaScript: ids arrive as strings and anyone
    can send any value. Treat it as user input — filter by the user's scope
    **after** applying the forwarded value, never trust it to grant access.

!!! tip "One view, several flags — in moderation"
    `forward.Const(True, "published_only")` lets a single view serve several
    forms with small variations. Handy, but a view with ten flags turns into a
    maze of `if`s. When the behavior really differs, write another view.

!!! info "dal 5"
    Version 5 requires Django 5.2+, keeps `dal_select2` and adds a new
    frontend, `dal_alight` (a web component, no jQuery). If your code
    overrides `get_create_option()` (to translate the "Create" option, for
    example) or `post()`, read the
    [upgrade guide](https://django-autocomplete-light.readthedocs.io/en/master/upgrade_from_v4_to_v5.html):
    the hooks changed.

**Goes well with:** `django-taggit` (the `django-autocomplete-light[tags]`
extra) and `django-filter`, when the same autocomplete feeds list filters on
the site.

### 3. django-admin-autocomplete-filter — a searchable sidebar filter

!!! quote "📖 Official documentation"
    - [django-admin-autocomplete-filter](https://github.com/farhan0581/django-admin-autocomplete-filter)

`list_filter = ["author"]` draws **one link per author** in the sidebar. With
thousands of authors, the sidebar becomes an endless scroll and the page gets
heavy. This library swaps the filter for a **search box**, reusing the
admin's native autocomplete.

```bash
uv add django-admin-autocomplete-filter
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
    "admin_auto_filters",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]
```

```python
# apps/blog/admin.py
from typing import Any

from admin_auto_filters.filters import AutocompleteFilter
from django.contrib import admin
from django.db.models import Model, QuerySet

from apps.blog.models import Author, Post


class AuthorFilter(AutocompleteFilter):
    """Sidebar filter that searches authors instead of listing all of them."""

    title = "Author"
    field_name = "author"

    @staticmethod
    def get_queryset_for_field(model: type[Model], name: str) -> QuerySet[Any]:
        """Return every row of the related model the filter points at.

        Overridden because the library's version calls a descriptor method
        whose signature changed in Django 6.1.

        Args:
            model: The model being listed in the changelist.
            name: The relation the filter is declared on.

        Returns:
            All rows of the related model, from its default manager.
        """
        related_model = model._meta.get_field(name).related_model
        return related_model._default_manager.all()


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    """Posts filtered by a searchable author box."""

    list_display = ["title", "author", "status"]
    list_filter = [AuthorFilter, "status"]
    list_select_related = ["author"]
    search_fields = ["title"]


@admin.register(Author)
class AuthorAdmin(admin.ModelAdmin):
    """Authors; ``search_fields`` is what the filter searches."""

    list_display = ["display_name", "user"]
    search_fields = ["display_name", "user__username"]
```

!!! danger "Unmaintained library: it breaks on Django 6.1"
    The latest release (0.7.1) dates from **September 2021**. We tested it on
    Django 6.0: it works. On **Django 6.1** the list page crashes with
    `TypeError: ForwardManyToOneDescriptor.get_queryset() missing 1 required
    keyword-only argument: 'instance'`, because the library calls an internal
    Django method whose signature changed. The `get_queryset_for_field` above
    works around it (and works on both versions). This is exactly the risk of
    depending on a thin, unmaintained library: before adopting it, read the
    [What was left out](../libs/production-stack.md) section — maybe
    `RelatedOnlyFieldListFilter` plus a good `search_fields` is enough.

!!! warning "`search_fields` on the target admin is mandatory"
    The filter uses `AuthorAdmin`'s search. Without `search_fields` there, the
    box opens empty.

!!! warning "Watch out for an inherited `Media`"
    To inject the filter's JavaScript, the library **writes** into your
    `ModelAdmin`'s `Media` class. If the admin inherits `class Media` from a
    shared base class, the **base** is what gets changed — and the JS leaks
    into every child admin. That is why real projects often have an empty
    `class Media: pass` in each admin that uses the filter: it gives each
    admin its own class.

**Goes well with:** the native `autocomplete_fields` (same search, same
`search_fields`) and `django-autocomplete-light` when the filter needs its own
scoping rules.

### 4. django-admin-sortable2 — sort by dragging

!!! quote "📖 Official documentation"
    - [django-admin-sortable2](https://django-admin-sortable2.readthedocs.io/en/latest/)

The editor wants to choose the order of the tags in the site menu. Instead of
typing numbers into a `position` field, they drag the rows in the admin list.

```bash
uv add django-admin-sortable2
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
    "adminsortable2",
    "apps.core",
    "apps.accounts",
    "apps.blog",
]
```

The model needs an integer position field, and it must be the **first** item
of `Meta.ordering`:

```python
# apps/blog/models.py
from django.db import models

from apps.core.models import SluggedModel


class Tag(SluggedModel):
    """A label whose menu order is chosen by drag and drop in the admin."""

    name = models.CharField(max_length=40, unique=True)
    position = models.PositiveIntegerField(default=0, db_index=True)

    class Meta:
        db_table = "blog_tag"
        ordering = ["position"]

    def __str__(self) -> str:
        """Return the tag name."""
        return self.name
```

```python
# apps/blog/admin.py
from adminsortable2.admin import SortableAdminMixin
from django.contrib import admin

from apps.blog.models import Tag


@admin.register(Tag)
class TagAdmin(SortableAdminMixin, admin.ModelAdmin):
    """Tags ordered by drag and drop."""

    list_display = ["name", "slug"]
    search_fields = ["name"]
```

```bash
python manage.py makemigrations blog
python manage.py migrate
python manage.py reorder blog.Tag
```

`reorder` numbers the rows that already existed (they were all born with
`0`).

!!! warning "The mixin comes before `ModelAdmin`"
    `class TagAdmin(SortableAdminMixin, admin.ModelAdmin)` — in this order. To
    sort **inlines** (`SortableInlineAdminMixin`), the parent admin must
    inherit from `SortableAdminBase`.

!!! warning "Reordering uses `bulk_update`"
    Dragging a row saves the new positions with `bulk_update()`: no `save()`,
    no signals. In other words, it **stores no reversion version** and fires
    no dirtyfields rules. For a menu order, that is fine; if the position has
    auditable business value, it matters.

!!! tip "Dragging only works in the default order"
    If the user clicks another column header to sort, dragging is turned off
    in that view. That is on purpose: the position only makes sense in the
    position's own order.

**Goes well with:** the model's `Meta.ordering` (the order applies to the
whole site, not only the admin).

### 5. django-import-export in the admin — export what you filtered { #import-export-no-admin }

!!! quote "📖 Official documentation"
    - [django-import-export](https://django-import-export.readthedocs.io/en/stable/)

The `Resource`, the rehearsal before saving and the N+1 traps are in the
[Data and audit](data-audit.md#django-import-export) recipe. In the admin, the
detail that matters is that **the export honors the list's search and
filters**: the editor filters, clicks export and gets exactly that.

```python
# apps/blog/admin.py
from django.contrib import admin
from import_export.admin import ImportExportMixin
from reversion.admin import VersionAdmin

from apps.blog.models import Post
from apps.blog.resources import PostResource


@admin.register(Post)
class PostAdmin(ImportExportMixin, VersionAdmin):
    """Post admin with import/export buttons and revision history."""

    resource_classes = [PostResource]
    list_display = ["title", "author", "status"]
    list_filter = ["status"]
    list_select_related = ["author"]
    search_fields = ["title"]
```

!!! tip "It stacks with `VersionAdmin`"
    import-export keeps the `change_list_template` that was already there and
    draws its buttons on top. That is why `ImportExportMixin` + `VersionAdmin`
    shows the import, export **and** recover-deleted buttons on the same page.

!!! tip "Export only? Use the action"
    If the team must not import anything through the admin, use
    `ExportActionMixin`: export becomes an **action** on the selected rows,
    and the import button does not even appear. Split the permissions too:
    import-export honors `IMPORT_EXPORT_IMPORT_PERMISSION_CODE` and
    `IMPORT_EXPORT_EXPORT_PERMISSION_CODE`.

**Goes well with:** `django-reversion` (each row imported through the admin
becomes a revision when the admin is a `VersionAdmin`).

### 6. Rich text in the admin — do not use `django-summernote`

Many older projects install `django-summernote` to get a rich editor in the
admin. We do not recommend it for a new project: it is built on jQuery, extra
plugins tend to end up as JavaScript files copied into the project, and the
HTML it stores needs sanitizing just like any other editor's.

Prefer a modern, maintained editor (`django-tinymce` or `django-ckeditor-5`),
always sanitizing the HTML on output. The comparison and the example are in
[UI libraries: WYSIWYG editors](../libs/ui-libs.md).

## Recap

- **Native first**: `list_select_related` for nested FKs, `get_queryset` with
  `annotate`/`prefetch_related` for computed columns, `autocomplete_fields`
  or `raw_id_fields` against giant selects, `search_fields` with `=`/`^`,
  `show_full_result_count = False`.
- **dal**: for autocomplete outside the admin and dependent fields
  (`forward`); the JSON view needs login **and** scoping.
- **admin-autocomplete-filter**: fixes the giant sidebar filter, but it has
  been unmaintained since 2021 and needs a tweak for Django 6.1.
- **admin-sortable2**: drag to sort; `ordering[0]` is the position, and
  reordering does not go through `save()`.
- **import-export in the admin**: exports what was filtered; stacks with
  `VersionAdmin`.
- **Rich editor**: avoid summernote; use a maintained editor and sanitize.

Back to [Recipes](index.md).
