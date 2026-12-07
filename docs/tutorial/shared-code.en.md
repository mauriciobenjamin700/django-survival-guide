# Shared code between apps

!!! info "Starting point"
    This page closes the tutorial. You have the whole blog running: models,
    admin, class-based views, templates, forms and login. Now we look back and
    notice something that slipped by while you were building.

You wrote the same code more than once. Not out of carelessness — that is how it
grew. This is the moment to collect what **does not belong to the blog** and put
it where any app in the project can reach it.

!!! quote "Think like a child 🧒"
    Every room in the house has its own things: the kid's room has the toys, the
    kitchen has the pans. But the **hammer** lives in a toolbox in the hallway,
    because everybody needs it once in a while. Nobody buys one hammer per room.

    And notice the other half of the rule: the toy does **not** go into the
    toolbox. The box holds what serves any room — not what belongs to one.

## What got repeated

Open `apps/blog/models.py` and look. It is all there:

| Repetition | Where | Is it blog code? |
| --- | --- | --- |
| `created_at` + `updated_at` | `Post` and `Comment` | No — any table wants it |
| `if not self.slug: self.slug = slugify(...)` | `Tag.save` and `Post.save` | No — anything with a URL wants it |
| `{% block title %}... — Blog{% endblock %}` | 4 templates | No — it is the site's `<title>` |

None of those lines talk about *blogs*. They talk about "table row", "readable
URL" and "page title" — the concerns of any app you write next: a shop, a forum,
a dashboard.

!!! tip "The rule of three"
    Writing it twice is cheap. When the **third** copy shows up, it is not going
    away on its own: extracting becomes the shortest path. That is where we are.

## Step 1 — the `core` app

Same procedure as the other apps, at your project root:

```bash
mkdir -p apps/core
uv run python manage.py startapp core apps/core
```

!!! warning "Windows"
    ```powershell
    mkdir apps\core
    uv run python manage.py startapp core apps\core
    ```

`startapp` generates `views.py`, `admin.py` and `tests.py`. **Delete all
three**: this app has no page and no table to register in the admin. Then fix
`apps.py`, as you did for the others:

```python
# apps/core/apps.py
from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field: str = "django.db.models.BigAutoField"
    name: str = "apps.core"
    label: str = "core"
```

And register it in `config/settings.py`:

```python
INSTALLED_APPS: list[str] = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.core",  # (1)!
    "apps.accounts",
    "apps.blog",
]
```

1. First in the list as a reading cue: it is the app the others depend on. For
   Django, the order here only decides who wins template and command lookups —
   none of which changes anything in our case.

??? info "An app with no table at all?"
    Yes. `core` will hold no concrete model, so there will never be a
    `migrations/` folder nor a `core_*` table.

    So why declare it in `INSTALLED_APPS`? Because of **step 5**: Django only
    looks for template tag libraries inside installed apps. Without that line,
    `{% load core_extras %}` finds nothing.

## Step 2 — abstract model bases

Write `apps/core/models.py`:

```python
# apps/core/models.py
from typing import Any

from django.db import models
from django.utils.text import slugify


class TimeStampedModel(models.Model):
    """Abstract base stamping when a row was created and last changed."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True  # (1)!


class SluggedModel(models.Model):
    """Abstract base deriving ``slug`` from another field on the first save."""

    slug_source: str = "name"  # (2)!

    slug = models.SlugField(max_length=220, unique=True, blank=True)

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Fill ``slug`` from ``slug_source`` when it is still empty."""
        if not self.slug:
            self.slug = slugify(getattr(self, self.slug_source))  # (3)!
        super().save(*args, **kwargs)
```

1. `abstract = True` is what says "this is not a table". Without that line
   Django would create `core_timestampedmodel` in the database.
2. A plain class attribute, not a field. Each child model points it at the
   field the slug comes from.
3. `getattr(self, self.slug_source)` reads whichever field the child chose —
   `name` on the tag, `title` on the post.

Now the blog **inherits** instead of repeating. In `apps/blog/models.py`:

=== "After"

    ```python
    from apps.core.models import SluggedModel, TimeStampedModel


    class Tag(SluggedModel):
        """A free-form label used to group related posts."""

        name = models.CharField(max_length=40, unique=True)


    class Post(TimeStampedModel, SluggedModel):
        """A blog post authored by an Author and labelled with tags."""

        slug_source: str = "title"

        title = models.CharField(max_length=200)
    ```

=== "Before"

    ```python
    class Tag(models.Model):
        """A free-form label used to group related posts."""

        name = models.CharField(max_length=40, unique=True)
        slug = models.SlugField(max_length=50, unique=True, blank=True)

        def save(self, *args: Any, **kwargs: Any) -> None:
            """Populate the slug from the name on first save when left blank."""
            if not self.slug:
                self.slug = slugify(self.name)
            super().save(*args, **kwargs)


    class Post(models.Model):
        """A blog post authored by an Author and labelled with tags."""

        title = models.CharField(max_length=200)
        slug = models.SlugField(max_length=220, unique=True, blank=True)
        created_at = models.DateTimeField(auto_now_add=True)
        updated_at = models.DateTimeField(auto_now=True)
    ```

`Comment` inherits `TimeStampedModel` too, and `Post.save` is left with only
what is blog business:

```python
def save(self, *args: Any, **kwargs: Any) -> None:
    """Stamp ``published_at`` the first time the post is published."""
    if self.status == self.Status.PUBLISHED and self.published_at is None:
        self.published_at = timezone.now()
    super().save(*args, **kwargs)  # (1)!
```

1. This `super()` continues into `SluggedModel.save`, which builds the slug, and
   from there into `Model.save`, which writes. Each class in the chain owns one
   concern.

!!! warning "A child's `Meta` does not inherit the base's on its own"
    If the child model declares its own `class Meta:` — and ours do, because of
    `db_table` — it pulls **nothing** from the abstract base's `Meta`. To
    inherit, you have to say so:

    ```python
    class Meta(TimeStampedModel.Meta):
        db_table = "blog_post"
    ```

    One thing Django does by itself: `abstract = True` is **never** inherited.
    The child is concrete by default, with no need to write `abstract = False`.

### Inheriting touches the schema

Inheriting an abstract base is the same as having typed the fields: the columns
become real.

```bash
uv run python manage.py makemigrations blog
```

```console
Migrations for 'blog':
  apps/blog/migrations/0004_comment_updated_at_alter_tag_slug.py
    + Add field updated_at to comment
    ~ Alter field slug on tag
```

`Comment` gained the `updated_at` only `Post` had, and `Tag.slug` grew from 50
to the base's 220. Run `migrate` and carry on.

!!! danger "In production this is an ordinary migration — with every care one deserves"
    On a large table, `AddField` and `AlterField` block writes while they run.
    Extracting into abstract bases is a code refactor, but the effect reaches the
    database. Plan the window as you would for any other migration.

## Step 3 — a base QuerySet

A shared filter has one advantage: it **stays chainable**. Write
`apps/core/querysets.py`:

```python
# apps/core/querysets.py
from datetime import datetime
from typing import TypeVar

from django.db import models

from apps.core.models import TimeStampedModel

ModelT = TypeVar("ModelT", bound=TimeStampedModel)  # (1)!


class TimeStampedQuerySet(models.QuerySet[ModelT]):
    """Chainable filters available to any :class:`TimeStampedModel`."""

    def created_since(self, moment: datetime) -> "TimeStampedQuerySet[ModelT]":
        """Return the rows created at or after ``moment``."""
        return self.filter(created_at__gte=moment)

    def newest_first(self) -> "TimeStampedQuerySet[ModelT]":
        """Return the rows ordered from newest to oldest."""
        return self.order_by("-created_at")
```

1. The `TypeVar` bound to `TimeStampedModel` is what guarantees, at type-check
   time, that only a model with `created_at` uses these filters.

In the blog, the post queryset now inherits:

```python
from apps.core.querysets import TimeStampedQuerySet


class PostQuerySet(TimeStampedQuerySet["Post"]):
    """Custom queryset exposing reusable, chainable filters."""

    def published(self) -> "PostQuerySet":
        """Return only posts whose status is published."""
        return self.filter(status=Post.Status.PUBLISHED)
```

And the two levels combine without knowing about each other:

```pycon
>>> Post.objects.published().newest_first()
<PostQuerySet [<Post: QuerySets are lazy — use it>, <Post: From templates to DRF>]>
```

`published()` is the blog's, `newest_first()` is core's, and what comes out is a
single query — chaining builds the SQL, it does not hit the database twice.

## Step 4 — a view mixin

The four templates repeated the `<title>` suffix. The only thing `base.html` is
missing is *this page's title* — and the view is what knows it.

```python
# apps/core/mixins.py
from typing import Any

from django.views.generic.base import ContextMixin


class PageTitleMixin(ContextMixin):
    """Publish a ``page_title`` variable to the template context."""

    page_title: str = ""

    def get_page_title(self) -> str:
        """Return the title of the current page."""
        return self.page_title

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Add ``page_title`` to the context built by the view."""
        context = super().get_context_data(**kwargs)
        context.setdefault("page_title", self.get_page_title())  # (1)!
        return context
```

1. `setdefault` and not `[...] =`: if the view (or another mixin) already put a
   `page_title` in the context, that one wins.

In the views, a static title is an attribute; a title that depends on the object
is a method:

```python
from apps.core.mixins import PageTitleMixin


class PostListView(PageTitleMixin, ListView):  # (1)!
    """Paginated list of published posts, optionally filtered by tag."""

    page_title = "Posts"


class PostDetailView(PageTitleMixin, DetailView):
    """Detail page for a single published post, plus its comment form."""

    def get_page_title(self) -> str:
        """Return the post title, so the tab shows which post is open."""
        return str(self.object)
```

1. The mixin comes **before** the generic view. That order is what makes the
   mixin's `super()` land on `ListView.get_context_data` — reversed, the mixin
   never runs.

And `base.html` builds the title once:

```html
<title>{% block title %}{% if page_title %}{{ page_title }} — {% endif %}Django Survival Guide{% endblock %}</title>
```

The `{% block title %}` in the post templates can go. The block is still there
for special cases — the login page, for instance, served by one of Django's own
views.

## Step 5 — a template filter

Templates share code too, through a `templatetags` package:

```bash
mkdir -p apps/core/templatetags
touch apps/core/templatetags/__init__.py
```

```python
# apps/core/templatetags/core_extras.py
from django import template

register = template.Library()  # (1)!

WORDS_PER_MINUTE: int = 200


@register.filter
def reading_time(text: str) -> int:
    """Return how many minutes ``text`` takes to read."""
    words = len(text.split())
    return max(1, round(words / WORDS_PER_MINUTE))
```

1. The variable **must** be called `register`: that is the name Django looks for
   in the module.

Any template in the project — from any app — now loads the filter by the
**file's name**:

```html
{% extends "base.html" %}
{% load core_extras %}

{% block content %}
  <p class="muted">{{ post.body|reading_time }} min read</p>
{% endblock %}
```

!!! tip "The `__init__.py` is not decoration"
    Without it, `templatetags` is not a Python package and Django never sees the
    module. It is the most common slip in this step.

## What does **not** go into `core`

This is the half of the rule that decides whether the app ages well:

| Stays out | Why |
| --- | --- |
| Business rules ("a published post is...") | It is the blog's. Tomorrow the shop inherits a rule that isn't its own |
| Any `import` of `apps.blog` / `apps.accounts` | It closes a cycle: every app imports core |
| Code used by **one** app | It is not shared yet; leave it where it is until the second copy appears |
| "Just a `utils.py` for the leftovers" | It becomes a dumping ground. Each kind of thing gets its module: `models`, `querysets`, `mixins`, `validators` |

!!! danger "`core` never imports a domain app"
    The arrow points one way. If `core` imports `apps.blog`, and `apps.blog`
    imports `core` (it does), Python hits a circular import and the project dies
    at startup with an `ImportError` that is hard to read.

    ```mermaid
    flowchart LR
        BLOG["apps.blog"] --> CORE["apps.core"]
        ACCOUNTS["apps.accounts"] --> CORE
        SHOP["apps.shop (tomorrow)"] --> CORE
        CORE -.->|never| BLOG
    ```

    If you **need** core to know an app's model, what was missing was not an
    import: it was the model being passed in as a parameter, or the code
    belonging in the app all along.

## Step 6 — lock the boundary with `import-linter`

The rule "`core` imports nobody" is written down here, but nothing stops a
teammate from breaking it six months from now. The mistake only shows up when it
closes a cycle, and sometimes not even then: the import works, and the wrong
dependency stays there, growing. **`import-linter`** turns the rule into a test
that fails.

```bash
uv add --group dev import-linter
```

The contracts live in `pyproject.toml`:

```toml
[tool.importlinter]
root_packages = ["apps"]

[[tool.importlinter.contracts]]
name = "core does not know the domain apps"
type = "forbidden"
source_modules = ["apps.core"]
forbidden_modules = ["apps.blog", "apps.accounts"]
ignore_imports = ["apps.core.tests.** -> apps.blog.**"]

[[tool.importlinter.contracts]]
name = "domain apps are independent"
type = "independence"
modules = ["apps.blog", "apps.accounts"]

[[tool.importlinter.contracts]]
name = "blog layers"
type = "layers"
containers = ["apps.blog"]
layers = ["api | views", "forms", "models"]
```

Three contract types, one per rule:

- **`forbidden`**: `core` cannot import the domain apps. `ignore_imports` makes
  an exception only for `core`'s own tests, which use `Post` as a concrete
  example of a model inheriting the bases.
- **`independence`**: `blog` and `accounts` do not import each other. What both
  need goes into `core`.
- **`layers`**: inside `blog`, an upper layer may import a lower one, never the
  other way round. `models` does not know `forms`; `forms` does not know
  `views`. The `|` says `api` and `views` sit at the same level and do not
  import each other.

Run it from the folder where the `apps` package is importable:

```bash
cd example
uv run lint-imports --config ../pyproject.toml
```

```text
core does not know the domain apps KEPT (2 ignored imports)
domain apps are independent KEPT
blog layers KEPT

Contracts: 3 kept, 0 broken.
```

Now break the rule on purpose, with a `from apps.blog.models import Post` at the
end of `apps/core/mixins.py`, and run it again:

```text
core does not know the domain apps
----------------------------------

apps.core is not allowed to import apps.blog:

-   apps.core.mixins -> apps.blog.models (l.57)
```

The command exits with code 1, so CI and `pre-commit` block the merge. Delete
the line before moving on.

!!! tip "The `api.py` facade: when one app needs another"
    In bigger projects, one app sometimes **must** call another (an order debits
    a wallet). Instead of letting any module import any `services.py`, each app
    exposes a small `api.py` with the functions others may call, and a
    `forbidden` contract bans importing another app's `services` or `selectors`
    directly. The app can reorganize its insides freely, as long as `api.py`
    stays the same.

!!! note "Why not a test with `ast`?"
    You could write a test that reads imports by hand, but it misses indirect
    imports (`a` imports `b`, which imports `c`). `import-linter` builds the
    project's full import graph and shows the **chain** that broke the rule.

## Checking it

```bash
uv run python manage.py makemigrations
uv run python manage.py migrate
uv run python manage.py check
uv run pytest
uv run lint-imports --config ../pyproject.toml
```

!!! failure "`'core_extras' is not a registered tag library`"
    Three suspects, in this order: `"apps.core"` is not in `INSTALLED_APPS`,
    `apps/core/templatetags/__init__.py` is missing, or the server never
    restarted after the package was born.

!!! failure "`ImportError: cannot import name ... (most likely due to a circular import)`"
    `core` imported a domain app. Follow the traceback to the `import` that
    closes the cycle and move the code: either the snippet belongs to the app,
    or core needs the data passed in instead of imported.

!!! failure "`Model class apps.core.models.TimeStampedModel doesn't declare an explicit app_label`"
    Something imported `apps.core.models` before Django loaded the apps — almost
    always an import at the top of `settings.py` or of a customised `manage.py`.
    Models can only be imported after `django.setup()`.

## Recap

- Code that **does not talk about the domain** — timestamps, slugs, page titles,
  word counts — does not belong to the app where it was born.
- A `core` app holds those pieces. It may own no table at all and still has to
  be in `INSTALLED_APPS` for the template tags to be found.
- An **abstract base** (`abstract = True`) shares fields and `save()`;
  inheriting produces a migration, because the columns become real.
- A **base QuerySet** shares filters that stay chainable:
  `Post.objects.published().newest_first()`.
- A **view mixin** shares a slice of context — always declared **before** the
  generic view.
- **`templatetags/`** shares filters and tags with any template, in any app.
- The arrow points one way: apps import `core`; `core` imports nobody.
- **`import-linter`** turns that arrow into a contract: `forbidden`,
  `independence` and `layers` fail in CI when someone breaks the rule.

You finished the **Tutorial**! The blog is complete, typed, object-oriented —
and now free of repetition too. The full catalogue of what can live in a shared
app is in **[Shared code between apps](../referencia/shared-code.md)**, in the
reference. And the next step is exposing this same data as a
**[REST API with DRF](../advanced/drf.md)**.
