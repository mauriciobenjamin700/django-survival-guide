# Shared code between apps

!!! quote "Think like a child 🧒"
    In a workshop, each bench holds the tools of its own job. But there is a
    shelf in the middle of the room with what everybody grabs: tape measure,
    screws, glue. Nobody buys one tape measure per bench — and nobody parks a
    half-assembled engine on the shared shelf, because that is **one** bench's
    job.

    The `core` app is that shelf: what serves any app lives there; what belongs
    to a single app stays in the app.

!!! tip "Just want the step by step?"
    This page is the catalogue — every kind of thing that can be shared and the
    rules that keep it healthy. The **guided walkthrough**, creating the `core`
    app and refactoring the blog, lives in the tutorial:
    **[Shared code between apps](../tutorial/shared-code.md)**.

## Use case

Second app in the project, and you notice you are about to copy
`created_at`/`updated_at`, the same view mixin and the same template filter.
Instead of copying, an app with no table at all is born:

```text
apps/
├── core/                      # ← the middle shelf
│   ├── __init__.py
│   ├── apps.py
│   ├── models.py              # abstract bases
│   ├── querysets.py           # base querysets/managers
│   ├── mixins.py              # view mixins
│   ├── forms.py               # form mixins
│   ├── validators.py
│   ├── exceptions.py
│   ├── utils.py               # pure functions
│   └── templatetags/
│       ├── __init__.py
│       └── core_extras.py
├── accounts/
└── blog/
```

```python
INSTALLED_APPS: list[str] = [
    # ...
    "apps.core",
    "apps.accounts",
    "apps.blog",
]
```

The app creates no `core_*` table — every model in it is abstract. It sits in
`INSTALLED_APPS` because Django only discovers `templatetags` inside an
installed app.

!!! info "`core`, `common` or `shared`?"
    All three names are used in the community and none is official. `core` is
    the most common in Django projects; `common` shows up in large codebases
    that already have a `core` holding business rules. Pick one and do not mix
    both in the same project — two dumping grounds are worse than one.

## Possibilities

What fits on a shared shelf, and how an app reaches it:

| Kind | Lives in | The app uses it as |
| --- | --- | --- |
| Common fields + `save()` | `core/models.py` | `class Post(TimeStampedModel)` |
| Query filters | `core/querysets.py` | `class PostQuerySet(TimeStampedQuerySet["Post"])` |
| A slice of a view | `core/mixins.py` | `class PostListView(PageTitleMixin, ListView)` |
| A slice of a form | `core/forms.py` | `class PostForm(StyledFormMixin, ModelForm)` |
| Template filter/tag | `core/templatetags/core_extras.py` | `{% load core_extras %}` |
| Field validation rule | `core/validators.py` | `validators=[validate_no_links]` |
| A new field type | `core/fields.py` | `price = MoneyField()` |
| Constants and `choices` | `core/constants.py` | `status = models.CharField(choices=Status.choices)` |
| Project exceptions | `core/exceptions.py` | `raise DomainError(...)` |
| Pure functions | `core/utils.py` | `from apps.core.utils import mask_document` |
| A layer around the request | `core/middleware.py` | `MIDDLEWARE = [...]` |
| Test fixtures | `conftest.py` at the root | any test in the project |

### 1. Abstract model bases

Django's cheapest form of sharing: the fields are **copied** into each child at
migration time, so there is no join, no extra table and no extra query.

```python
from django.db import models
from django.utils import timezone


class TimeStampedModel(models.Model):
    """Abstract base stamping when a row was created and last changed."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class SoftDeleteModel(models.Model):
    """Abstract base marking rows as deleted instead of removing them."""

    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        abstract = True

    def soft_delete(self) -> None:
        """Mark the row as deleted without touching the database row count."""
        self.deleted_at = timezone.now()
        self.save(update_fields=["deleted_at"])
```

| Detail | Behaviour |
| --- | --- |
| `abstract = True` | Never becomes a table; disappears from `makemigrations` |
| `Meta` inheritance | Not automatic: `class Meta(TimeStampedModel.Meta)` to inherit |
| `abstract` on the child | **Never** inherited — the child is concrete by default |
| Multiple bases | Allowed: `class Post(TimeStampedModel, SluggedModel)` |
| Same field in two bases | `FieldError` — two bases cannot bring the same name |
| Overriding a base field | Allowed (only from an **abstract** base): redeclare it in the child |

!!! warning "Inheriting an abstract base produces a migration"
    The fields become real columns in the children's tables. On a model already
    in production, that is an `AddField` on a large table — treat it like any
    other schema migration.

Going deeper: **[Model inheritance and managers](model-inheritance.md)** compares
abstract × multi-table × proxy.

### 2. Base querysets and managers

A shared filter that stays chainable, and typed on the right model:

```python
from datetime import datetime
from typing import TypeVar

from django.db import models

from apps.core.models import TimeStampedModel

ModelT = TypeVar("ModelT", bound=TimeStampedModel)


class TimeStampedQuerySet(models.QuerySet[ModelT]):
    """Chainable filters available to any :class:`TimeStampedModel`."""

    def created_since(self, moment: datetime) -> "TimeStampedQuerySet[ModelT]":
        """Return the rows created at or after ``moment``."""
        return self.filter(created_at__gte=moment)
```

```python
class PostQuerySet(TimeStampedQuerySet["Post"]):
    """Custom queryset exposing reusable, chainable filters."""

    def published(self) -> "PostQuerySet":
        """Return only posts whose status is published."""
        return self.filter(status=Post.Status.PUBLISHED)
```

!!! tip "QuerySet, not Manager"
    Write the methods on the **QuerySet** and build the manager with
    `objects = PostQuerySet.as_manager()`. Manager methods do not chain:
    `Post.objects.published().newest_first()` only works because both live on
    the queryset.

    When you genuinely need a manager of your own (to ship a pre-filtered
    `get_queryset()`, say), build it from `PostQuerySet.as_manager()` and
    override only what you must.

### 3. View mixins

A mixin delivers **one concern** and hands control back to the view through
`super()`:

```python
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
        context.setdefault("page_title", self.get_page_title())
        return context
```

| Rule | Reason |
| --- | --- |
| Mixin **before** the generic view | The mixin's `super()` must reach the view's implementation |
| Inherit from `ContextMixin` (or the right Django mixin) | Guarantees `get_context_data` exists in the chain even standalone |
| One concern per mixin | Two concerns bundled cannot be reused apart |
| No state in a mutable attribute | The view class is shared across requests |

Catalogue of the mixins Django already ships:
**[Generic views and mixins](generic-views.md)**.

### 4. Form mixins

Same idea in the form layer — the classic case is applying a CSS class to every
widget without repeating `attrs` field by field:

```python
from typing import Any

from django import forms


class StyledFormMixin:
    """Apply the project's CSS class to every widget of the form."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Initialise the form and decorate its widgets.

        Args:
            *args: Positional arguments forwarded to the form.
            **kwargs: Keyword arguments forwarded to the form.
        """
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")
```

```python
class PostForm(StyledFormMixin, forms.ModelForm):
    """Form used to create and edit posts."""
```

### 5. Template tags and filters

The only way to share code **inside** a template:

```python
from django import template

register = template.Library()


@register.filter
def reading_time(text: str) -> int:
    """Return how many minutes ``text`` takes to read."""
    return max(1, round(len(text.split()) / 200))


@register.simple_tag(takes_context=True)
def active_class(context: dict[str, object], url_name: str) -> str:
    """Return ``active`` when the current route matches ``url_name``."""
    match = context["request"].resolver_match
    return "active" if match and match.url_name == url_name else ""
```

| Requirement | Detail |
| --- | --- |
| A `templatetags/` package with `__init__.py` | Without the file, the module is never found |
| App in `INSTALLED_APPS` | Discovery only scans installed apps |
| Name in `{% load %}` | It is the **file** name (`core_extras.py` → `{% load core_extras %}`) |
| Restart the server | A new library is only registered at startup |

!!! tip "Load it in every template without repeating `{% load %}`"
    In `settings.py`, `TEMPLATES[0]["OPTIONS"]["builtins"] = ["apps.core.templatetags.core_extras"]`
    makes the tags available in any template with no `{% load %}`. Use it
    sparingly: whoever reads the template loses the trail of where the tag comes
    from.

Syntax details (`simple_tag`, `inclusion_tag`, filters with arguments):
**[Templates](templates.md)**.

### 6. Validators

Field validation is shared code by nature — the same document check, the same
"no links", in any app:

```python
from django.core.exceptions import ValidationError


def validate_no_links(value: str) -> None:
    """Reject text containing a URL, the usual shape of comment spam.

    Args:
        value: The submitted text.

    Raises:
        ValidationError: If the text contains ``http://`` or ``https://``.
    """
    if "http://" in value or "https://" in value:
        raise ValidationError("Links are not allowed here.")
```

!!! danger "A validator on a field ends up inside migrations"
    Django serialises the **reference** to the validator into the migration
    file. Move or rename the function later and old migrations stop importing.
    Pick its final home before using it in `models.py` — and if you must move
    it, edit the old migrations along with it.

More ways to validate: **[Validators and validation](validators.md)**.

### 7. Custom fields

When the same kind of data shows up across apps (money, documents, phone
numbers), the field becomes a class in `core`. It is the strongest form of
sharing — and the most expensive to change later, because it also lands in
migrations. Full guide in **[Custom fields](custom-fields.md)**.

### 8. Constants and `choices`

A shared `TextChoices` kills the magic string repeated across three apps:

```python
from django.db import models


class PublishStatus(models.TextChoices):
    """Publication state shared by every publishable model."""

    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"
    ARCHIVED = "archived", "Archived"
```

### 9. Project exceptions

A small hierarchy gives the project one way to fail — and one place to translate
it into HTTP:

```python
class DomainError(Exception):
    """Base class for every business-rule failure in the project."""


class NotAllowed(DomainError):
    """Raised when the actor may not perform the operation."""
```

The middleware (or DRF's handler) then maps `NotAllowed` → 403 once, instead of
every view repeating the `try/except`.

### 10. Pure functions

`utils.py` is only healthy while it holds **pure functions**: data in, data out,
no `settings`, no database, no request. It is the easiest code in the project to
test.

```python
def mask_document(document: str) -> str:
    """Return a document number with only the last two digits visible.

    Args:
        document: The 11-digit document, with or without punctuation.

    Returns:
        The masked document, e.g. ``***.***.**9-10``.
    """
    digits = "".join(c for c in document if c.isdigit())
    return f"***.***.**{digits[-4:-2]}-{digits[-2:]}"
```

!!! danger "`utils.py` is every project's favourite dumping ground"
    The day it holds date helpers, string helpers, email helpers and a PDF
    builder, it has become a module everybody imports and nobody understands.
    Split it by subject (`utils/dates.py`, `utils/text.py`) as soon as it grows
    past a handful of functions — and be suspicious of any function in there
    that imports `models`: it probably belongs to the app.

### 11. Middleware

A layer that applies to the whole project (request id, structured logging,
current tenant) lives in `core` and is wired once in `settings.py`. Full
reference: **[Middleware](middleware.md)**.

### 12. Test fixtures

Tests repeat code too. Fixtures used by more than one app move up to a
`conftest.py` at the project root, and pytest sees them across the whole tree
below:

```python
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser


@pytest.fixture
def user(db: None) -> AbstractUser:
    """Create and return a demo authenticated user."""
    return get_user_model().objects.create_user("ana", password="secret123")
```

## Where does it live?

```mermaid
flowchart TD
    A["I need this code somewhere else"] --> B{"Does it talk about<br/>one app's domain?"}
    B -->|Yes| C["Keep it in the app<br/>(even if copied once)"]
    B -->|No| D{"Already used by<br/>2+ apps?"}
    D -->|No| E["Leave it in the app.<br/>Extract on the second copy"]
    D -->|Yes| F{"Would another<br/>project want it?"}
    F -->|No| G["apps/core"]
    F -->|Yes| H["Installable package<br/>(reusable app)"]
```

!!! info "When it should become an installable package"
    If the same `core` has already been copied into a second project, it stopped
    being *this project's* shared code and became a library. Django has an
    official guide for packaging an app and publishing it to PyPI — from then
    on, versioning, changelog and compatibility are your responsibility.

## Rules that keep `core` healthy

| Rule | What breaks if you ignore it |
| --- | --- |
| `core` never imports a domain app | Circular import: the project will not even boot |
| No business rules | One app inherits another's rule without asking |
| One module per subject, never a giant `utils` | It becomes a drawer nobody touches with confidence |
| No global state (module cache, mutable singleton) | Data leaks from one request into the next |
| Extract on the **second** copy, not the first | Abstracting too early locks in a shape you do not know yet |
| `core` has tests of its own | A bug there breaks every app at once |

!!! quote "Think like a child 🧒"
    The middle shelf works because it is **shallow**: you can see everything from
    across the room and grab it without thinking. The day it turns into a deep
    cupboard full of unlabelled boxes, everyone goes back to buying their own
    tape measure.

!!! quote "📖 In the official docs"
    - [Abstract base classes](https://docs.djangoproject.com/en/stable/topics/db/models/#abstract-base-classes)
    - [Custom template tags and filters](https://docs.djangoproject.com/en/stable/howto/custom-template-tags/)
    - [Custom managers](https://docs.djangoproject.com/en/stable/topics/db/managers/)
    - [Advanced tutorial: How to write reusable apps](https://docs.djangoproject.com/en/stable/intro/reusable-apps/)

## Recap

- Code that **does not talk about** any app's domain goes into a shared app —
  usually `apps/core`, which may own no table at all.
- Each kind of thing has its own way of being shared: **abstract base** (fields
  + `save`), **base queryset** (chainable filters), **mixins** (view and form),
  **templatetags** (inside the template), **validators**, **fields**,
  **constants**, **exceptions**, **pure functions**, **middleware** and
  **fixtures**.
- An abstract base copies the fields into the child: no join, no extra table —
  but yes, a migration.
- A shared query method belongs on the **QuerySet**, not the Manager, so it
  stays chainable.
- The arrow points one way: apps import `core`; `core` imports nobody. Break
  that and you get a circular import immediately.
- Extract on the second copy; once `core` has been copied into another project,
  it has become a library.

The step-by-step version, building all of this into the example blog, is in the
tutorial: **[Shared code between apps](../tutorial/shared-code.md)**.
